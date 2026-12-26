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
from datetime import UTC, datetime, timedelta

import aiosqlite
from langchain_core.callbacks import UsageMetadataCallbackHandler, get_usage_metadata_callback
from langgraph.types import Command

from . import finder, prompts
from .agenda import Awake, changes, short_answer
from .answers import more_evidence, unproven
from .branch import carry_over, first_step, history
from .choices import Choice, apply_choices, usable
from .errors import ModelOutputError, ModelSetupError, TokenLimitError, explain
from .graph import MEMORY
from .models import Models
from .researcher import Deps
from .trace import CONTENTS, Recorder, Traces, export
from .verify import cited_numbers, quote_in_text, ranges_spelled_out, strip_unknown_citations
from .web import FetchError

log = logging.getLogger(__name__)
MOST_AT_ONCE = 3  # runs with models of providers. A model on this computer does one at a time
# Researchers who search and read at the same time. How many may ask the model is up to llm.py.
RESEARCHERS = 4
AGENDA_CHECK = 60  # seconds between two looks at whether a question is due again
LAST_WORDS = 3  # seconds that a collector has to take a recording when the server goes down
LIVE_ONLY = {"draft", "judged", "checked"}  # many small ones: streamed, not stored
END_STATES = {"done", "failed", "stopped"}
KEPT_HOME = (
    "Your documents are not shared with providers of models. Choose a model on this computer, or "
    "allow it under Models."
)
PAUSES = {"approval": "plan", "evidence": "evidence"}  # events that ask the user to decide on it


class Conflict(Exception):
    """The run is not in a state that allows this action."""


def is_private(source: dict) -> bool:
    """Whether a source or a finding is from the owner's own files, and not from a page of the web
    that the owner added to them."""
    return source["url"].startswith("doc:") and not source.get("link")


def noted(options: dict[str, bool | str | dict]) -> list[dict]:
    """The event that records what else the user chose with the question, if anything."""
    return [{"type": "options", **options}] if any(options.values()) else []


def label(ref: str) -> str:
    """How a run names its model: "ollama:qwen3:4b" as "ollama: qwen3:4b"."""
    return ref.replace(":", ": ", 1)


def total_tokens(usage: UsageMetadataCallbackHandler) -> int:
    return sum(u["total_tokens"] for u in list(usage.usage_metadata.values()))


