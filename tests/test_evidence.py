"""The pause before writing, in which the user chooses the evidence."""

import asyncio
import time

import pytest
from conftest import reviewed
from langgraph.types import Command
from test_api import follow
from test_graph import QUESTION, Session, start

from research_team.choices import (
    LEFT_OUT,
    apply_choices,
    leaves_out,
    sources_to_avoid,
    usable,
)
from research_team.report import report_markdown

RUN = {"question": QUESTION, "auto_approve": True, "choose_evidence": True}


def finding(id_, url="https://a.example", verified=True):
    return {"id": id_, "url": url, "verified": verified}


def test_choices_outrank_the_reviewer_but_not_the_quote_check():
    findings = [finding("1-1"), finding("1-2"), finding("2-1", "https://b.example")]
    findings.append(finding("2-2", "https://b.example", verified=False))
    rejected = {"1-2": "Promotional"}
    choices = {"https://a.example": "drop", "1-1": "pin", "2-1": "drop"}
    assert apply_choices(findings, rejected, [], choices) == {
        "rejected": {"1-2": LEFT_OUT, "2-1": LEFT_OUT},
        "pinned": ["1-1"],  # a choice for a finding outranks the one for its source
    }
    taken_back = apply_choices(findings, rejected, ["1-1"], {"1-2": "use", "1-1": "use"})
    assert taken_back == {"rejected": {"1-2": None}, "pinned": []}
    for unusable in ("2-2", "9-9", "https://c.example"):
        with pytest.raises(ValueError, match="no such evidence"):
            apply_choices(findings, rejected, [], {unusable: "pin"})


def test_only_sources_that_were_left_out_completely_are_avoided():
    findings = [finding("1-1"), finding("1-2"), finding("2-1", "https://b.example")]
    half = {"1-1": LEFT_OUT}
    assert sources_to_avoid(findings, half, []) == []
    rest = half | {"1-2": "Promotional"}  # the reviewer had set the other half aside
    gone = "https://gone.example"  # from a question that is no longer there
    assert sources_to_avoid(findings, rest, [gone]) == ["https://a.example", gone]
    assert sources_to_avoid(findings, {"1-1": None}, ["https://a.example"]) == []
    # Dropping what the reviewer had set aside makes it the user's own decision.
    dropped = apply_choices(findings, {"2-1": "Promotional"}, [], {"https://b.example": "drop"})
    assert sources_to_avoid(findings, dropped["rejected"], []) == ["https://b.example"]


def test_if_nothing_passes_the_reviewer_everything_counts_again():
    findings = [finding("1-1"), finding("1-2"), finding("2-1"), finding("2-2", verified=False)]
    first, second, third = findings[:3]
    weak = {"1-1": "Old", "1-2": "Off topic"}
    assert usable(findings, weak) == [third]
    assert not leaves_out(findings, weak, weak | {"1-1": LEFT_OUT})
    weak["2-1"] = "Promotional"
    assert usable(findings, weak) == [first, second, third]
    less = weak | {"1-1": LEFT_OUT}
    assert usable(findings, less) == [second, third] and leaves_out(findings, weak, less)
    assert usable(findings, weak | {"1-1": None}) == [first]  # the user took back only this one
    assert usable(findings, dict.fromkeys(weak, LEFT_OUT)) == []


def spy(deps, weak=(), gaps=()):
    """Record what the writer is told. The reviewer always objects to the `weak` findings, and
    always asks for the `gaps`."""
    told, write, decide = [], deps.llm.write, deps.llm.decide

    async def spied_write(system, user, data):
        told.append(user)
        async for text in write(system, user, data):
            yield text

    async def spied_decide(schema, system, user, data):
        if schema.__name__ != "Review":
            return await decide(schema, system, user, data)
        return reviewed(weak, assessment="Acme is right.", gaps=gaps)

    deps.llm.write, deps.llm.decide = spied_write, spied_decide
    return told


def used(sources):
    return [e["id"] for source in sources for e in source["evidence"]]


async def test_a_report_from_weak_evidence_says_so(deps):
    told, s = spy(deps, weak=["1-1", "2-1", "3-1"]), Session(deps)
    state = (await s.run(start())).values
    assert used(state["sources"]) == ["1-1", "2-1", "3-1"] and "[1]" in state["report"]
    assert "Say in the short answer how weak the evidence is" in told[0]
    assert told[0].count("Reviewer's doubt: The reviewer set this aside") == 3
    [warning] = s.seen("report")[0]["warnings"]
    assert warning == "The reviewer found all the evidence weak, but there was nothing better"


async def test_better_evidence_replaces_the_weak(deps):
    told, s = spy(deps, weak=["1-1", "2-1", "3-1"], gaps=["What does a pump cost?"]), Session(deps)
    state = (await s.run(start())).values
    assert used(state["sources"]) == ["4-1"] and state["warnings"] == []
    assert "weak" not in told[0] and "doubt" not in told[0]


