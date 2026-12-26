"""New versions of a run, which reuse the research it already has."""

import asyncio
import time

import pytest
from conftest import reviewed
from langgraph.store.memory import InMemoryStore
from test_api import follow, follow_until_rest
from test_graph import Session, start

from research_team.choices import LEFT_OUT
from research_team.graph import MEMORY
from research_team.runs import LIVE_ONLY

RUN = {"question": "Do heat pumps save money?", "auto_approve": True}
NEW = "What does a heat pump cost?"


@pytest.fixture
def asked(deps):
    """What the agents were asked to do: a schema's name, or a researcher's question."""
    asked, act, decide = [], deps.llm.act, deps.llm.decide

    async def spied_act(messages, tools, data):
        asked.append(data["question"])
        return await act(messages, tools, data)

    async def spied_decide(schema, *args):
        asked.append(schema.__name__)
        return await decide(schema, *args)

    deps.llm.act, deps.llm.decide = spied_act, spied_decide
    return asked


def begin(client, until="done", **extra):
    run = client.post("/api/runs", json=RUN | extra).json()
    return f"/api/runs/{run['id']}", follow(client, run["id"], until)


def branch(client, url, until="done", **body):
    answer = client.post(f"{url}/branch", json=body)
    assert answer.status_code == 201, answer.text
    run = answer.json()
    return run, follow(client, run["id"], until)


def last(events, kind):
    return next(e for e in reversed(events) if e["type"] == kind)


def questions(events):
    return [q["question"] for e in events if e["type"] == "round" for q in e["questions"]]


def test_only_new_questions_are_researched(open_client, asked):
    with open_client() as client:
        url, before = begin(client)
        first, second, _ = questions(before)
        dropped = last(before, "report")["sources"][0]["url"]
        asked.clear()
        run, events = branch(
            client, url, plan=[second, first.upper(), NEW], choices={dropped: "drop"}
        )
        assert set(asked) - {"FactCheck"} == {NEW, "Extraction", "Review", "Stances"}
        old_id = url.split("/")[-1]
        assert run["branch_of"] == old_id and run["question"] == RUN["question"]
        first_event = events[0]
        assert first_event["type"] == "branch" and first_event["branch_of"] == old_id
        assert first_event["reused"] == ["1", "2"] and first_event["added"] == ["4"]
        assert set(first_event["rejected"].values()) == {LEFT_OUT}
        assert questions(events) == [first, second, NEW]
        found = [e["id"] for e in events if e["type"] == "findings"]
        assert found == ["1", "2", "4"]
        cited = {e["id"][0] for s in last(events, "report")["sources"] for e in s["evidence"]}
        assert cited == {"2", "4"}  # question 1 was only answered by the source that was dropped

        # The old run is as it was, and the new one doesn't need it.
        assert follow(client, old_id, "done") == [e for e in before if e["type"] not in LIVE_ONLY]
        listed = client.get("/api/runs").json()
        assert [(r["id"], r["branch_of"]) for r in listed] == [(run["id"], old_id), (old_id, None)]
        assert client.delete(url).status_code == 204
    with open_client() as client:
        assert client.get("/api/runs").json()[0]["branch_of"] == old_id
        url = f"/api/runs/{run['id']}"
        answer = client.post(f"{url}/ask", json={"question": "Which bills did heat pumps cut?"})
        assert answer.status_code == 200
        assert branch(client, url)[1]  # and it can have versions of its own


def test_the_same_evidence_can_be_written_up_again(open_client, asked):
    with open_client() as client:
        url, before = begin(client)
        asked.clear()
        _, events = branch(client, url)
        assert set(asked) <= {"FactCheck"}  # no planning, research or review
        assert last(events, "review")["assessment"] == last(before, "review")["assessment"]
        assert last(events, "report")["sources"] == last(before, "report")["sources"]
        # The old assessment may be about what is now missing, so the reviewer looks again.
        _, events = branch(client, url, choices={"1-1": "drop"})
        assert last(before, "review")["assessment"] == "3 of 3 questions have evidence."
        assert last(events, "review")["assessment"] == "2 of 3 questions have evidence."
        assert sum(e["type"] == "review" for e in events) == 1  # so the old one is not shown
        _, events = branch(client, url, plan=questions(before)[:2])
        assert last(events, "review")["assessment"] == "2 of 2 questions have evidence."


def test_what_repeated_a_removed_finding_counts_again(open_client, deps, asked):
    async def fetch(url):
        return "Heat pumps cut heating bills in most cold climates, a study of 77 homes found."

    deps.fetch = fetch
    with open_client() as client:
        url, before = begin(client)
        assert set(last(before, "review")["rejected"]) == {"2-1", "3-1"}  # they repeat 1-1
        for changes in ({"plan": questions(before)[1:]}, {"choices": {"1-1": "drop"}}):
            asked.clear()
            _, events = branch(client, url, **changes)
            assert set(last(events, "review")["rejected"]) == {"3-1"}
            [source] = last(events, "report")["sources"]
            assert [e["id"] for e in source["evidence"]] == ["2-1"]
            assert set(asked) <= {"Review", "FactCheck"}
        # Unless the user left that out as well.
        _, events = branch(client, url, choices={"1-1": "drop", "2-1": "drop"})
        [source] = last(events, "report")["sources"]
        assert [e["id"] for e in source["evidence"]] == ["3-1"]


