"""What an older version of the app saved must still open, continue and answer questions.

saved_runs.zip was written by the code of commit 231d44f; see make_saved_runs.py.
"""

from pathlib import Path
from zipfile import ZipFile

import pytest
from test_api import follow


@pytest.fixture
def saved(deps, open_client):
    """A server started on the old files, with its runs by the point each one got to."""
    with ZipFile(Path(__file__).parent / "saved_runs.zip") as archive:
        archive.extractall(deps.settings.data_dir)
    with open_client() as client:
        client.runs = {r["question"].split()[-1]: r for r in client.get("/api/runs").json()}
        yield client


def test_a_finished_run_opens_and_answers(saved):
    run = saved.runs["finished"]
    assert run["status"] == "done"
    events = follow(saved, run["id"], "done")
    assert {"round", "findings", "review", "report"} <= {e["type"] for e in events}
    url = f"/api/runs/{run['id']}"
    assert "### Which bills" in saved.get(f"{url}/report.md").text
    answer = saved.post(f"{url}/ask", json={"question": "Which bills did heat pumps cut?"})
    assert "[1]" in answer.json()["text"]
    assert [d["name"] for d in saved.get("/api/documents").json()] == ["lease.txt"]


@pytest.mark.parametrize("stage", ["failed", "unwritten", "stopped", "crashed"])
def test_an_unfinished_run_continues(saved, stage):
    run = saved.runs[stage]
    assert run["status"] == ("failed" if stage in ("failed", "unwritten") else "stopped")
    assert saved.post(f"/api/runs/{run['id']}/resume").status_code == 202
    events = follow(saved, run["id"], "done")
    # Three researchers in all: the ones that had finished did not work again.
    assert [e["type"] for e in events].count("findings") == 3
    assert "[1]" in events[-3]["report"]


def test_a_plan_can_still_be_approved(saved):
    run = saved.runs["waiting"]
    assert run["status"] == "waiting"
    assert saved.post(f"/api/runs/{run['id']}/plan", json={"action": "approve"}).status_code == 202
    assert "report" in {e["type"] for e in follow(saved, run["id"], "done")}


@pytest.mark.parametrize("stage", ["finished", "failed", "unwritten", "stopped", "crashed"])
def test_a_new_version_reuses_the_old_research(saved, stage):
    run = saved.runs[stage]
    old = [e for e in follow_all(saved, run["id"]) if e["type"] in ("round", "findings")]
    kept = {e["id"] for e in old if e["type"] == "findings"}
    plan = [q["question"] for q in old[0]["questions"] if q["id"] in kept]
    assert len(plan) == (3 if stage in ("finished", "unwritten") else 2)
    body = {"plan": [*plan, "What does a heat pump cost?"], "choices": {"1-1": "drop"}}
    new = saved.post(f"/api/runs/{run['id']}/branch", json=body).json()
    events = follow(saved, new["id"], "done")
    assert new["branch_of"] == run["id"] and events[0]["added"] == ["4"]
    cited = {e["id"][0] for s in events[-3]["sources"] for e in s["evidence"]}
    assert cited == {"2", "3", "4"} & {*kept, "4"}


def follow_all(client, run_id):
    return client.app.state.manager.events[run_id]
