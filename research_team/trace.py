"""A recording of what each of the team did, when, for how long and with which words.

A report that shows its sources should also show how it was made. So each step of the graph, each
call of a model, each search and each page becomes a span, as OpenTelemetry calls it. The app draws
them on a time line (static/run/trace.js) and opens the very words that a model got and gave.

The recordings stay in data/traces.db. If OTEL_EXPORTER_OTLP_ENDPOINT names a collector, such as
Jaeger, Grafana or Langfuse, they are sent there as well, by the conventions for generative AI and
without the words, unless you allow those.
"""

import asyncio
import json
import logging
import os
import sqlite3
import time
import zlib
from collections.abc import Awaitable, Callable
from contextlib import closing
from copy import copy
from pathlib import Path
from uuid import UUID

import httpx
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.runnables.config import var_child_runnable_config

from .errors import explain

log = logging.getLogger(__name__)
LONGEST = 20_000  # characters kept of one message
MOST = 3_000  # spans kept of one stretch of work

# Node of the graph -> who does it, as the page calls them (static/run/stages.js), and what it is
STEPS = {
    "plan": ("plan", "Plans the research"),
    "seek": ("round", "Searches and reads"),
    "judge": ("round", "Judges sentences"),
    "agent": ("round", "Decides what to do next"),
    "tools": ("round", "Uses its tools"),
    "open_pages": ("round", "Opens pages"),
    "extract": ("round", "Picks quotes"),
    "review": ("review", "Reviews the evidence"),
    "weigh": ("review", "Sorts the sources by their answer"),
    "compare": ("judge", "Looks for contradictions"),
    "settle": ("judge", "Settles contradictions"),
    "write": ("write", "Writes the report"),
    "fact_check": ("check", "Compares statements with quotes"),
    "repair": ("check", "Puts statements right"),
}
AGENTS = {
    "plan": "planner",
    "round": "researcher",
    "review": "reviewer",
    "judge": "judge",
    "write": "writer",
    "check": "fact checker",
}
# What a researcher asks of the outside world (researcher.Deps) -> what the page calls it
TOOLS = {
    "search": ("search", "web_search"),
    "papers": ("search", "search_academic_papers"),
    "fetch": ("page", "read_page"),
    "look_up": ("page", "look_up_paper"),
    "open_copy": ("page", "read_open_copy"),
    "archived_copy": ("page", "read_archived_copy"),
}


def words_of(message) -> str:
    """What a message says, with what it wants to be done."""
    text = message.text
    for call in getattr(message, "tool_calls", None) or []:
        text += f"\n{call['name']}({json.dumps(call['args'], ensure_ascii=False)})"
    return text.strip()[:LONGEST]


