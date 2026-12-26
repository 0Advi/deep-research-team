"""Agents of other makers: the card, the calls of the protocol, and the keys that open them."""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from test_api import until

from research_team.auth import Auth
from research_team.errors import ModelRefusedError
from research_team.server import create_app

QUESTION = "Do heat pumps save money?"


@pytest.fixture
def agent(deps):
    """Another agent, with a key. It calls a method and gets its result, or the error."""
    auth = Auth(deps.settings.data_dir)
    auth.set_password("a password for tests")
    headers = {"Authorization": f"Bearer {auth.add_key('Planner')}", "A2A-Version": "1.0"}
    app = create_app(deps.settings, deps)
    with TestClient(app, base_url="http://localhost", headers=headers) as client:

        def call(method, params=None, **more):
            body = {"jsonrpc": "2.0", "id": 7, "method": method, "params": params or {}}
            reply = client.post("/a2a", json=body, **more)
            assert reply.status_code == 200, reply.text
            if reply.headers["content-type"].startswith("text/event-stream"):
                lines = [line for line in reply.text.split("\n\n") if line]
                found = [json.loads(line.removeprefix("data: ")) for line in lines]
                assert all(f["jsonrpc"] == "2.0" and f["id"] == 7 for f in found)
                return [f["result"] for f in found]
            answer = reply.json()
            assert answer["jsonrpc"] == "2.0"
            return answer.get("result") or answer["error"]

        call.client = client
        yield call


def rests(client, run, status):
    """Wait until a run is like this."""
    runs = lambda: {r["id"]: r["status"] for r in client.get("/api/runs").json()}  # noqa: E731
    until(lambda: runs()[run] == status)


def message(text, **more):
    return {"message": {"messageId": "m1", "role": "ROLE_USER", "parts": [{"text": text}], **more}}


def test_the_card_tells_everybody_what_this_agent_can_do(deps):
    with TestClient(create_app(deps.settings, deps), base_url="http://localhost") as stranger:
        card = stranger.get("/.well-known/agent-card.json").json()
        needed = "name description supportedInterfaces version capabilities defaultInputModes"
        assert {*needed.split(), "defaultOutputModes", "skills"} <= card.keys()
        [door] = card["supportedInterfaces"]
        assert door == {
            "url": "http://localhost/a2a",
            "protocolBinding": "JSONRPC",
            "protocolVersion": "1.0",
        }
        assert {"id", "name", "description", "tags"} <= card["skills"][0].keys()
        [scheme] = card["securityRequirements"][0]["schemes"]
        assert card["securitySchemes"][scheme]["httpAuthSecurityScheme"]["scheme"] == "Bearer"
        assert stranger.post("/a2a", json={}).status_code == 401  # but nothing more without a key


def test_a_task_brings_back_a_report_with_its_proof(agent):
    task = agent("SendMessage", message(QUESTION, metadata={"depth": "quick"}))["task"]
    assert task["status"]["state"] == "TASK_STATE_COMPLETED" and task["contextId"] == task["id"]
    assert task["status"]["timestamp"].endswith("Z")
    [report] = task["artifacts"]
    text, data = report["parts"]
    assert text["mediaType"] == "text/markdown" and text["text"].startswith(f"# {QUESTION}")
    source = data["data"]["sources"][0]
    assert source["quotes"] and source["url"].startswith("https://")
    assert agent("GetTask", {"id": task["id"]}) == task
    # In the same context, a question is a follow-up.
    more = message("What about Norway?", contextId=task["contextId"])
    more |= {"configuration": {"returnImmediately": True}}
    second = agent("SendMessage", more)["task"]
    assert second["contextId"] == task["id"] != second["id"]
    assert second["status"]["state"] in ("TASK_STATE_WORKING", "TASK_STATE_SUBMITTED")
    rests(agent.client, second["id"], "done")
    listed = agent("ListTasks", {"pageSize": 1})
    assert [t["id"] for t in listed["tasks"]] == [second["id"]] and listed["totalSize"] == 2
    assert "artifacts" not in listed["tasks"][0]
    rest = agent("ListTasks", {"pageToken": listed["nextPageToken"], "includeArtifacts": True})
    assert rest["tasks"] == [task] and rest["nextPageToken"] == ""
    assert agent("ListTasks", {"contextId": "other"})["tasks"] == []


def test_a_stream_tells_each_step_and_ends_with_the_report(agent):
    events = agent("SendStreamingMessage", message(QUESTION))
    assert [next(iter(e)) for e in events[:2]] == ["task", "statusUpdate"]
    told = [e["statusUpdate"]["status"] for e in events if "statusUpdate" in e]
    said = [s["message"]["parts"][0]["text"] for s in told if "message" in s]
    assert "Researching 3 questions" in said and "Writing the report" in said
    assert "artifactUpdate" in events[-2]
    assert told[-1]["state"] == "TASK_STATE_COMPLETED"
    over = agent("SubscribeToTask", {"id": events[0]["task"]["id"]})
    assert over["code"] == -32004


