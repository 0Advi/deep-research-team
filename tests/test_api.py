import asyncio
import json
import re
import time

from research_team.errors import ModelRefusedError
from research_team.runs import LIVE_ONLY


def follow(client, run_id, until):
    """Read the live event stream until a status arrives."""
    events = []
    with client.stream("GET", f"/api/runs/{run_id}/events") as response:
        for line in response.iter_lines():
            if line.startswith("data: ") and line != "data: {}":
                events.append(json.loads(line[6:]))
                if events[-1].get("status") == until:
                    return events
    raise AssertionError(f"never reached {until}: {events[-1]}")


def test_auto_run_streams_and_survives_restart(open_client):
    with open_client() as client:
        run = client.post(
            "/api/runs", json={"question": "Do heat pumps save money?", "auto_approve": True}
        ).json()
        events = follow(client, run["id"], "done")
        assert "report" in {e["type"] for e in events}
        times = [e["at"] for e in events if e["type"] not in LIVE_ONLY]
        assert times == sorted(times) and abs(times[-1] - time.time()) < 60
        assert client.post(f"/api/runs/{run['id']}/resume").status_code == 409
    with open_client() as client:  # a new server process on the same files
        assert client.get("/api/runs").json()[0]["status"] == "done"
        replay = follow(client, run["id"], "done")
        assert replay == [e for e in events if e["type"] not in LIVE_ONLY]
        text = client.get(f"/api/runs/{run['id']}/report.md").text
        assert text.startswith("# Do heat pumps") and "## Sources" in text
        assert client.delete(f"/api/runs/{run['id']}").status_code == 204
        assert client.get(f"/api/runs/{run['id']}/events").status_code == 404


def test_finished_run_is_saved_even_if_the_server_stops_at_once(open_client):
    with open_client() as client:
        db = client.app.state.manager.db
        execute = db.execute

        async def slow(sql, *args):
            if sql.startswith("update runs set status = ?"):
                await asyncio.sleep(0.3)
            return await execute(sql, *args)

        db.execute = slow
        run = client.post(
            "/api/runs", json={"question": "Do heat pumps save money?", "auto_approve": True}
        ).json()
        follow(client, run["id"], "done")
        assert client.post(f"/api/runs/{run['id']}/stop").status_code == 409
    with open_client() as client:
        assert client.get("/api/runs").json()[0]["status"] == "done"


def test_a_run_cut_off_before_its_first_event_can_be_continued(open_client, monkeypatch):
    with open_client() as client:
        monkeypatch.setattr(client.app.state.manager, "_launch", lambda *_: None)
        run = client.post("/api/runs", json={"question": "Do heat pumps save money?"}).json()
    with open_client() as client:
        assert client.get("/api/runs").json()[0]["status"] == "stopped"
        assert client.post(f"/api/runs/{run['id']}/resume").status_code == 202
        follow(client, run["id"], "waiting")


def test_a_follow_up_cut_off_before_its_first_step_keeps_its_context(open_client, monkeypatch):
    with open_client() as client:
        first = client.post("/api/runs", json={"question": "Do heat pumps save money?"}).json()
        monkeypatch.setattr(client.app.state.manager, "_launch", lambda *_: None)
        body = {"question": "What about Norway?", "follows": first["id"]}
        run = client.post("/api/runs", json=body).json()
    with open_client() as client:
        assert client.post(f"/api/runs/{run['id']}/resume").status_code == 202
        events = follow(client, run["id"], "waiting")
        plan = next(e for e in events if e["type"] == "approval")["questions"]
        assert "Do heat pumps save money?" in plan[0]["question"]


def test_failure_is_explained_and_can_be_continued(open_client, deps):
    normal = deps.llm.decide

    async def fail(*_):
        raise ModelRefusedError("The model declined this request.")

    deps.llm.decide = fail
    with open_client() as client:
        run = client.post(
            "/api/runs", json={"question": "Do heat pumps save money?", "auto_approve": True}
        ).json()
        assert "declined" in follow(client, run["id"], "failed")[-1]["error"]
        deps.llm.decide = normal
        assert client.post(f"/api/runs/{run['id']}/resume").status_code == 202
        follow(client, run["id"], "done")


def test_failed_researcher_can_be_continued(open_client, deps):
    normal = deps.llm.act

    async def fail(messages, tools, data):
        if "limitations" in data["question"]:
            raise RuntimeError("boom")
        return await normal(messages, tools, data)

    deps.llm.act = fail
    with open_client() as client:
        run = client.post(
            "/api/runs", json={"question": "Do heat pumps save money?", "auto_approve": True}
        ).json()
        assert "boom" in follow(client, run["id"], "failed")[-1]["error"]
        deps.llm.act = normal
        client.post(f"/api/runs/{run['id']}/resume")
        events = follow(client, run["id"], "done")
        assert sum(e["type"] == "findings" for e in events) == 3