class Recorder(BaseCallbackHandler):
    """Listens to one stretch of a run."""

    run_inline = True  # in the order in which things happen, and none of it takes long

    def __init__(self):
        self.spans: dict[str, dict] = {}
        self.inside: dict[UUID, UUID | None] = {}  # what runs -> what it is a part of
        self.lanes: dict[UUID, str] = {}  # a researcher's run -> its question
        self.began = time.time()

    # ---------- What LangChain and LangGraph tell ----------

    def on_chain_start(
        self, serialized, inputs, *, run_id, parent_run_id=None, metadata=None, **more
    ):
        self.inside[run_id] = parent_run_id
        node, name = (metadata or {}).get("langgraph_node"), more.get("name")
        if name != node:
            return
        if node == "research" and isinstance(inputs, dict) and inputs.get("task"):
            self.lanes[run_id] = inputs["task"]["id"]
        if node in STEPS:
            self._open(run_id, parent_run_id, "step", node)

    def on_chain_end(self, outputs, *, run_id, **_):
        self._close(run_id)

    def on_chain_error(self, error, *, run_id, **_):
        # A step that waits for the user or hands over ends with such an "error", too.
        self._close(run_id, None if type(error).__name__.startswith("Graph") else error)

    def on_chat_model_start(
        self, serialized, messages, *, run_id, parent_run_id=None, metadata=None, **more
    ):
        self.inside[run_id] = parent_run_id
        about = metadata or {}
        asked = [{"role": m.type, "text": words_of(m)} for m in messages[0]]
        thoughts = [m.additional_kwargs.get("reasoning_content") for m in messages[0]]
        for said, thought in zip(asked, thoughts, strict=True):
            if thought:  # one that was put into its mouth (llm.py)
                said["thought"] = thought[:LONGEST]
        self._open(run_id, parent_run_id, "model", about.get("ls_model_name") or "model")
        if span := self.spans.get(str(run_id)):
            span |= {"provider": about.get("ls_provider", ""), "asked": asked}

    def on_llm_end(self, response, *, run_id, **_):
        if not (span := self.spans.get(str(run_id))):
            return
        message = getattr(response.generations[0][0], "message", None)
        if message is not None:
            used, meta = message.usage_metadata or {}, message.response_metadata
            span |= {"input": used.get("input_tokens", 0), "output": used.get("output_tokens", 0)}
            span["ended"] = meta.get("done_reason") or meta.get("stop_reason") or ""
            span["ended"] = span["ended"] or meta.get("finish_reason") or ""
            span["said"] = words_of(message)
            if thought := message.additional_kwargs.get("reasoning_content"):
                span["thought"] = thought[:LONGEST]
        self._close(run_id)

    def on_llm_error(self, error, *, run_id, **_):
        self._close(run_id, error)

    # ---------- What the team asks of the outside world ----------

    def watch(self, deps):
        """The same `deps`, with whatever they reach out for on the record."""
        deps = copy(deps)
        for name, (kind, tool) in TOOLS.items():
            setattr(deps, name, self._told(getattr(deps, name), kind, tool))
        return deps

    def _told(self, ask: Callable[..., Awaitable], kind: str, tool: str) -> Callable:
        async def recorded(what, *more):
            config = var_child_runnable_config.get() or {}
            parent = getattr(config.get("callbacks"), "parent_run_id", None)
            id_ = self._open(None, parent, kind, tool)
            # An address, words or a paper, and never the keys that may follow it
            words = what if isinstance(what, str) else getattr(what, "title", "")
            if span := self.spans.get(id_):
                span["asked"] = [{"role": "tool", "text": words[:LONGEST]}]
            try:
                found = await ask(what, *more)
            except BaseException as error:  # also one that nobody waits for any more
                self._close(id_, error)
                raise
            if span := self.spans.get(id_):
                span["said"] = _outcome(found)
            self._close(id_)
            return found

        return recorded

    # ---------- Keeping it ----------

    def _open(self, run_id, parent, kind: str, name: str) -> str:
        id_ = str(run_id or os.urandom(16).hex())
        if len(self.spans) < MOST:
            who, lane = self._whose(run_id or parent, parent)
            if kind == "step":
                who = STEPS[name][0]
            self.spans[id_] = {"id": id_, "kind": kind, "name": name, "who": who, "lane": lane}
            self.spans[id_] |= {"parent": self._step(parent), "start": time.time(), "end": None}
        return id_

    def _close(self, run_id, error: BaseException | None = None) -> None:
        if span := self.spans.get(str(run_id)):
            span["end"] = time.time()
            if error is not None:
                late = isinstance(error, asyncio.CancelledError)
                span["error"] = "Took too long, so nobody waited for it" if late else explain(error)

    def _up(self, run_id):
        """What a run is a part of, from the inside out."""
        while run_id:
            yield run_id
            run_id = self.inside.get(run_id)

    def _step(self, parent) -> str:
        return next((str(r) for r in self._up(parent) if str(r) in self.spans), "")

    def _whose(self, run_id, parent) -> tuple[str, str]:
        """Who of the team is at work there, and on which question."""
        lane = next((self.lanes[r] for r in self._up(run_id) if r in self.lanes), "")
        if not lane:
            lane = next((self.lanes[r] for r in self._up(parent) if r in self.lanes), "")
        step = self.spans.get(self._step(parent))
        return (step["who"] if step else ""), lane

    def finished(self) -> list[dict]:
        """All that happened. What was cut off ends now."""
        now = time.time()
        for span in self.spans.values():
            if span["end"] is None:
                span |= {"end": now, "error": "Cut off"}
        return list(self.spans.values())


