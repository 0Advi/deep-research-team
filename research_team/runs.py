"""Runs the graph in the background and keeps an event log that any browser tab can replay.

LangGraph's checkpointer stores where each run is; this file stores what to show. After a
crash, a stop or an error, `resume` continues from the last checkpoint, and `branch` starts a new
run from it.
"""

import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import aclosing
from datetime import UTC, datetime

import aiosqlite
from langchain_core.callbacks import UsageMetadataCallbackHandler, get_usage_metadata_callback
from langgraph.types import Command

from . import prompts
from .branch import carry_over, first_step, history
from .choices import Choice, apply_choices, usable
from .errors import ModelOutputError, TokenLimitError, explain
from .graph import MEMORY
from .researcher import Deps
from .verify import cited_statements, strip_unknown_citations, unsupported_numbers

log = logging.getLogger(__name__)
LIVE_ONLY = {"draft"}  # one event per few words: streamed, not stored
END_STATES = {"done", "failed", "stopped"}
PAUSES = {"approval": "plan", "evidence": "evidence"}  # events that ask the user to decide on it


class Conflict(Exception):
    """The run is not in a state that allows this action."""


def noted(options: dict[str, bool | str]) -> list[dict]:
    """The event that records what else the user chose with the question, if anything."""
    return [{"type": "options", **options}] if any(options.values()) else []


def total_tokens(usage: UsageMetadataCallbackHandler) -> int:
    return sum(u["total_tokens"] for u in list(usage.usage_metadata.values()))