def test_plan_approval_and_stop(open_client, deps):
    with open_client() as client:
        run = client.post("/api/runs", json={"question": "Do heat pumps save money?"}).json()
        url = f"/api/runs/{run['id']}"
        follow(client, run["id"], "waiting")
        assert client.get("/api/runs").json()[0]["waits_for"] == "plan"
        empty = {"action": "revise", "feedback": " "}
        assert client.post(f"{url}/plan", json=empty).status_code == 422
        assert client.post(f"{url}/plan", json={"action": "approve"}).status_code == 202
        assert client.post(f"{url}/plan", json={"action": "approve"}).status_code == 409
        assert client.post(f"{url}/stop").status_code == 202
        follow(client, run["id"], "stopped")
        assert client.post(f"{url}/resume").status_code == 202
        follow_until_rest(client, run["id"])
        if client.get("/api/runs").json()[0]["status"] == "waiting":  # stopped before it was saved
            client.post(f"{url}/plan", json={"action": "approve"})
        follow(client, run["id"], "done")


def until(test, seconds=10):
    end = time.monotonic() + seconds
    while not test():
        assert time.monotonic() < end, "it took too long"
        time.sleep(0.02)


def follow_until_rest(client, run_id):
    for _ in range(100):
        status = client.get("/api/runs").json()[0]["status"]
        if status != "running":
            return status
        time.sleep(0.05)
    raise AssertionError("still running")


def test_bad_requests(open_client):
    with open_client() as client:
        assert client.post("/api/runs", json={"question": " "}).status_code == 422
        assert client.get("/api/runs", headers={"host": "evil.example"}).status_code == 400
        bad = client.post("/api/documents", files={"file": ("x.pdf", b"nope")})
        assert bad.status_code == 422 and "could not be read" in bad.json()["detail"]
        good = client.post("/api/documents", files={"file": ("a.txt", b"Some useful words here")})
        assert good.status_code == 201
        assert [d["name"] for d in client.get("/api/documents").json()] == ["a.txt"]


def test_follow_up_answers_and_follow_up_research(open_client, deps):
    with open_client() as client:
        question = {"question": "Do heat pumps save money?", "auto_approve": True}
        run = client.post("/api/runs", json=question).json()
        url = f"/api/runs/{run['id']}"
        follow(client, run["id"], "done")
        answer = client.post(f"{url}/ask", json={"question": "Which bills did heat pumps cut?"})
        assert answer.status_code == 200 and "[1]" in answer.json()["text"]

        events = client.get(f"{url}/events").text
        assert '"type": "answer"' in events  # kept, so it is there after a reload
        file = client.get(f"{url}/report.md")
        assert "### Which bills" in file.text
        name = file.headers["content-disposition"].split("UTF-8''")[1]
        assert name == "Do%20heat%20pumps%20save%20money.md"

        async def write(*_):
            for part in ("Bills ro", None, "Bills fell [1]."):  # None: the text starts over
                yield part

        deps.llm.write = write
        answer = client.post(f"{url}/ask", json={"question": "What happened to bills?"})
        assert answer.json()["text"] == "Bills fell [1]."

        missing = {"question": "What about Norway?", "follows": "nope"}
        assert client.post("/api/runs", json=missing).status_code == 404
        child = client.post(
            "/api/runs", json={"question": "What about Norway?", "follows": run["id"]}
        ).json()
        events = follow(client, child["id"], "waiting")
        plan = next(e for e in events if e["type"] == "approval")["questions"]
        assert "Do heat pumps save money?" in plan[0]["question"]
        assert any(e["type"] == "memories" for e in events)
        assert client.post(f"/api/runs/{child['id']}/ask", json=question).status_code == 409


def test_token_limit_pauses_the_run_and_can_be_continued(open_client, deps, monkeypatch):
    from research_team import runs

    spent = iter([0, 0, 0, 0, 0, 0, 5000, 5000])
    monkeypatch.setattr(runs, "total_tokens", lambda _: next(spent, 0))
    deps.settings.max_tokens = 1000
    with open_client() as client:
        question = {"question": "Do heat pumps save money?", "auto_approve": True}
        run = client.post("/api/runs", json=question).json()
        assert "5,000 tokens" in follow(client, run["id"], "failed")[-1]["error"]
        assert client.post(f"/api/runs/{run['id']}/resume").status_code == 202
        events = follow(client, run["id"], "done")
        assert sum(e["type"] == "report" for e in events) == 1


def test_page_runs_only_its_own_files_and_is_never_out_of_date(open_client):
    with open_client() as client:
        page, script = client.get("/"), client.get("/static/app.js")
        assert "default-src 'self'" in page.headers["content-security-policy"]
        # The policy would block all of these, so the page must not rely on them.
        assert not re.search(r"<style|\sstyle=|\son\w+=|<script(?![^>]*\ssrc=)", page.text)
        assert page.headers["cache-control"] == script.headers["cache-control"] == "no-cache"
        same = client.get("/static/app.js", headers={"If-None-Match": script.headers["etag"]})
        assert same.status_code == 304
