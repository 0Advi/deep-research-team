"""Runs the graph in the background and keeps an event log that any browser tab can replay.

LangGraph's checkpointer stores where each run is; this file stores what to show. After a
crash, a stop or an error, `resume` continues from the last checkpoint.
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
from .errors import ModelOutputError, TokenLimitError, explain
from .graph import MEMORY
from .researcher import Deps
from .verify import cited_statements, strip_unknown_citations, unsupported_numbers, usable

log = logging.getLogger(__name__)
LIVE_ONLY = {"draft"}  # one event per few words: streamed, not stored
END_STATES = {"done", "failed", "stopped"}


class Conflict(Exception):
    """The run is not in a state that allows this action."""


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
        async with self.db.execute("select run_id, body from events order by run_id, seq") as rows:
            async for run_id, body in rows:
                self.events.setdefault(run_id, []).append(json.loads(body))

    async def close(self) -> None:
        await asyncio.gather(*(self._halt(run_id) for run_id in list(self.tasks)))

    async def create(self, question: str, auto_approve: bool, follows: str = "") -> dict:
        run_id = uuid.uuid4().hex
        settings = self.deps.settings
        run = {
            "id": run_id,
            "question": question,
            "status": "running",
            "model": f"{settings.llm_provider}: {settings.model}",
            "created": datetime.now(UTC).isoformat(),
        }
        self.runs[run_id], self.events[run_id] = run, []
        await self.db.execute(
            "insert into runs values (:id, :question, :model, :status, :created)", run
        )
        await self.db.commit()
        if follows:
            # On its own, "What about Norway?" would mean nothing to the agents.
            question = f"{question} (a follow-up to: {self.runs[follows]['question']})"
        graph_input = {"run_id": run_id, "question": question, "auto_approve": auto_approve}
        self._launch(run_id, graph_input | {"follows": follows})
        return run

    async def ask(self, run_id: str, question: str) -> dict:
        """Answer a question about a finished report from the evidence it already has."""
        if self.runs[run_id]["status"] != "done":
            raise Conflict("You can ask about a report once it is finished.")
        state = (await self.graph.aget_state(self._config(run_id))).values
        sources = state.get("sources")
        if not sources:
            raise Conflict("This report has no evidence to answer from.")
        findings = usable(state["findings"], state.get("rejected", {}))
        user = (
            f"Follow-up question: {question}\n\nOriginal question: {state['question']}\n\n"
            f"Report:\n{state['report']}\n\n"
            f"Findings (the source id is the number to cite):\n"
            f"{prompts.findings_block(findings, sources)}"
        )
        data = {"follow_up": question, "findings": findings, "sources": sources}
        started = time.monotonic()
        with get_usage_metadata_callback() as usage:
            parts = [
                t async for t in self.deps.llm.write(prompts.system(prompts.ANSWER), user, data)
            ]
        text = strip_unknown_citations("".join(parts), len(sources)).strip()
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

    def answer(self, run_id: str, answer: dict) -> None:
        """Give the paused run the user's decision on the plan."""
        if self.runs[run_id]["status"] != "waiting":
            raise Conflict("This run is not waiting for a decision.")
        self._launch(run_id, Command(resume=answer))

    async def resume(self, run_id: str) -> None:
        """Continue a stopped or failed run from its last checkpoint."""
        run = self.runs[run_id]
        if run["status"] not in ("stopped", "failed"):
            raise Conflict("Only a stopped or failed run can be continued.")
        run["status"] = "running"  # claimed before the await, so two clicks can't both start it
        state = await self.graph.aget_state(self._config(run_id))
        # No checkpoint means it was cut off before the first step was saved.
        fresh = {"run_id": run_id, "question": run["question"], "auto_approve": False}
        if not state.values:
            graph_input = fresh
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
                            await self._publish(run_id, {"type": "approval", **pause})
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
            self.events[run_id].append(event)
            seq = len(self.events[run_id])
        for queue in self.listeners.get(run_id, ()):
            queue.put_nowait((seq, event))
        if seq:
            await self.db.execute(
                "insert into events values (?, ?, ?)", (run_id, seq, json.dumps(event))
            )
            await self.db.commit()