def _outcome(found) -> str:
    """What came back from outside, in short. The pages themselves are on the shelf."""
    if isinstance(found, list):
        return "\n".join(f"{r['title']} <{r['url']}>" for r in found)[:LONGEST] or "Nothing"
    if isinstance(found, tuple):
        return f"{len(found[0]):,} characters from {found[1]}"
    if isinstance(found, str):
        return f"{len(found):,} characters"
    return getattr(found, "title", "") or ("Found" if found else "Nothing")


CONTENTS = ("asked", "said", "thought")


class Traces:
    """The recordings of all runs, in one file."""

    def __init__(self, path: Path):
        self.path = path
        with closing(self._connect()) as db, db:
            db.executescript(
                """create table if not exists spans (run_id text, id text, start real, about text,
                     contents blob, primary key (run_id, id));
                   create index if not exists by_time on spans (run_id, start);"""
            )

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10)
        db.execute("pragma journal_mode = wal")
        db.execute("pragma synchronous = normal")
        return db

    def keep(self, run_id: str, spans: list[dict]) -> None:
        rows = []
        for span in spans:
            contents = {key: span[key] for key in CONTENTS if key in span}
            about = {key: value for key, value in span.items() if key not in CONTENTS}
            packed = zlib.compress(json.dumps(contents).encode())
            rows.append((run_id, span["id"], span["start"], json.dumps(about), packed))
        with closing(self._connect()) as db, db:
            db.executemany("insert or replace into spans values (?, ?, ?, ?, ?)", rows)

    def of_run(self, run_id: str) -> list[dict]:
        """What happened, in order, without the words. Of what the team asked for outside, and of
        what a model judged with one word, the words are short, so they are there at once."""
        with closing(self._connect()) as db:
            rows = db.execute(
                "select about, contents from spans where run_id = ? order by start", (run_id,)
            ).fetchall()
        return [json.loads(about) | brief(about, contents) for about, contents in rows]

    def words(self, run_id: str, id_: str) -> dict | None:
        """What a model got and gave, or what was asked of a tool and came back."""
        with closing(self._connect()) as db:
            row = db.execute(
                "select contents from spans where run_id = ? and id = ?", (run_id, id_)
            ).fetchone()
        return json.loads(zlib.decompress(row[0])) if row else None

    def forget(self, run_id: str) -> None:
        with closing(self._connect()) as db, db:
            db.execute("delete from spans where run_id = ?", (run_id,))


def brief(about: str, contents: bytes) -> dict:
    """A few words on what a span was about, for the time line."""
    kind = json.loads(about)["kind"]
    if kind == "step":
        return {}
    words = json.loads(zlib.decompress(contents))
    said = words.get("said", "")
    if kind == "model":
        return {"brief": said if len(said) <= 12 else ""}  # a yes or a no
    return {"brief": words["asked"][0]["text"][:200] if words.get("asked") else ""}


# ---------- OpenTelemetry ----------

INTERNAL, CLIENT, OK, ERROR = 1, 3, 1, 2  # as OTLP numbers the kinds and the states of a span
PROVIDERS = {"gemini": "gcp.gemini", "google_genai": "gcp.gemini"}  # others are called the same
RETRIED = (408, 429, 502, 503, 504)


def otlp_address() -> str:
    """Where to send traces, or nothing. The variables are those of every OpenTelemetry program."""
    if exact := os.environ.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"):
        return exact
    base = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "")
    return f"{base.rstrip('/')}/v1/traces" if base else ""


def otlp_headers() -> dict[str, str]:
    listed = os.environ.get("OTEL_EXPORTER_OTLP_HEADERS", "")
    pairs = (item.partition("=") for item in listed.split(",") if "=" in item)
    return {name.strip(): value.strip() for name, _, value in pairs}


def _typed(value) -> dict:
    if isinstance(value, bool):
        return {"boolValue": value}
    if isinstance(value, int):
        return {"intValue": str(value)}
    if isinstance(value, (list, tuple)):
        return {"arrayValue": {"values": [_typed(item) for item in value]}}
    return {"stringValue": str(value)}