async def test_the_report_uses_what_the_user_chose(deps):
    told, s = spy(deps, weak=["1-1", "2-1"]), Session(deps)
    state = await s.run(start(choose_evidence=True))
    assert state.next == ("choose",) and not told  # nothing is written yet
    pause = state.interrupts[0].value
    ids = [e["id"] for source in pause["sources"] for e in source["evidence"]]
    assert ids == ["1-1", "2-1", "3-1"]  # what the reviewer set aside is offered too
    assert set(pause["rejected"]) == {"1-1", "2-1"} and all(pause["rejected"].values())

    choices = {"1-1": "pin", "3-1": "drop"}
    state = (await s.run(Command(resume={"choices": choices, "questions": []}))).values
    [source] = state["sources"]
    assert [e["id"] for e in source["evidence"]] == ["1-1"]
    assert "cite each one: [1]" in told[0]
    assert "assessment: None" in told[0]  # it may have been about what the user left out
    [chosen] = s.seen("evidence_chosen")
    assert chosen["rejected"] == {"1-1": None, "2-1": pause["rejected"]["2-1"], "3-1": LEFT_OUT}
    assert chosen["pinned"] == ["1-1"] and "[1]" in state["report"]


async def test_the_user_can_ask_for_more_research_first(deps):
    told, s = spy(deps, weak=["1-1", "2-1", "4-1"]), Session(deps)
    await s.run(start(choose_evidence=True))
    more = {"choices": {"1-1": "use", "2-1": "pin"}, "questions": ["What does a pump cost?"]}
    state = await s.run(Command(resume=more))
    assert state.next == ("choose",)
    assert s.seen("round")[-1]["questions"][0]["id"] == "4" and state.values["round"] == 2
    pause = state.interrupts[0].value
    # The reviewer objected to these again, and to the new one. The user's word stands.
    assert pause["pinned"] == ["2-1"] and pause["rejected"]["1-1"] is None
    assert pause["rejected"].get("2-1") is None and pause["rejected"]["4-1"]
    state = (await s.run(Command(resume={"choices": {}, "questions": []}))).values
    assert "assessment: Acme is right." in told[0]
    assert {f["question_id"] for f in state["findings"]} == {"1", "2", "3", "4"}
    cited = {e["id"] for source in state["sources"] for e in source["evidence"]}
    assert cited == {"1-1", "2-1", "3-1"}


async def test_a_source_that_was_left_out_is_not_brought_back(deps):
    normal, read, fetch = deps.search, [], deps.fetch
    shared = {"url": "https://ads.example/pumps", "title": "Ad", "text": "Buy heat pumps now."}

    async def search(query, key):
        return [shared, *await normal(query, key)]

    async def spied_fetch(url):
        read.append(url)
        return await fetch(url)

    deps.search, deps.fetch = search, spied_fetch
    s = Session(deps)
    pause = (await s.run(start(choose_evidence=True))).interrupts[0].value
    assert shared["url"] in [source["url"] for source in pause["sources"]]
    read.clear()
    more = {"choices": {shared["url"]: "drop"}, "questions": ["What does a pump cost?"]}
    state = await s.run(Command(resume=more))
    assert read and shared["url"] not in read
    state = (await s.run(Command(resume={"choices": {}, "questions": []}))).values
    assert shared["url"] not in [source["url"] for source in state["sources"]]


async def test_a_researcher_that_fails_here_can_be_repeated_without_choosing_again(deps):
    normal = deps.llm.act

    async def act(messages, tools, data):
        if "cost" in data["question"]:
            raise RuntimeError("out of credit")
        return await normal(messages, tools, data)

    deps.llm.act = act
    s = Session(deps)
    await s.run(start(choose_evidence=True))
    more = {"choices": {"3-1": "drop"}, "questions": ["What does a pump cost?"]}
    state = await s.run(Command(resume=more))
    assert state.next == ("collect",) and "out of credit" in state.interrupts[0].value["failed"]
    deps.llm.act = normal
    state = await s.run(Command(resume=True))
    assert state.next == ("choose",) and state.interrupts[0].value["rejected"]["3-1"] == LEFT_OUT
    assert len(s.seen("findings")) == 4  # the first three were not repeated


async def test_a_pinned_source_that_is_ignored_is_asked_for_once_then_reported(deps):
    drafts = []

    async def write(system, user, data):
        drafts.append(user)
        yield "Bills fell in most cold climates [2]."

    deps.llm.write = write
    s = Session(deps)
    await s.run(start(choose_evidence=True))
    await s.run(Command(resume={"choices": {"1-1": "pin"}, "questions": []}))
    assert len(drafts) == 2 and "Source 1 was pinned but is not cited" in drafts[1]
    assert s.seen("report")[0]["warnings"] == ["Source 1 was pinned but is not cited"]


def paused(client, url, pauses=1):
    """Wait until the run has asked about its evidence this many times, and return its events."""
    run_id = url.split("/")[-1]
    for _ in range(200):
        events = client.app.state.manager.events[run_id]
        asked = sum(e["type"] == "evidence" for e in events)
        if asked == pauses and events[-1].get("status") == "waiting":
            return events
        time.sleep(0.02)
    raise AssertionError(f"never asked: {events[-1]}")