class RunManager:
    def __init__(self, graph, deps: Deps, db: aiosqlite.Connection, checkpointer, store):
        self.graph, self.deps, self.db = graph, deps, db
        self.checkpointer, self.store = checkpointer, store
        self.runs: dict[str, dict] = {}
        self.events: dict[str, list[dict]] = {}
        self.drafts: dict[str, str] = {}
        self.listeners: dict[str, set[asyncio.Queue]] = {}
        self.tasks: dict[str, asyncio.Task] = {}

    async def start(self) -> None:
        await self.db.executescript(
            """create table if not exists runs
                 (id text primary key, question text, model text, status text, created text);
               create table if not exists events
                 (run_id text, seq integer, body text, primary key (run_id, seq));"""
        )
        # A run still marked as running was cut off when the server last went down.
        await self.db.execute("update runs set status = 'stopped' where status = 'running'")
        await self.db.commit()
        async with self.db.execute("select * from runs order by created") as rows:
            async for id_, question, model, status, created in rows:
                self.runs[id_] = {
                    "id": id_,
                    "question": question,
                    "model": model,
                    "status": status,
                    "created": created,
                }
        self.events = {id_: [] for id_ in self.runs}  # a run may have been cut off before its first
        async with self.db.execute("select run_id, body from events order by run_id, seq") as rows:
            async for run_id, body in rows:
                if run_id in self.events:
                    self.events[run_id].append(json.loads(body))
        for run_id, events in self.events.items():
            self.runs[run_id]["branch_of"] = events[0].get("branch_of") if events else None

    async def close(self) -> None:
        await asyncio.gather(*(self._halt(run_id) for run_id in list(self.tasks)))

    async def create(
        self, question: str, auto_approve: bool, follows: str = "", **options: bool
    ) -> dict:
        """Start a run. `options` are the optional steps that the user chose for it."""
        run, chosen = self._new_run(question), options | {"follows": follows}
        await self._add(run, noted(chosen))
        self._launch(run["id"], self._input(run, chosen | {"auto_approve": auto_approve}))
        return run

    def _input(self, run: dict, chosen: dict) -> dict:
        """What the graph starts with."""
        question = run["question"]
        if parent := self.runs.get(chosen.get("follows")):
            # On its own, "What about Norway?" would mean nothing to the agents.
            question = f"{question} (a follow-up to: {parent['question']})"
        return {"run_id": run["id"], "question": question, "auto_approve": False} | chosen

    async def branch(
        self, run_id: str, plan: list[str] | None, choices: dict[str, Choice], **options: bool
    ) -> dict:
        """Start a new version of a run, from the research it already has. Raises ValueError if
        the changes would leave nothing to work with."""
        old = self.runs[run_id]
        notes = {e["id"]: e["note"] for e in self.events[run_id] if e["type"] == "findings"}
        if old["status"] == "running":
            raise Conflict("Stop this run first, or wait until it is finished.")
        saved = await self.graph.aget_state(self._config(run_id))
        if not saved.values.get("findings"):
            raise Conflict("This run has no research to reuse yet.")
        seed, added, fewer = carry_over(saved.values, plan, choices)
        reviewed = not fewer and not {"research", "collect", "review"} & set(saved.next)
        step = first_step(seed, added, reviewed, **options)
        run = self._new_run(old["question"], branch_of=run_id)
        # The state goes first, so that a crash can't leave a run that would start from nothing.
        await self.graph.aupdate_state(
            self._config(run["id"]),
            Command(goto=step, update=seed | options | {"run_id": run["id"]}),
            as_node="review",
        )
        await self._add(run, history(run_id, seed, added, notes, reviewed) + noted(options))
        self._launch(run["id"], None)
        return run

    def _new_run(self, question: str, branch_of: str | None = None) -> dict:
        settings = self.deps.settings
        return {
            "id": uuid.uuid4().hex,
            "question": question,
            "status": "running",
            "model": f"{settings.llm_provider}: {settings.model}",
            "created": datetime.now(UTC).isoformat(),
            "branch_of": branch_of,  # not a column: it is read back from the first event
        }

    async def _add(self, run: dict, events: list[dict]) -> None:
        """Save a new run and its first events. The run goes last: events that belong to no run
        are ignored, but a run without its events would show less than it did."""
        await self.db.executemany(
            "insert into events values (?, ?, ?)",
            [(run["id"], seq, json.dumps(event)) for seq, event in enumerate(events, 1)],
        )
        await self.db.execute(
            "insert into runs values (:id, :question, :model, :status, :created)", run
        )
        await self.db.commit()
        self.runs[run["id"]], self.events[run["id"]] = run, events

    async def ask(self, run_id: str, question: str) -> dict:
        """Answer a question about a finished report from the evidence it already has."""
        if self.runs[run_id]["status"] != "done":
            raise Conflict("You can ask about a report once it is finished.")
        state = (await self.graph.aget_state(self._config(run_id))).values
        sources = state.get("sources")
        if not sources:
            raise Conflict("This report has no evidence to answer from.")
        rejected = state.get("rejected", {})
        findings = usable(state["findings"], rejected)
        user = (
            f"Follow-up question: {question}\n\nOriginal question: {state['question']}\n\n"
            f"Report:\n{state['report']}\n\n"
            f"Findings (the source id is the number to cite):\n"
            f"{prompts.findings_block(findings, sources, rejected)}"
        )
        data = {"follow_up": question, "findings": findings, "sources": sources}
        started = time.monotonic()
        text = ""
        with get_usage_metadata_callback() as usage:
            async for part in self.deps.llm.write(prompts.system(prompts.ANSWER), user, data):
                text = "" if part is None else text + part
        text = strip_unknown_citations(text, len(sources)).strip()
        if not text:
            raise ModelOutputError("The model returned an empty answer.")
        doubts = [
            {"statement": s["text"], "reason": reason}
            for s in cited_statements(text)
            if (reason := unsupported_numbers(s, sources, question))
        ]
        if run_id not in self.runs:
            raise Conflict("This run was deleted.")
        answer = {"type": "answer", "question": question, "text": text, "doubts": doubts}
        await self._publish(run_id, answer)
        await self._publish_usage(run_id, usage, started)
        return answer

    def overview(self) -> list[dict]:
        """Every run, newest first. A waiting one says what it waits for: "plan" or "evidence"."""
        return [
            run | {"waits_for": asked and PAUSES[asked["type"]]}
            for run in reversed(self.runs.values())
            for asked in [self._asked(run["id"])]
        ]

    def _asked(self, run_id: str) -> dict | None:
        """The event in which a waiting run asked the user for a decision."""
        if self.runs[run_id]["status"] != "waiting":
            return None
        return next(e for e in reversed(self.events[run_id]) if e["type"] in PAUSES)

    def _pause(self, run_id: str, kind: str) -> dict:
        """The same event, if it asked for this kind of decision."""
        asked = self._asked(run_id)
        if not asked:
            raise Conflict("This run is not waiting for a decision.")
        if asked["type"] != kind:
            raise Conflict(f"This run is waiting for a decision on the {PAUSES[asked['type']]}.")
        return asked

    def answer(self, run_id: str, answer: dict) -> None:
        """Give the paused run the user's decision on the plan."""
        self._pause(run_id, "approval")
        self._launch(run_id, Command(resume=answer))

    def choose_evidence(
        self, run_id: str, choices: dict[str, Choice], questions: list[str]
    ) -> None:
        """Give the paused run the user's decision on the evidence. Raises ValueError if the
        report could not be written from it."""
        asked = self._pause(run_id, "evidence")
        findings = [
            {"id": e["id"], "url": s["url"], "verified": True}
            for s in asked["sources"]
            for e in s["evidence"]
        ]
        chosen = apply_choices(findings, asked["rejected"], asked["pinned"], choices)
        nothing = all(chosen["rejected"].get(f["id"]) for f in findings)
        if choices and not questions and nothing:
            raise ValueError("Keep at least one piece of evidence, or ask another question.")
        self._launch(run_id, Command(resume={"choices": choices, "questions": questions}))

    async def resume(self, run_id: str) -> None:
        """Continue a stopped or failed run from its last checkpoint."""
        run = self.runs[run_id]
        if run["status"] not in ("stopped", "failed"):
            raise Conflict("Only a stopped or failed run can be continued.")
        run["status"] = "running"  # claimed before the await, so two clicks can't both start it
        state = await self.graph.aget_state(self._config(run_id))
        if not state.values:  # it was cut off before its first step was saved
            chosen = next((e for e in self.events[run_id] if e["type"] == "options"), {})
            chosen = {k: v for k, v in chosen.items() if k not in ("type", "at")}
            graph_input = self._input(run, chosen)
        elif any("failed" in pause.value for pause in state.interrupts):
            graph_input = Command(resume=True)  # answers the pause in `collect`
        else:
            graph_input = None
        self._launch(run_id, graph_input)

    async def stop(self, run_id: str) -> None:
        if self.runs[run_id]["status"] != "running":
            raise Conflict("This run is not working right now.")
        await self._halt(run_id)

    async def _halt(self, run_id: str) -> None:
        """Stop a run's task and wait until its final status is saved."""
        await asyncio.sleep(0)  # a task cancelled before its first step would never report back
        if task := self.tasks.get(run_id):
            if self.runs[run_id]["status"] == "running":  # otherwise it is only saving
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def delete(self, run_id: str) -> None:
        """Remove the run, its checkpoints, and what long-term memory kept of it."""
        await self._halt(run_id)
        for queue in self.listeners.get(run_id, ()):  # lets open tabs finish
            queue.put_nowait((0, {"type": "status", "status": "stopped"}))
        await self.checkpointer.adelete_thread(run_id)
        await self.store.adelete(MEMORY, run_id)
        await self.db.execute("delete from events where run_id = ?", (run_id,))
        await self.db.execute("delete from runs where id = ?", (run_id,))
        await self.db.commit()
        for table in (self.runs, self.events, self.drafts, self.listeners):
            table.pop(run_id, None)

    async def follow(self, run_id: str, after: int = 0) -> AsyncIterator[tuple[int, dict]]:
        """Yield (sequence number, event): first the history, then live until the run rests."""
        queue: asyncio.Queue = asyncio.Queue()
        self.listeners.setdefault(run_id, set()).add(queue)
        try:
            # No await between subscribing and copying, so nothing is missed or repeated.
            history = list(enumerate(self.events[run_id], 1))[after:]
            draft, status = self.drafts.get(run_id), self.runs[run_id]["status"]
            for item in history:
                yield item
            if draft:
                yield 0, {"type": "draft", "text": draft, "replace": True}
            if status in END_STATES:
                return
            while True:
                item = await queue.get()
                yield item
                if item[1]["type"] == "status" and item[1]["status"] in END_STATES:
                    return
        finally:
            self.listeners.get(run_id, set()).discard(queue)

    def _config(self, run_id: str) -> dict:
        return {
            "configurable": {"thread_id": run_id},
            "max_concurrency": self.deps.settings.concurrency,
            "recursion_limit": 60,
        }

    def _launch(self, run_id: str, graph_input) -> None:
        self.runs[run_id]["status"] = "running"
        task = asyncio.create_task(self._drive(run_id, graph_input))
        self.tasks[run_id] = task
        task.add_done_callback(
            lambda t: self.tasks.pop(run_id) if self.tasks.get(run_id) is t else None
        )

    async def _drive(self, run_id: str, graph_input) -> None:
        usage, started = UsageMetadataCallbackHandler(), time.monotonic()
        status, extra = "failed", {}
        try:
            await self._publish(run_id, {"type": "status", "status": "running"})
            await self.db.execute("update runs set status = 'running' where id = ?", (run_id,))
            await self.db.commit()
            stream = self.graph.astream(
                graph_input,
                self._config(run_id) | {"callbacks": [usage]},
                context=self.deps,
                stream_mode=["custom", "updates"],
                subgraphs=True,
            )
            status = "done"
            limit = self.deps.settings.max_tokens
            async with aclosing(stream):
                async for namespace, mode, data in stream:
                    if mode == "custom":
                        await self._publish(run_id, data)
                    elif not namespace and "__interrupt__" in data:
                        pause = data["__interrupt__"][0].value
                        if "failed" in pause:
                            status, extra = "failed", {"error": pause["failed"]}
                        else:
                            status = "waiting"
                            kind = "evidence" if "sources" in pause else "approval"
                            await self._publish(run_id, {"type": kind, **pause})
                    elif limit and total_tokens(usage) >= limit and "remember" not in data:
                        raise TokenLimitError(
                            f"Paused after {total_tokens(usage):,} tokens, the limit you set in "
                            "MAX_TOKENS. Continue to allow as many again."
                        )
        except asyncio.CancelledError:
            status = "stopped"
        except Exception as error:
            log.exception("Run %s failed", run_id)
            status, extra = "failed", {"error": explain(error)}
        self.drafts.pop(run_id, None)
        await self._publish_usage(run_id, usage, started)
        # The status and its event change together, with no await between them, so a tab that
        # connects right now sees both or neither.
        self.runs[run_id]["status"] = status
        await self._publish(run_id, {"type": "status", "status": status, **extra})
        await self.db.execute("update runs set status = ? where id = ?", (status, run_id))
        await self.db.commit()

    async def _publish_usage(self, run_id: str, usage, started: float) -> None:
        totals = usage.usage_metadata.values()
        await self._publish(
            run_id,
            {
                "type": "usage",
                "input": sum(u["input_tokens"] for u in totals),
                "output": sum(u["output_tokens"] for u in totals),
                "seconds": round(time.monotonic() - started),
            },
        )

    async def _publish(self, run_id: str, event: dict) -> None:
        kind, seq = event["type"], 0
        if kind == "draft":
            self.drafts[run_id] = self.drafts.get(run_id, "") + event["text"]
        elif kind in ("draft_start", "report"):
            self.drafts.pop(run_id, None)
        if kind not in LIVE_ONLY:
            event = event | {"at": round(time.time(), 1)}
            self.events[run_id].append(event)
            seq = len(self.events[run_id])
        for queue in self.listeners.get(run_id, ()):
            queue.put_nowait((seq, event))
        if seq:
            await self.db.execute(
                "insert into events values (?, ?, ?)", (run_id, seq, json.dumps(event))
            )
            await self.db.commit()