def test_weak_evidence_can_be_used_again_and_left_out(open_client, deps):
    normal, seen = deps.llm.decide, []

    async def decide(schema, system, user, data):
        if schema.__name__ != "Review":
            return await normal(schema, system, user, data)
        seen.append([f["id"] for f in data["findings"]])
        return reviewed(seen[-1], "Old", "All old.")

    deps.llm.decide = decide
    with open_client() as client:
        url, before = begin(client)
        first, *rest = [s["url"] for s in last(before, "report")["sources"]]
        assert seen == [["1-1", "2-1", "3-1"]] and len(rest) == 2
        _, same = branch(client, url)
        assert len(seen) == 1  # nothing is different for the reviewer
        _, less = branch(client, url, choices={first: "drop"})
        assert seen[1:] == [["2-1", "3-1"]]
        for events, urls in ((same, [first, *rest]), (less, rest)):
            report = last(events, "report")
            assert [s["url"] for s in report["sources"]] == urls
            assert "all the evidence weak" in report["warnings"][0]


def test_a_removed_question_is_not_an_open_one(open_client, deps):
    search = deps.search

    async def finds_no_costs(query, key):
        return [] if "cost" in query else await search(query, key)

    deps.search, deps.settings.max_rounds = finds_no_costs, 1
    with open_client() as client:
        url, before = begin(client, auto_approve=False, until="waiting")
        client.post(
            f"{url}/plan", json={"action": "approve", "questions": ["How loud are they?", NEW]}
        )
        before = follow(client, url.split("/")[-1], "done")
        assert [g["question"] for g in last(before, "review")["gaps"]] != []
        _, events = branch(client, url, plan=["How loud are they?"])
        assert last(events, "review")["gaps"] == []
        assert "Open questions" not in last(events, "report")["report"]


def test_the_reviewer_adds_no_questions_to_a_new_version(open_client, deps):
    decide, gaps = deps.llm.decide, [{"question": "What about noise?", "why": ""}]

    async def review(schema, *args):
        reply = await decide(schema, *args)
        return reply | {"gaps": gaps} if schema.__name__ == "Review" else reply

    with open_client() as client:
        url, before = begin(client)
        deps.llm.decide, deps.settings.max_rounds = review, 5
        _, events = branch(client, url, choices={"1-1": "drop"})
        assert questions(events) == questions(before)
        _, events = branch(client, url, plan=[*questions(before), NEW])
        assert questions(events) == [*questions(before), NEW]
        assert "What about noise?" in last(events, "report")["report"]  # left open


def test_a_failed_researcher_can_be_left_behind_or_repeated(open_client, deps, asked):
    normal = deps.llm.act

    async def act(messages, tools, data):
        if "limitations" in data["question"]:
            raise RuntimeError("out of credit")
        return await normal(messages, tools, data)

    deps.llm.act = act
    with open_client() as client:
        url, before = begin(client, until="failed")
        asked.clear()
        _, events = branch(client, url, plan=questions(before)[:2])
        assert "Review" in asked and "Extraction" not in asked  # nobody had reviewed it yet
        assert last(events, "report")["sources"]
        deps.llm.act = normal
        asked.clear()
        _, events = branch(client, url)
        assert events[0]["added"] == ["3"]  # the same question, so the same id
        assert {q for q in asked if "heat pumps" in q} == {questions(before)[2]}
        assert last(events, "report")["sources"]


def test_a_stopped_run_shares_what_its_finished_researchers_found(open_client, deps, asked):
    normal = deps.search

    async def search(query, key):
        if "limitations" in query:
            await asyncio.sleep(3600)
        return await normal(query, key)

    deps.search = search
    with open_client() as client:
        run = client.post("/api/runs", json=RUN).json()
        url, events = f"/api/runs/{run['id']}", client.app.state.manager.events[run["id"]]
        while sum(e["type"] == "findings" for e in events) < 2:
            time.sleep(0.02)
        busy = client.post(f"{url}/branch", json={})
        assert busy.status_code == 409 and "Stop this run" in busy.json()["detail"]
        client.post(f"{url}/stop")
        asked.clear()
        _, new = branch(client, url, plan=questions(events)[:2])
        assert "Extraction" not in asked and last(new, "report")["sources"]