def begin(client, **extra):
    return f"/api/runs/{client.post('/api/runs', json=RUN | extra).json()['id']}"


def test_choosing_evidence_through_the_api(open_client):
    with open_client() as client:
        url = begin(client)
        events = paused(client, url)
        assert events[0]["type"] == "options" and events[0]["choose_evidence"]
        assert [e["type"] for e in events[-3:]] == ["evidence", "usage", "status"]
        assert client.post(f"{url}/plan", json={"action": "approve"}).status_code == 409
        for bad in ({"9-9": "drop"}, {"1-1": "burn"}, {e: "drop" for e in ("1-1", "2-1", "3-1")}):
            assert client.post(f"{url}/evidence", json={"choices": bad}).status_code == 422
    with open_client() as client:  # the server was restarted while the run waited
        assert client.get("/api/runs").json()[0]["waits_for"] == "evidence"
        dropped = next(e for e in events if e["type"] == "evidence")["sources"][0]
        answer = {"choices": {dropped["url"]: "drop"}}
        codes = [client.post(f"{url}/evidence", json=answer).status_code for _ in range(2)]
        assert codes == [202, 409]
        events = follow(client, url.split("/")[-1], "done")
        report = next(e for e in events if e["type"] == "report")
        used = [s["url"] for s in report["sources"]]
        assert dropped["url"] not in used and len(used) == 2
        assert client.get("/api/runs").json()[0]["waits_for"] is None
        listed = client.get(f"{url}/report.md").text.split("## Evidence left out by hand\n")[1]
        assert listed == f"- {dropped['evidence'][0]['claim']} ({dropped['title']})\n"


def test_only_what_the_user_takes_back_counts(open_client, deps):
    spy(deps, weak=["1-1", "2-1", "3-1"])
    with open_client() as client:
        url = begin(client)
        paused(client, url)
        nothing = client.post(f"{url}/evidence", json={"choices": {"1-1": "drop"}})
        assert nothing.status_code == 422 and "Keep at least one" in nothing.json()["detail"]
        assert client.post(f"{url}/evidence", json={"choices": {"2-1": "use"}}).status_code == 202
        events = follow(client, url.split("/")[-1], "done")
        report = next(e for e in events if e["type"] == "report")
        assert used(report["sources"]) == ["2-1"] and report["warnings"] == []


def test_what_was_left_out_is_listed_once():
    found, left_out = {"claim": "Pumps are loud.", "title": "A"}, {"1-1": LEFT_OUT, "2-1": LEFT_OUT}
    events = [
        {"type": "findings", "findings": [found | {"id": "1-1"}, found | {"id": "2-1"}]},
        {"type": "evidence_chosen", "rejected": left_out},
        {"type": "report", "report": "Text", "sources": []},
    ]
    assert report_markdown("Loud?", events).count("Pumps are loud.") == 1


def test_the_evidence_can_not_be_chosen_while_the_plan_waits(open_client):
    with open_client() as client:
        url = begin(client, auto_approve=False)
        follow(client, url.split("/")[-1], "waiting")
        refused = client.post(f"{url}/evidence", json={})
        assert refused.status_code == 409 and "on the plan" in refused.json()["detail"]
        client.post(f"{url}/plan", json={"action": "approve"})
        paused(client, url)
        assert client.delete(url).status_code == 204  # a waiting run can be deleted
        assert client.post(f"{url}/evidence", json={}).status_code == 404


def test_a_run_cut_off_before_its_first_step_still_asks(open_client, monkeypatch):
    with open_client() as client:
        monkeypatch.setattr(client.app.state.manager, "_launch", lambda *_: None)
        url = begin(client)
    with open_client() as client:
        assert client.post(f"{url}/resume").status_code == 202
        follow(client, url.split("/")[-1], "waiting")
        client.post(f"{url}/plan", json={"action": "approve"})
        paused(client, url)


def test_a_stop_during_the_extra_research_loses_nothing(open_client, deps):
    normal = deps.search

    async def slow(query, key):
        if "cost" in query:
            await asyncio.sleep(3600)
        return await normal(query, key)

    deps.search = slow
    with open_client() as client:
        url = begin(client)
        events = paused(client, url)
        body = {"choices": {"3-1": "drop"}, "questions": ["What does a pump cost?"]}
        assert client.post(f"{url}/evidence", json=body).status_code == 202
        while events[-1].get("stage") != "searching":
            time.sleep(0.02)
        assert client.post(f"{url}/stop").status_code == 202
        deps.search = normal
        assert client.post(f"{url}/resume").status_code == 202
        pause = [e for e in paused(client, url, pauses=2) if e["type"] == "evidence"][-1]
        assert pause["rejected"]["3-1"] == LEFT_OUT
        assert "4-1" in [e["id"] for s in pause["sources"] for e in s["evidence"]]
        client.post(f"{url}/evidence", json={})
        assert "report" in {e["type"] for e in follow(client, url.split("/")[-1], "done")}