class RunManager:
    def __init__(
        self,
        graph,
        deps: Deps,
        db: aiosqlite.Connection,
        checkpointer,
        store,
        models: Models,
        traces: Traces,
    ):
        self.graph, self.deps, self.db, self.models = graph, deps, db, models
        self.checkpointer, self.store, self.traces = checkpointer, store, traces
        self.runs: dict[str, dict] = {}
        self.events: dict[str, list[dict]] = {}
        self.drafts: dict[str, str] = {}
        self.listeners: dict[str, set[asyncio.Queue]] = {}
        self.tasks: dict[str, asyncio.Task] = {}
        self.working: dict[str, Deps] = {}  # what each run at work was given
        self.recorders: dict[str, Recorder] = {}  # and who takes down what happens there
        self.sending: set[asyncio.Task] = set()  # recordings on their way to a collector
        self.line: dict[str, asyncio.Event] = {}  # runs that wait for others, the first one first
        self.agenda: dict[str, dict] = {}  # run id -> { days, next }: when to look again
        self.awake = Awake()
        self.clock: asyncio.Task | None = None
        self.closing = False

    async def start(self) -> None:
        await self.db.executescript(
            """create table if not exists runs
                 (id text primary key, question text, model text, status text, created text);
               create table if not exists events
                 (run_id text, seq integer, body text, primary key (run_id, seq));
               create table if not exists agenda
                 (run_id text primary key, days integer, next text);"""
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
        async with self.db.execute("select run_id, days, next from agenda") as rows:
            async for run_id, days, due in rows:
                if run_id in self.runs:
                    self.agenda[run_id] = {"days": days, "next": due}
        for run_id in [i for i, run in self.runs.items() if run["status"] == "queued"]:
            await self._rejoin(run_id)
        self.clock = asyncio.create_task(self._keep_agenda())

    async def close(self) -> None:
        self.closing = True
        self.clock.cancel()
        await asyncio.gather(*(self._halt(run_id) for run_id in list(self.tasks)))
        if self.sending:  # recordings on their way get a moment, but nobody waits for a collector
            await asyncio.wait(self.sending, timeout=LAST_WORDS)
        self.awake.update(busy=False)

    async def _rejoin(self, run_id: str) -> None:
        """Put a run back in line that was there when the server went down."""
        state = await self.graph.aget_state(self._config(run_id))
        if any("failed" not in pause.value for pause in state.interrupts):
            # It was about to go on with a decision of the user, and that is lost.
            self.runs[run_id]["status"] = "waiting"
            await self._publish(run_id, {"type": "status", "status": "waiting"})
            await self._save_status(run_id)
        else:
            self._launch(run_id, self._next_input(run_id, state))

    async def _save_status(self, run_id: str) -> None:
        status = self.runs[run_id]["status"]
        await self.db.execute("update runs set status = ? where id = ?", (status, run_id))
        await self.db.commit()

    async def create(
        self,
        question: str,
        auto_approve: bool,
        follows: str = "",
        model: str = "",
        depth: str = "normal",
        look: dict | None = None,
        again: str = "",
        **options: bool,
    ) -> dict:
        """Start a run. `options` are the optional steps that the user chose for it, and `model` is
        for the whole team, if it is not to be the usual one. For `look`, see choices.Look. `again`
        is the id of an earlier run with the same question, to tell what has changed since."""
        run, researchers = self._new_run(question, model), self._own_researchers(model)
        look = look or {}
        only_documents = look.get("web") is False and look.get("papers") is False
        shared = self.models.may_see_documents(model or self.models.team, researchers)
        if only_documents and not shared:
            raise ModelSetupError(KEPT_HOME)
        chosen = options | {"follows": follows, "researchers": researchers}
        chosen |= {"auto_approve": auto_approve}
        chosen |= {"look": look, "depth": "" if depth == "normal" else depth, "again": again}
        now = {"at": round(time.time(), 1)}
        await self._add(run, [event | now for event in noted(chosen)])
        self._launch(run["id"], self._input(run, chosen))
        return run

    def _input(self, run: dict, chosen: dict) -> dict:
        """What the graph starts with."""
        question = run["question"]
        chosen = chosen | {"quick": chosen.get("depth") == "quick"}
        if parent := self.runs.get(chosen.get("follows")):
            # On its own, "What about Norway?" would mean nothing to the agents.
            question = f"{question} (a follow-up to: {parent['question']})"
        return {"run_id": run["id"], "question": question, "auto_approve": False} | chosen

    def _own_researchers(self, model: str) -> str:
        """The researchers' model. If another one than usual is chosen, everyone works with it."""
        return "" if model and model != self.models.team else self.models.researchers

    async def branch(
        self,
        run_id: str,
        plan: list[str] | None,
        choices: dict[str, Choice],
        model: str = "",
        **options: bool,
    ) -> dict:
        """Start a new version of a run, from the research it already has. Raises ValueError if
        the changes would leave nothing to work with."""
        old = self.runs[run_id]
        notes = {e["id"]: e["note"] for e in self.events[run_id] if e["type"] == "findings"}
        if old["status"] in ("running", "queued"):
            raise Conflict("Stop this run first, or wait until it is finished.")
        saved = await self.graph.aget_state(self._config(run_id))
        if not saved.values.get("findings"):
            raise Conflict("This run has no research to reuse yet.")
        seed, added, fewer = carry_over(saved.values, plan, choices)
        looked_at = not {"research", "collect", "review"} & set(saved.next)
        reviewed = looked_at and not fewer and not saved.values.get("quick")
        run = self._new_run(old["question"], model, branch_of=run_id)
        seed["run_id"] = run["id"]
        step = first_step(seed, added, reviewed, **options)
        # The state goes first, so that a crash can't leave a run that would start from nothing.
        await self.graph.aupdate_state(
            self._config(run["id"]),
            Command(goto=step, update=seed | options),
            as_node="review",
        )
        if self.deps.shelf:
            await asyncio.to_thread(self.deps.shelf.share, run_id, run["id"])
        chosen = options | {"researchers": self._own_researchers(model)}
        chosen |= {"look": saved.values.get("look") or {}}
        await self._add(run, history(run_id, seed, added, notes, reviewed) + noted(chosen))
        self._launch(run["id"], None)
        return run

    def _new_run(self, question: str, model: str = "", branch_of: str | None = None) -> dict:
        self.models.find(model or self.models.team)  # better now than when the run has started
        return {
            "id": uuid.uuid4().hex,
            "question": question,
            "status": "running",
            "model": label(model or self.models.team),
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

    async def ask(self, run_id: str, question: str, about: str = "") -> dict:
        """Answer a question about a finished report, from its quotes and from the pages that the
        team has read for it. `about` is the passage of the report that it is about, if any."""
        if self.runs[run_id]["status"] != "done":
            raise Conflict("You can ask about a report once it is finished.")
        state = (await self.graph.aget_state(self._config(run_id))).values
        sources = state.get("sources")
        if not sources:
            raise Conflict("This report has no evidence to answer from.")
        rejected = state.get("rejected", {})
        findings = usable(state["findings"], rejected)
        deps = await self.models.equip(self.deps)
        if not deps.documents and any(map(is_private, sources)):
            raise ModelSetupError(KEPT_HOME)
        started = time.monotonic()
        text = ""
        with get_usage_metadata_callback() as usage:
            pages = await asyncio.to_thread(deps.shelf.of_run, run_id) if deps.shelf else {}
            asked = f"{question} {about}".strip()
            # What an earlier answer has added to the sources of the report keeps its number, too.
            added = self._sources(run_id).values()
            sources = [*sources, *(s for s in added if s["url"] not in {k["url"] for k in sources})]
            sources, more = await more_evidence(deps.llm, asked, state["question"], sources, pages)
            passage = f"It is about this passage of the report:\n{about}\n\n" if about else ""
            user = (
                f"Follow-up question: {question}\n\n{passage}"
                f"Original question: {state['question']}\n\nReport:\n{state['report']}\n\n"
                f"Findings (the source id is the number to cite):\n"
                f"{prompts.findings_block([*more, *findings], sources, rejected)}"
            )
            data = {"follow_up": question, "findings": [*more, *findings], "sources": sources}
            async for part in deps.llm.write(prompts.system(prompts.ANSWER), user, data):
                text = "" if part is None else text + part
            text = ranges_spelled_out(text)
            text = strip_unknown_citations(text, max(s["n"] for s in sources)).strip()
            if not text:
                raise ModelOutputError("The model returned an empty answer.")
            doubts = await unproven(deps.llm, text, sources, question)
        if run_id not in self.runs:
            raise Conflict("This run was deleted.")
        cited = cited_numbers(text)
        answer = {"type": "answer", "question": question, "text": text, "doubts": doubts}
        answer |= {"about": about, "sources": [s for s in sources if s["n"] in cited]}
        await self._publish(run_id, answer)
        await self._publish_usage(run_id, usage, started)
        return answer

    def overview(self) -> list[dict]:
        """Every run, newest first. A waiting one says what it waits for, "plan" or "evidence", one
        in line says which place it has, and a followed one says when the team looks again."""
        places = {run_id: n for n, run_id in enumerate(self.line, 1)}
        return [
            run
            | {
                "waits_for": asked and PAUSES[asked["type"]],
                "place": places.get(run["id"]),
                "again": self.agenda.get(run["id"]),
                "brief": self.brief(run["id"]),
            }
            for run in reversed(self.runs.values())
            for asked in [self._asked(run["id"])]
        ]

    def brief(self, run_id: str) -> dict:
        """What an entry in the list tells about a run besides its state."""
        options, events = self._options(run_id), self.events[run_id]
        brief = {key: options.get(key, "") for key in ("depth", "follows")}
        brief["looks_again"] = options.get("again", "")
        if report := next((e for e in reversed(events) if e["type"] == "report"), None):
            brief |= {
                "short": short_answer(report["report"])[:400],
                "sources": len(report["sources"]),
                "doubts": len(report.get("doubts", [])),
            }
        return brief

    def _sources(self, run_id: str) -> dict[int, dict]:
        """The sources of a report and of the answers about it, by their numbers."""
        return {
            source["n"]: source
            for event in self.events[run_id]
            if event["type"] in ("answer", "report")
            for source in event.get("sources", [])
        }

    async def pages(self, run_id: str) -> dict[int, dict]:
        """What stands behind the sources of a run, by their numbers, as far as it was kept: pages
        that the team has read, and passages of the user's files."""
        shelf, library = self.deps.shelf, self.deps.library
        read = await asyncio.to_thread(shelf.of_run, run_id) if shelf else {}
        kept = {}
        for n, source in self._sources(run_id).items():
            if source["url"].startswith("doc://"):
                if text := await asyncio.to_thread(library.passage, source["url"]):
                    kept[n] = {"text": text, "read_at": ""}
            elif page := read.get(source["url"]):
                kept[n] = {"text": page["text"], "read_at": page["read_at"]}
        return kept

    async def trace(self, run_id: str) -> list[dict]:
        """What each of the team did and when, also in a run that is still at work."""
        known = await asyncio.to_thread(self.traces.of_run, run_id)
        now = self.recorders[run_id].spans.values() if run_id in self.recorders else ()
        return known + [
            {key: value for key, value in span.items() if key not in CONTENTS} for span in now
        ]

    async def trace_words(self, run_id: str, span: str) -> dict | None:
        """What a model got and gave in one of these steps."""
        if run_id in self.recorders and (live := self.recorders[run_id].spans.get(span)):
            return {key: live[key] for key in CONTENTS if key in live}
        return await asyncio.to_thread(self.traces.words, run_id, span)

    def find(self, text: str) -> list[dict]:
        """Where these words stand in reports, quotes and answers."""
        return finder.search(((r, self.events[i]) for i, r in reversed(self.runs.items())), text)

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

    async def resume(self, run_id: str, model: str = "") -> None:
        """Continue a stopped or failed run from its last checkpoint, with another model if one is
        given."""
        run = self.runs[run_id]
        if run["status"] not in ("stopped", "failed"):
            raise Conflict("Only a stopped or failed run can be continued.")
        if model:
            self.models.find(model)
        run["status"] = "running"  # claimed before the await, so two clicks can't both start it
        if model and label(model) != run["model"]:
            before, run["model"] = run["model"], label(model)
            await self.db.execute("update runs set model = ? where id = ?", (run["model"], run_id))
            event = {"type": "model", "model": run["model"], "before": before}
            await self._publish(run_id, event)
        state = await self.graph.aget_state(self._config(run_id))
        self._launch(run_id, self._next_input(run_id, state))

    def _next_input(self, run_id: str, state) -> dict | Command | None:
        """What the graph needs to go on from where this run stands."""
        if not state.values:  # it was cut off before its first step was saved
            return self._input(self.runs[run_id], self._options(run_id))
        if any("failed" in pause.value for pause in state.interrupts):
            return Command(resume=True)  # answers the pause in `collect`
        return None

    def _options(self, run_id: str) -> dict:
        """What was chosen with the question."""
        chosen = next((e for e in self.events[run_id] if e["type"] == "options"), {})
        return {k: v for k, v in chosen.items() if k not in ("type", "at")}

    async def start_now(self, run_id: str) -> None:
        """Let a run begin that is in line, beside those at work."""
        if run_id not in self.line:
            raise Conflict("This run is not in line.")
        self._call(run_id)

    async def again(self, run_id: str) -> dict:
        """Research the question of a report anew, and tell what has changed since."""
        if self.runs[run_id]["status"] != "done":
            raise Conflict("Wait until the report is finished.")
        old = self._options(run_id)
        model = self.runs[run_id]["model"].replace(": ", ":", 1)
        return await self.create(
            self.runs[run_id]["question"],
            auto_approve=True,
            follows=old.get("follows", ""),
            model=model if self.models.usable(model) else "",
            depth=old.get("depth") or "normal",
            look=old.get("look"),
            again=run_id,
            settle_disagreements=old.get("settle_disagreements", False),
        )

    async def look_again(self, run_id: str, days: int) -> None:
        """Research the question again every so many days, or no more if that is 0."""
        if days and self.runs[run_id]["status"] != "done":
            raise Conflict("Wait until the report is finished.")
        await self.db.execute("delete from agenda where run_id = ?", (run_id,))
        self.agenda.pop(run_id, None)
        if days:
            due = (datetime.now(UTC) + timedelta(days=days)).isoformat()
            await self.db.execute("insert into agenda values (?, ?, ?)", (run_id, days, due))
            self.agenda[run_id] = {"days": days, "next": due}
        await self.db.commit()

    async def look_at_agenda(self, now: datetime | None = None) -> None:
        """Start whatever is due. What came due while the server was down starts now."""
        time_ = (now or datetime.now(UTC)).isoformat()
        for run_id, plan in list(self.agenda.items()):
            if plan["next"] > time_:
                continue
            try:
                new = await self.again(run_id)
            except (Conflict, ModelSetupError):  # tomorrow it may work
                log.warning("Could not look again at %s", run_id, exc_info=True)
                self.agenda[run_id]["next"] = (datetime.now(UTC) + timedelta(days=1)).isoformat()
                continue
            # From now on, the new report is the one to compare with.
            await self.look_again(run_id, 0)
            due = (datetime.now(UTC) + timedelta(days=plan["days"])).isoformat()
            self.agenda[new["id"]] = {"days": plan["days"], "next": due}
            row = (new["id"], plan["days"], due)
            await self.db.execute("insert into agenda values (?, ?, ?)", row)
            await self.db.commit()

    async def _keep_agenda(self) -> None:
        while True:
            try:
                await self.look_at_agenda()
            except Exception:  # the next look may do better
                log.exception("Looking at the agenda failed")
            await asyncio.sleep(AGENDA_CHECK)

    async def hurry(self, run_id: str) -> None:
        """Have the report written now. Whoever is at work finishes that step, and nobody else
        begins."""
        kinds = {e["type"] for e in self.events[run_id]}
        if self.runs[run_id]["status"] != "running" or run_id not in self.working:
            raise Conflict("This run is not working right now.")
        if "draft_start" in kinds:
            raise Conflict("The report is being written already.")
        if not any(e["type"] == "findings" and e["findings"] for e in self.events[run_id]):
            raise Conflict("Nobody has come back with evidence yet, so there is nothing to write.")
        if not self.working[run_id].hurry:
            self.working[run_id].hurry = True
            await self._publish(run_id, {"type": "hurry"})

    async def recheck(self, run_id: str) -> dict:
        """Open the pages behind a report again, and see whether its quotes are still there."""
        reports = [e for e in self.events[run_id] if e["type"] == "report"]
        if not reports:
            raise Conflict("This run has no report yet.")
        turn = asyncio.Semaphore(5)

        async def look(source: dict) -> str:
            """ "same", "changed", "gone" or "closed"."""
            quotes = [e["quote"] for e in source["evidence"]]
            async with turn:
                try:
                    async with asyncio.timeout(40):
                        where = source.get("copy") or source.get("link") or source["url"]
                        text = await self.deps.fetch(where)
                except (FetchError, TimeoutError):
                    return "closed"
            there = [await asyncio.to_thread(quote_in_text, quote, text) for quote in quotes]
            return "same" if all(there) else "changed" if any(there) else "gone"

        # A search preview was never on the page in these words, and a file on this computer stays.
        pages = {
            s["url"]: s | {"evidence": [e for e in s["evidence"] if not e.get("preview")]}
            for s in reports[-1]["sources"]
            if not is_private(s)
        }
        pages = {url: s for url, s in pages.items() if s["evidence"]}
        states = await asyncio.gather(*(look(s) for s in pages.values()))
        if run_id not in self.runs:
            raise Conflict("This run was deleted.")
        event = {"type": "recheck", "sources": dict(zip(pages, states, strict=True))}
        await self._publish(run_id, event)
        return event

    async def stop(self, run_id: str) -> None:
        if self.runs[run_id]["status"] not in ("running", "queued"):
            raise Conflict("This run is not working right now.")
        await self._halt(run_id)

    async def _halt(self, run_id: str) -> None:
        """Stop a run's task and wait until its final status is saved."""
        await asyncio.sleep(0)  # a task cancelled before its first step would never report back
        if task := self.tasks.get(run_id):
            if self.runs[run_id]["status"] in ("running", "queued"):  # else it is only saving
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
        await self.db.execute("delete from agenda where run_id = ?", (run_id,))
        await self.db.commit()
        if self.deps.shelf:
            await asyncio.to_thread(self.deps.shelf.forget, run_id)
        await asyncio.to_thread(self.traces.forget, run_id)
        for table in (self.runs, self.events, self.drafts, self.listeners, self.agenda):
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
            "recursion_limit": 60,
        }

    async def _equipped(self, run_id: str) -> Deps:
        """What the graph needs from outside, with the models that this run was started with."""
        team, researchers = self.runs[run_id]["model"].replace(": ", ":", 1), ""
        for event in self.events[run_id]:
            if event["type"] == "options":
                researchers = event.get("researchers", "")
            elif event["type"] == "model":  # chosen later, for everyone
                researchers = ""
        deps = await self.models.equip(self.deps, team, researchers)
        deps.settings = deps.settings.at_depth(self._depth(run_id))
        deps.fresh = bool(self._options(run_id).get("again"))
        return deps

    def _depth(self, run_id: str) -> str:
        chosen = (e.get("depth") for e in self.events[run_id] if e["type"] == "options")
        return next(chosen, "") or "normal"

    def times(self) -> dict[str, dict[str, list[int]]]:
        """How many seconds of work each finished report took, the newest last, by model and by how
        thorough it was."""
        times: dict[str, dict[str, list[int]]] = {}
        for run_id, run in self.runs.items():
            if run["status"] != "done" or run.get("branch_of"):
                continue  # a new version is quicker, because it uses earlier research again
            # Before the team learned to work much faster, no draft came with a "balance".
            drafts = [e for e in self.events[run_id] if e["type"] == "draft_start"]
            if not any("balance" in draft for draft in drafts):
                continue
            seconds, last = 0, ""
            for event in self.events[run_id]:
                if event["type"] == "usage" and last != "answer":
                    seconds += event.get("seconds", 0)
                last = event["type"]
            if seconds:
                model = times.setdefault(run["model"].replace(": ", ":", 1), {})
                model.setdefault(self._depth(run_id), []).append(seconds)
        return times

    def _at_home(self, run_id: str) -> bool:
        """Whether a run's model shares the memory of this computer, which has room for one."""
        try:
            model = self.models.find(self.runs[run_id]["model"].replace(": ", ":", 1))
        except ModelSetupError:
            return False
        return model.home and model.small

    def _has_room(self, run_id: str) -> bool:
        home = self._at_home(run_id)
        others = [i for i in self.tasks if i != run_id and self.runs[i]["status"] == "running"]
        busy = sum(self._at_home(other) == home for other in others)
        return busy < (1 if home else MOST_AT_ONCE)

    def _call(self, run_id: str) -> None:
        """Tell a run in line that it is its turn."""
        self.runs[run_id]["status"] = "running"  # so the place is taken from now on
        self.line.pop(run_id).set()

    def _launch(self, run_id: str, graph_input) -> None:
        """Have a run begin, or put it in line."""
        if self._has_room(run_id):
            self.runs[run_id]["status"] = "running"
        else:
            self.runs[run_id]["status"] = "queued"
            self.line[run_id] = asyncio.Event()
        task = asyncio.create_task(self._drive(run_id, graph_input))
        self.tasks[run_id] = task
        task.add_done_callback(
            lambda t: self.tasks.pop(run_id) if self.tasks.get(run_id) is t else None
        )

    async def _drive(self, run_id: str, graph_input) -> None:
        usage, recorder, started = UsageMetadataCallbackHandler(), Recorder(), 0.0
        status, extra = "failed", {}
        try:
            if turn := self.line.get(run_id):
                await self._publish(run_id, {"type": "status", "status": "queued"})
                await self._save_status(run_id)
                await turn.wait()
            started = time.monotonic()
            await self._publish(run_id, {"type": "status", "status": "running"})
            await self._save_status(run_id)
            self.awake.update(busy=True)
            deps = self.working[run_id] = recorder.watch(await self._equipped(run_id))
            self.recorders[run_id] = recorder
            if not deps.documents:  # another model may have quoted them before
                found = (await self.graph.aget_state(self._config(run_id))).values.get("findings")
                if any(map(is_private, found or [])):
                    raise ModelSetupError(KEPT_HOME)
            config = {"callbacks": [usage, recorder], "max_concurrency": RESEARCHERS}
            stream = self.graph.astream(
                graph_input,
                self._config(run_id) | config,
                context=deps,
                stream_mode=["custom", "updates"],
                subgraphs=True,
            )
            status = "done"
            limit = self.deps.settings.max_tokens
            async with aclosing(stream):
                async for namespace, mode, data in stream:
                    if mode == "custom":
                        await self._publish(run_id, data)
                        if data["type"] == "report":
                            await self._compare(run_id, data)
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
            if self.closing and not started:  # it stays in line for the next time
                self.line.pop(run_id, None)
                self.runs[run_id]["status"] = "queued"
                await self._save_status(run_id)
                return
            status = "stopped"
        except Exception as error:
            log.exception("Run %s failed", run_id)
            status, extra = "failed", {"error": explain(error)}
        await self._keep_trace(run_id, recorder)
        for table in (self.drafts, self.working, self.recorders, self.line):
            table.pop(run_id, None)
        if started:
            await self._publish_usage(run_id, usage, started)
        # The status and its event change together, with no await between them, so a tab that
        # connects right now sees both or neither.
        self.runs[run_id]["status"] = status
        await self._publish(run_id, {"type": "status", "status": status, **extra})
        await self._save_status(run_id)
        if not self.closing:
            for other in list(self.line):
                if self._has_room(other):
                    self._call(other)
        self.awake.update(busy=any(run["status"] == "running" for run in self.runs.values()))

    async def _keep_trace(self, run_id: str, recorder: Recorder) -> None:
        """Save the recording, and send it on if somebody collects them."""
        if not (spans := recorder.finished()):
            return
        try:
            await asyncio.to_thread(self.traces.keep, run_id, spans)
        except Exception:  # the report matters more
            log.exception("The recording of run %s was not kept", run_id)
        task = asyncio.create_task(export(self.runs[run_id], spans))
        self.sending.add(task)
        task.add_done_callback(self.sending.discard)

    async def _compare(self, run_id: str, report: dict) -> None:
        """Tell what has changed since the report that this run was to look at again."""
        old = self.events.get(self._options(run_id).get("again", ""), [])
        if before := next((e for e in reversed(old) if e["type"] == "report"), None):
            since = {"since": self.runs[self._options(run_id)["again"]]["created"]}
            shelf = self.deps.shelf
            pages = await asyncio.to_thread(shelf.of_run, run_id) if shelf else {}
            told = await asyncio.to_thread(changes, before, report, pages)
            await self._publish(run_id, {"type": "changes", **since, **told})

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
