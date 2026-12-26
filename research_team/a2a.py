"""Lets agents of other makers give this team a task, through the A2A protocol, version 1.0.

An agent first reads the card at /.well-known/agent-card.json, which tells what the team can do and
how to sign in. Then it calls /a2a with JSON-RPC and a key from the settings. A task is a run, so
whoever is at the page sees it, too, and a question in the context of an earlier one is a follow-up.

The names and shapes are those of https://a2a-protocol.org/latest/specification/ (a2a.proto).
"""

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, StreamingResponse

from .errors import ModelSetupError
from .report import all_sources, last, report_markdown
from .runs import END_STATES, Conflict, RunManager

VERSION = "1.0"
STATES = {
    "queued": "TASK_STATE_SUBMITTED",
    "running": "TASK_STATE_WORKING",
    "waiting": "TASK_STATE_INPUT_REQUIRED",
    "done": "TASK_STATE_COMPLETED",
    "failed": "TASK_STATE_FAILED",
    "stopped": "TASK_STATE_CANCELED",
}
STEPS = {  # events that are worth telling another agent, and what to say about them
    "round": lambda e: f"Researching {many(len(e['questions']), 'question')}",
    "review": lambda _: "The evidence was reviewed",
    "disagreements": lambda _: "Looking into disagreements between sources",
    "draft_start": lambda _: "Writing the report",
    "fact_check": lambda e: f"Comparing {many(e['count'], 'statement')} with the quotes",
}
DEPTHS = ("quick", "normal", "thorough")
LONGEST, PAGE = 1000, 50  # characters of a question, and tasks in one list
YES = ("approve", "approved", "yes", "ok", "okay", "go", "go ahead")

router = APIRouter()


class RpcError(Exception):
    """An answer that says why something can't be done, by the codes of the protocol."""

    def __init__(self, code: int, text: str, reason: str = ""):
        super().__init__(text)
        self.code, self.reason = code, reason

    def body(self) -> dict:
        error: dict = {"code": self.code, "message": str(self)}
        if self.reason:
            kind = "type.googleapis.com/google.rpc.ErrorInfo"
            error["data"] = [{"@type": kind, "reason": self.reason, "domain": "a2a-protocol.org"}]
        return error


def many(count: int, what: str) -> str:
    return f"{count} {what}{'' if count == 1 else 's'}"


def invalid(text: str) -> RpcError:
    return RpcError(-32602, text)


def not_found() -> RpcError:
    return RpcError(-32001, "There is no task with this id.", "TASK_NOT_FOUND")


def unsupported(text: str) -> RpcError:
    return RpcError(-32004, text, "UNSUPPORTED_OPERATION")


# ---------- What this agent is ----------


def card(base: str) -> dict:
    """The card, for the address under which somebody has asked for it."""
    skill = {
        "id": "research",
        "name": "Research a question",
        "description": "Searches the web, journal articles and the owner's documents in parallel, "
        "reviews what it finds, and writes a report. Each statement cites a source, comes with a "
        "word-for-word quote from it, and has been checked against that quote.",
        "tags": ["research", "web search", "fact checking", "citations"],
        "examples": [
            "Do heat pumps save money in cold climates?",
            "Does working from home make people more productive?",
        ],
    }
    return {
        "name": "Deep research team",
        "description": "A team of AI agents that researches a question and proves each statement "
        "of its report with a quote. Put a depth of quick, normal or thorough into the metadata of "
        "your message. A further question in the same context is a follow-up.",
        "version": "1.0.0",
        "supportedInterfaces": [
            {"url": f"{base}/a2a", "protocolBinding": "JSONRPC", "protocolVersion": VERSION}
        ],
        "capabilities": {"streaming": True, "pushNotifications": False},
        "defaultInputModes": ["text/plain"],
        "defaultOutputModes": ["text/markdown", "application/json"],
        "securitySchemes": {
            "key": {
                "httpAuthSecurityScheme": {
                    "scheme": "Bearer",
                    "description": "A key for other programs, which the owner makes in the app.",
                }
            }
        },
        "securityRequirements": [{"schemes": {"key": {"list": []}}}],
        "skills": [skill],
    }


# ---------- Runs as tasks ----------


def moment(at: float | None) -> str:
    time = datetime.fromtimestamp(at, UTC) if at else datetime.now(UTC)
    return time.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def context_of(manager: RunManager, run_id: str) -> str:
    """The first run of a chain of follow-ups stands for all of them."""
    while before := manager.brief(run_id)["follows"]:
        if before not in manager.runs:
            break
        run_id = before
    return run_id


def says(run_id: str, context: str, text: str, n: int) -> dict:
    about = {"messageId": f"{run_id}-{n}", "taskId": run_id, "contextId": context}
    return about | {"role": "ROLE_AGENT", "parts": [{"text": text, "mediaType": "text/plain"}]}