def _span(trace: str, id_: str, parent: str, name: str, kind: int, times, error, about) -> dict:
    start, end = (str(int(at * 1e9)) for at in times)
    about = {key: value for key, value in about.items() if value not in (None, "")}
    if error:
        about["error.type"] = "_OTHER"
    return {
        "traceId": trace,
        "spanId": id_,
        **({"parentSpanId": parent} if parent else {}),
        "name": name,
        "kind": kind,
        "startTimeUnixNano": start,
        "endTimeUnixNano": end,
        "attributes": [{"key": key, "value": _typed(value)} for key, value in about.items()],
        "status": {"code": ERROR, "message": error} if error else {"code": OK},
    }


def otlp(run: dict, spans: list[dict], contents: bool = False) -> dict:
    """A stretch of a run as a request of the OpenTelemetry protocol, in JSON. The run itself is the
    root, and its id the trace's."""
    short = lambda id_: id_.replace("-", "")[-16:]  # noqa: E731  # the first part is only the time
    root = os.urandom(8).hex()
    common = {"gen_ai.conversation.id": run["id"]}
    times = min(s["start"] for s in spans), max(s["end"] for s in spans)
    name = "deep research team"
    about = {"gen_ai.operation.name": "invoke_workflow", "gen_ai.agent.name": name}
    about |= common | {"gen_ai.agent.invocation.root": True}
    if contents:
        about["research.question"] = run["question"]
    out = [_span(run["id"], root, "", f"invoke_workflow {name}", INTERNAL, times, "", about)]
    for span in spans:
        agent = AGENTS.get(span["who"], "")
        about = common | {"gen_ai.agent.name": agent, "research.question_id": span["lane"]}
        kind = INTERNAL
        if span["kind"] == "step":
            title = f"invoke_agent {agent}"
            about |= {"gen_ai.operation.name": "invoke_agent", "research.step": span["name"]}
        elif span["kind"] == "model":
            title, kind = f"chat {span['name']}", CLIENT
            provider = span.get("provider", "")
            about |= {
                "gen_ai.operation.name": "chat",
                "gen_ai.provider.name": PROVIDERS.get(provider, provider) or "unknown",
                "gen_ai.request.model": span["name"],
                "gen_ai.usage.input_tokens": span.get("input", 0),
                "gen_ai.usage.output_tokens": span.get("output", 0),
                "gen_ai.response.finish_reasons": [span["ended"]] if span.get("ended") else "",
            }
            if contents:
                about["gen_ai.input.messages"] = json.dumps(span.get("asked", []))
                about["gen_ai.output.messages"] = json.dumps([span.get("said", "")])
        else:
            title = f"execute_tool {span['name']}"
            about |= {"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": span["name"]}
            about["gen_ai.tool.type"] = "function"
            if contents:
                about["gen_ai.tool.call.arguments"] = json.dumps(span.get("asked", []))
        parent = short(span["parent"]) if span["parent"] else root
        times = span["start"], span["end"]
        error = span.get("error", "")
        out.append(_span(run["id"], short(span["id"]), parent, title, kind, times, error, about))
    service = os.environ.get("OTEL_SERVICE_NAME", "deep-research-team")
    resource = {"attributes": [{"key": "service.name", "value": _typed(service)}]}
    scope = {"scope": {"name": "research_team.trace"}, "spans": out}
    return {"resourceSpans": [{"resource": resource, "scopeSpans": [scope]}]}


async def export(run: dict, spans: list[dict]) -> bool:
    """Send a stretch of a run to the collector, if there is one. A collector that is down must not
    cost anybody a report, so a failure is only noted."""
    address = otlp_address()
    if not address or not spans:
        return False
    contents = os.environ.get("OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT", "")
    body = otlp(run, spans, contents.lower() in ("true", "1"))
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            for wait in (1, 3, None):
                reply = await client.post(address, json=body, headers=otlp_headers())
                if reply.status_code not in RETRIED or wait is None:
                    break
                await asyncio.sleep(wait)
            reply.raise_for_status()
    except httpx.HTTPError as error:
        log.warning("The trace of a run did not reach %s: %s", address, type(error).__name__)
        return False
    return True