def test_a_plan_that_waits_can_be_changed_and_approved(agent):
    run = agent.client.post("/api/runs", json={"question": QUESTION}).json()["id"]  # as in the app
    rests(agent.client, run, "waiting")
    status = agent("GetTask", {"id": run})["status"]
    assert status["state"] == "TASK_STATE_INPUT_REQUIRED"
    assert "limitations" in status["message"]["parts"][0]["text"]
    assert agent("SendMessage", message("What about Norway?", contextId=run))["code"] == -32004
    assert agent("SendMessage", message(" ", taskId=run))["code"] == -32602
    changed = agent("SendMessage", message("Look at Norway", taskId=run))["task"]
    assert "Look at Norway" in changed["status"]["message"]["parts"][0]["text"]
    done = agent("SendMessage", message("Yes!", taskId=run))["task"]
    assert done["status"]["state"] == "TASK_STATE_COMPLETED"
    assert agent("SendMessage", message("And now?", taskId=run))["code"] == -32004


def test_a_task_can_be_canceled_and_can_fail(agent, deps, monkeypatch):
    async def refuse(*_):
        raise ModelRefusedError("The model declined this request.")

    monkeypatch.setattr(deps.llm, "decide", refuse)
    failed = agent("SendMessage", message(QUESTION))["task"]["status"]
    assert failed["state"] == "TASK_STATE_FAILED"
    assert "declined" in failed["message"]["parts"][0]["text"]
    monkeypatch.undo()
    deps.fetch = deps.search = sleeping
    begin = message(QUESTION) | {"configuration": {"returnImmediately": True}}
    run = agent("SendMessage", begin)["task"]["id"]
    assert agent("CancelTask", {"id": run})["status"]["state"] == "TASK_STATE_CANCELED"
    assert agent("CancelTask", {"id": run})["code"] == -32002


async def sleeping(*_):
    await asyncio.sleep(30)


@pytest.mark.parametrize(
    "method, params, code",
    [
        ("GetTask", {"id": "nothing"}, -32001),
        ("GetTask", {}, -32001),
        ("message/send", {}, -32601),
        ("SendMessage", {}, -32602),
        ("SendMessage", message("x"), -32602),
        ("SendMessage", message(QUESTION, contextId="nowhere"), -32602),
        ("SendMessage", message(QUESTION, metadata={"depth": "endless"}), -32602),
        ("SendStreamingMessage", message(""), -32602),
        ("ListTasks", {"pageSize": 1000}, -32602),
        ("ListTasks", {"pageToken": "-1"}, -32602),
    ],
)
def test_what_is_wrong_with_a_call_is_said_with_the_right_code(agent, method, params, code):
    assert agent(method, params)["code"] == code


def test_other_versions_and_broken_calls_are_refused(agent):
    old = agent("GetTask", {"id": "x"}, headers={"A2A-Version": "0.3"})
    assert old["code"] == -32009 and old["data"][0]["reason"] == "VERSION_NOT_SUPPORTED"
    client = agent.client
    assert client.post("/a2a", content=b"{").json()["error"]["code"] == -32700
    assert client.post("/a2a", json=[1]).json()["error"]["code"] == -32600


# ---------- Keys ----------


def test_a_key_opens_research_and_nothing_else(deps, open_client):
    with open_client() as owner:
        key = owner.post("/api/keys", json={"name": " My script "}).json()["key"]
        [listed] = owner.get("/api/keys").json()
        assert listed["name"] == "My script" and listed["used"] == "" and key not in str(listed)
        assert key.encode() not in (deps.settings.data_dir / "auth.db").read_bytes()
        script = TestClient(owner.app, base_url="http://localhost")
        script.headers["Authorization"] = f"Bearer {key}"
        assert script.get("/api/runs").status_code == 200
        assert owner.get("/api/keys").json()[0]["used"]
        # Not the owner's keys, models, documents and settings, no way to more keys, no deleting
        for path in ("keys", "models", "settings", "documents", "runsx"):
            assert script.get(f"/api/{path}").status_code == 403, path
        assert script.get("/docs").status_code == 403
        assert script.delete("/api/runs/x").status_code == 403
        assert script.post("/api/keys", json={"name": "More"}).status_code == 403
        assert script.delete("/api/session").status_code == 403
        for wrong in ("Bearer rt_wrong", f"Basic {key}", key, "Bearer "):
            assert script.get("/api/runs", headers={"Authorization": wrong}).status_code == 401
        owner.delete(f"/api/keys/{listed['id']}")
        assert script.get("/api/runs").status_code == 401
        assert owner.post("/api/keys", json={"name": "  "}).status_code == 422


def test_there_is_an_end_to_the_number_of_keys(tmp_path, monkeypatch):
    monkeypatch.setattr("research_team.auth.MOST_KEYS", 2)
    auth = Auth(tmp_path)
    assert auth.add_key("a") != auth.add_key("b")
    with pytest.raises(ValueError, match="many keys"):
        auth.add_key("c")