def status(manager: RunManager, run_id: str, context: str) -> dict:
    run, events = manager.runs[run_id], manager.events[run_id]
    told = {"state": STATES[run["status"]]}
    told["timestamp"] = moment(events[-1].get("at") if events else None)
    text = ""
    if run["status"] == "waiting":
        text = "Send another message for this task. "
        if asked := next((e for e in reversed(events) if e["type"] == "approval"), None):
            plan = "\n".join(f"- {q['question']}" for q in asked["questions"])
            text += f"Say yes to this plan, or what to change:\n{plan}"
        else:
            text = "The owner has to choose the evidence in the app."
    elif run["status"] == "failed" and events:
        text = events[-1].get("error", "")
    return told | ({"message": says(run_id, context, text, len(events))} if text else {})


def artifacts(manager: RunManager, run_id: str) -> list[dict]:
    """The report as text, and what it rests on as data."""
    events = manager.events[run_id]
    if manager.runs[run_id]["status"] != "done" or not (report := last(events, "report")):
        return []
    keys = ("n", "title", "url", "date", "kind")
    sources = [
        {key: source.get(key, "") for key in keys}
        | {"quotes": [e["quote"] for e in source["evidence"]]}
        for source in all_sources(report, events)
    ]
    doubts = [{key: d[key] for key in ("statement", "reason")} for d in report.get("doubts", [])]
    data = {"sources": sources, "doubts": doubts, "warnings": report.get("warnings", [])}
    text = report_markdown(manager.runs[run_id]["question"], events)
    return [
        {
            "artifactId": f"{run_id}-report",
            "name": "Report",
            "description": "The report in Markdown, and its sources with their quotes as data.",
            "parts": [
                {"text": text, "mediaType": "text/markdown"},
                {"data": data, "mediaType": "application/json"},
            ],
        }
    ]


def task(manager: RunManager, run_id: str, with_artifacts: bool = True) -> dict:
    context = context_of(manager, run_id)
    told = {"id": run_id, "contextId": context, "status": status(manager, run_id, context)}
    found = artifacts(manager, run_id) if with_artifacts else []
    return told | ({"artifacts": found} if found else {})


# ---------- The methods ----------


def known(manager: RunManager, params: dict) -> str:
    run_id = params.get("id")
    if not isinstance(run_id, str) or run_id not in manager.runs:
        raise not_found()
    return run_id


async def take(manager: RunManager, params: dict) -> str:
    """Begin what a message asks for, or pass on an answer that a task waits for."""
    message = params.get("message")
    if not isinstance(message, dict) or not isinstance(message.get("parts"), list):
        raise invalid("Send a message with parts.")
    texts = [p["text"] for p in message["parts"] if isinstance(p, dict) and p.get("text")]
    question = " ".join(" ".join(map(str, texts)).split())
    if run_id := message.get("taskId"):
        if not question:
            raise invalid("Send your answer as text.")
        return answer(manager, known(manager, {"id": run_id}), question)
    if not 3 <= len(question) <= LONGEST:
        raise invalid(f"Send a question as text, with 3 to {LONGEST} characters.")
    about = (params.get("metadata") or {}) | (message.get("metadata") or {})
    depth = about.get("depth", "normal")
    if depth not in DEPTHS:
        raise invalid(f"The depth is one of these: {', '.join(DEPTHS)}.")
    follows = ""
    if context := message.get("contextId"):
        same = [i for i in manager.runs if context_of(manager, i) == context]
        if not same:
            raise invalid("There is no such context. Leave it out to begin a new one.")
        follows = next((i for i in reversed(same) if manager.runs[i]["status"] == "done"), "")
        if not follows:  # a new task would be in a context of its own, against the protocol
            raise unsupported("Nothing in this context is finished yet, so nothing can follow it.")
    run = await manager.create(question, auto_approve=True, depth=depth, follows=follows)
    return run["id"]


def answer(manager: RunManager, run_id: str, text: str) -> str:
    run = manager.runs[run_id]
    if run["status"] != "waiting":
        raise unsupported("This task takes no more messages. Begin a new one in its context.")
    if text.lower().rstrip(".!") in YES:
        manager.answer(run_id, {"action": "approve", "questions": None})
    else:
        manager.answer(run_id, {"action": "revise", "feedback": text[:LONGEST]})
    return run_id


def resting(manager: RunManager, run_id: str) -> bool:
    return manager.runs[run_id]["status"] in {*END_STATES, "waiting"}