def test_choices_that_leave_nothing_to_do_are_explained(open_client):
    with open_client() as client:
        url, events = begin(client)
        ids = [e["id"] for s in last(events, "report")["sources"] for e in s["evidence"]]
        for body, reason in (
            ({"plan": [NEW]}, "Start a new run"),
            ({"choices": {i: "drop" for i in ids}}, "at least one piece of evidence"),
            ({"choices": {"9-9": "drop"}}, "no such evidence: 9-9"),
            ({"plan": [*questions(events), *(f"New {n}?" for n in range(9))]}, "at most 8"),
        ):
            refused = client.post(f"{url}/branch", json=body)
            assert refused.status_code == 422 and reason in refused.json()["detail"]
        assert client.post(f"{url}/branch", json={"plan": []}).status_code == 422
        assert client.post("/api/runs/nope/branch", json={}).status_code == 404
        url, _ = begin(client, until="waiting", auto_approve=False)
        nothing = client.post(f"{url}/branch", json={})
        assert nothing.status_code == 409 and "no research" in nothing.json()["detail"]
        assert len(client.get("/api/runs").json()) == 2  # none of these left a run behind


def test_the_evidence_can_be_chosen_in_the_new_version(open_client, asked):
    with open_client() as client:
        url, _ = begin(client)
        asked.clear()
        run, events = branch(client, url, "waiting", choices={"1-1": "pin"}, choose_evidence=True)
        assert not asked and last(events, "evidence")["pinned"] == ["1-1"]
        assert last(events, "options")["choose_evidence"]
        client.post(f"/api/runs/{run['id']}/evidence", json={"choices": {"2-1": "drop"}})
        report = last(follow(client, run["id"], "done"), "report")
        assert "2-1" not in [e["id"] for s in report["sources"] for e in s["evidence"]]


def test_a_crash_right_after_branching_loses_nothing(open_client, asked, monkeypatch):
    with open_client() as client:
        url, before = begin(client)
        monkeypatch.setattr(client.app.state.manager, "_launch", lambda *_: None)
        body = {"plan": [*questions(before), NEW]}
        run = client.post(f"{url}/branch", json=body).json()
    asked.clear()
    with open_client() as client:
        assert client.get("/api/runs").json()[0]["status"] == "stopped"
        assert client.post(f"/api/runs/{run['id']}/resume").status_code == 202
        events = follow(client, run["id"], "done")
        assert {q for q in asked if "heat pump" in q} == {NEW}
        assert [e["id"] for e in events if e["type"] == "findings"] == ["1", "2", "3", "4"]


def test_a_new_version_can_be_stopped_and_continued(open_client, deps, asked):
    normal = deps.search

    async def search(query, key):
        if query == NEW:
            await asyncio.sleep(3600)
        return await normal(query, key)

    with open_client() as client:
        url, before = begin(client)
        deps.search = search
        run = client.post(f"{url}/branch", json={"plan": [*questions(before), NEW]}).json()
        child = f"/api/runs/{run['id']}"
        while client.app.state.manager.events[run["id"]][-1].get("stage") != "searching":
            time.sleep(0.02)
        assert client.post(f"{child}/stop").status_code == 202
        assert follow_until_rest(client, run["id"]) == "stopped"
        deps.search = normal
        client.post(f"{child}/resume")
        assert "report" in {e["type"] for e in follow(client, run["id"], "done")}


def test_a_source_stays_out_even_if_its_question_goes_too(open_client, deps):
    normal, read, fetch = deps.search, [], deps.fetch
    advert = "https://ads.example/pumps"

    async def search(query, key):
        found = {"url": advert, "title": "Ad", "text": "Buy heat pumps now."}
        mine = [found] if "limitations" in query or query == NEW else []
        return [*mine, *await normal(query, key)]

    async def spied_fetch(url):
        read.append(url)
        return await fetch(url)

    deps.search, deps.fetch = search, spied_fetch
    with open_client() as client:
        url, before = begin(client)
        assert advert in read
        read.clear()
        run, _ = branch(client, url, plan=questions(before)[:2], choices={advert: "drop"})
        _, events = branch(client, f"/api/runs/{run['id']}", plan=[questions(before)[0], NEW])
        assert read and advert not in read
        assert advert not in [s["url"] for s in last(events, "report")["sources"]]


async def test_only_the_newest_version_is_remembered(deps):
    store = InMemoryStore()
    for n in (1, 2):
        memory = {"question": RUN["question"], "summary": f"Version {n}", "date": "2026-01-01"}
        await store.aput(MEMORY, f"run{n}", memory)
    s = Session(deps, store)
    await s.run(start(question="Do heat pumps save money in Norway?"))
    assert [m["summary"] for m in s.seen("memories")[0]["items"]] == ["Version 2"]
    s = Session(deps, store)
    await s.run(start(question="Do heat pumps save money in flats?", follows="run1"))
    shown = [m["summary"] for m in s.seen("memories")[0]["items"]]
    assert shown[0] == "Version 1" and "Version 2" not in shown  # the one that is followed up on