async def updates(manager: RunManager, run_id: str) -> AsyncIterator[dict]:
    """The task, then what happens to it, until it is over or waits for an answer."""
    context, start = context_of(manager, run_id), len(manager.events[run_id])
    yield {"task": task(manager, run_id)}
    if resting(manager, run_id):
        return
    about = {"taskId": run_id, "contextId": context}
    async for n, event in manager.follow(run_id, start):
        if event["type"] in STEPS:
            text = STEPS[event["type"]](event)
            now = {"state": STATES["running"], "timestamp": moment(event.get("at"))}
            now["message"] = says(run_id, context, text, n)
            yield {"statusUpdate": about | {"status": now}}
        elif event["type"] == "status" and event["status"] in {*END_STATES, "waiting"}:
            for found in artifacts(manager, run_id):
                yield {"artifactUpdate": about | {"artifact": found, "lastChunk": True}}
            yield {"statusUpdate": about | {"status": status(manager, run_id, context)}}
            return


async def send(manager: RunManager, params: dict) -> dict:
    run_id = await take(manager, params)
    if not (params.get("configuration") or {}).get("returnImmediately"):
        async for _ in updates(manager, run_id):
            pass
    return {"task": task(manager, run_id)}


async def get_task(manager: RunManager, params: dict) -> dict:
    return task(manager, known(manager, params))


async def list_tasks(manager: RunManager, params: dict) -> dict:
    size = params.get("pageSize") or PAGE
    start = params.get("pageToken") or "0"
    if not isinstance(size, int) or not 1 <= size <= 100 or not str(start).isdecimal():
        raise invalid("The page size is 1 to 100, and the token is one that you got from here.")
    wanted, context = params.get("status"), params.get("contextId")
    found = [
        run_id
        for run_id in reversed(manager.runs)
        if (not wanted or STATES[manager.runs[run_id]["status"]] == wanted)
        and (not context or context_of(manager, run_id) == context)
    ]
    first, full = int(start), bool(params.get("includeArtifacts"))
    end = first + size
    return {
        "tasks": [task(manager, run_id, full) for run_id in found[first:end]],
        "nextPageToken": str(end) if end < len(found) else "",
        "pageSize": size,
        "totalSize": len(found),
    }


async def cancel(manager: RunManager, params: dict) -> dict:
    run_id = known(manager, params)
    if manager.runs[run_id]["status"] not in ("running", "queued"):
        raise RpcError(-32002, "This task is not at work.", "TASK_NOT_CANCELABLE")
    await manager.stop(run_id)
    return task(manager, run_id)


METHODS = {"SendMessage": send, "GetTask": get_task, "ListTasks": list_tasks, "CancelTask": cancel}


async def begin_stream(manager: RunManager, method: str, params: dict) -> AsyncIterator[dict]:
    """What to stream. Whatever is wrong with the request comes out before the first event."""
    if method == "SendStreamingMessage":
        return updates(manager, await take(manager, params))
    run_id = known(manager, params)
    if manager.runs[run_id]["status"] in END_STATES:
        raise unsupported("This task is over. Read its result with GetTask.")
    return updates(manager, run_id)


def manager_of(request: Request) -> RunManager:
    return request.app.state.manager


Runs = Annotated[RunManager, Depends(manager_of)]


@router.get("/.well-known/agent-card.json")
async def read_card(request: Request) -> dict:
    return card(str(request.base_url).rstrip("/"))


@router.post("/a2a")
async def call(request: Request, manager: Runs):
    """One JSON-RPC call."""
    id_ = None

    def reply(**body) -> dict:
        return {"jsonrpc": "2.0", "id": id_, **body}

    try:
        try:
            asked = await request.json()
        except ValueError as error:
            raise RpcError(-32700, "This is not JSON.") from error
        if not isinstance(asked, dict) or asked.get("jsonrpc") != "2.0":
            raise RpcError(-32600, "Send one JSON-RPC 2.0 request.")
        id_, method = asked.get("id"), asked.get("method")
        params = asked.get("params") or {}
        spoken = request.headers.get("a2a-version") or request.query_params.get("A2A-Version", "")
        if spoken.split(".")[0] != VERSION.split(".")[0]:  # without the header it would be 0.3
            text = f"Send the header A2A-Version: {VERSION}. This agent speaks no other version."
            raise RpcError(-32009, text, "VERSION_NOT_SUPPORTED")
        if not isinstance(params, dict):
            raise invalid("The params are an object.")
        try:
            if method in ("SendStreamingMessage", "SubscribeToTask"):
                events = await begin_stream(manager, method, params)

                async def lines():
                    async for event in events:
                        yield f"data: {json.dumps(reply(result=event))}\n\n"

                headers = {"Cache-Control": "no-cache"}
                return StreamingResponse(lines(), media_type="text/event-stream", headers=headers)
            if method not in METHODS:
                raise RpcError(-32601, f"There is no method {method}.")
            return JSONResponse(reply(result=await METHODS[method](manager, params)))
        except (Conflict, ModelSetupError) as error:
            raise unsupported(str(error)) from error
    except RpcError as error:
        return JSONResponse(reply(error=error.body()))
