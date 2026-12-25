"""Contradictions in the evidence: found, researched, judged, and never hidden."""

import asyncio
import inspect
import json
import re
import time

import pytest
from langgraph.types import Command
from pydantic import BaseModel
from test_api import follow, follow_until_rest
from test_branch import branch, last, questions
from test_graph import Session, start

from research_team import schemas
from research_team.disagreements import new_disagreements, without_research
from research_team.errors import ModelOutputError, ModelRefusedError, stops_everything
from research_team.sources import describe, fingerprint
from research_team.verify import number_sources

MAKER, LAB = "https://maker.example/claims", "https://lab.example/study"
AGENCY = "https://agency.example/data"
SAYS = "Heat pumps cut the heating bills of homes in cold climates by {} percent, {}."
PAGES = {
    MAKER: "Published: 2019-03-01\n" + SAYS.format(60, "their maker promises"),
    LAB: "Published: 2024-05-01\n" + SAYS.format(24, "a field study found"),
    AGENCY: "The energy agency measured heating bills again and published the figures it got.",
}
ASKED = "Which figure for heating bills is right?"
RUN = {"question": "Do heat pumps save money?", "auto_approve": True}


@pytest.fixture
def world(deps):
    """Two sources that contradict each other, and a third that only the settling question finds.
    The model finds the contradiction. Replies can be replaced through `world.replies`."""

    async def search(query, _key):
        found = [AGENCY] if query == ASKED else [MAKER, LAB]
        return [{"url": u, "title": u.split("/")[2], "text": "A snippet."} for u in found]

    async def fetch(url):
        return PAGES[url]

    deps.search, deps.fetch = search, fetch
    deps.told, deps.replies = [], {}
    act, decide, write = deps.llm.act, deps.llm.decide, deps.llm.write

    async def spied_act(messages, tools, data):
        deps.told.append(("researcher", messages[1].text))
        return await act(messages, tools, data)

    async def spied_decide(schema, system, user, data):
        deps.told.append((schema.__name__, user))
        if schema.__name__ == "Comparison" and "Comparison" not in deps.replies:
            ids = {f["url"]: f["id"] for f in data["findings"]}
            return {"contradictions": [pair(ids[MAKER], ids[LAB])] if len(ids) > 1 else []}
        reply = deps.replies.get(schema.__name__)
        if isinstance(reply, Exception):
            raise reply
        return reply or await decide(schema, system, user, data)

    async def spied_write(system, user, data):
        deps.told.append(("writer", user))
        async for text in write(system, user, data):
            yield text

    deps.llm.act, deps.llm.decide, deps.llm.write = spied_act, spied_decide, spied_write
    deps.settings.max_questions = 2
    return deps


def pair(one, other, about="savings on heating bills", question=ASKED):
    return {"first_id": one, "second_id": other, "about": about, "question": question}


def told(world, who):
    return [text for name, text in world.told if name == who]


async def test_a_contradiction_is_researched_judged_and_reported(world):
    s = Session(world)
    state = (await s.run(start(settle_disagreements=True))).values
    found, judged = s.seen("disagreements")
    [item] = found["items"]
    assert item["verdict"] == "" and [side["url"] for side in item["sides"]] == [MAKER, LAB]
    [asked] = s.seen("round")[-1]["questions"]
    assert asked["question"] == ASKED and asked["id"] == item["question_id"] == "3"
    brief = next(text for text in told(world, "researcher") if ASKED in text)
    assert brief.count("<source id=") == 2 and "60 percent" in brief and "24 percent" in brief

    [item] = judged["items"]
    assert (item["verdict"], item["reason"], item["basis"]) == ("second", "It is newer.", ["3-1"])
    assert "measured heating bills again" in told(world, "Ruling")[0]
    assert "is better supported. It is newer." in told(world, "writer")[0]
    report = s.seen("report")[0]
    cited = {source["url"]: source["n"] for source in state["sources"]}
    [reported] = report["disagreements"]
    assert [side["n"] for side in reported["sides"]] == [cited[MAKER], cited[LAB]]
    assert "60 percent" in report["report"] and report["doubts"] == []  # it names both sides
    assert len(told(world, "Comparison")) == 1  # nothing new to compare after the second round


async def test_nothing_of_this_happens_unless_asked_for(world):
    s = Session(world)
    await s.run(start())
    assert not told(world, "Comparison") and not s.seen("disagreements")
    assert len(s.seen("round")) == 1 and s.seen("report")[0]["disagreements"] == []


async def test_it_stays_within_the_limits_of_a_run(world):
    world.settings.max_rounds = 1
    s = Session(world)
    await s.run(start(settle_disagreements=True))
    assert len(s.seen("round")) == 1  # judged from the two sides alone
    assert "Found since:\nNothing" in told(world, "Ruling")[0]
    assert s.seen("report")[0]["disagreements"][0]["verdict"] == "second"

    world.settings.max_rounds = 2
    gaps = [{"question": f"What is missing, part {n}?", "why": ""} for n in range(3)]
    world.replies["Review"] = {"assessment": "", "weak_findings": [], "gaps": gaps}
    s = Session(world)
    await s.run(start(settle_disagreements=True))
    assert len(s.seen("round")) == 2 and len(s.seen("round")[1]["questions"]) == 4
    assert len({q["id"] for r in s.seen("round") for q in r["questions"]}) == 6


class BadRequest(Exception):
    status_code = 400


@pytest.mark.parametrize("failure", [ModelOutputError("?"), ModelRefusedError("no"), BadRequest()])
async def test_a_failed_reply_never_costs_the_report(world, failure):
    world.replies["Comparison"] = failure
    s = Session(world)
    assert (await s.run(start(settle_disagreements=True))).values["report"]
    assert not s.seen("disagreements")

    del world.replies["Comparison"]
    world.replies["Ruling"] = failure
    s = Session(world)
    assert (await s.run(start(settle_disagreements=True))).values["report"]
    [item] = s.seen("report")[0]["disagreements"]
    assert item["verdict"] == "" and "was not judged" in told(world, "writer")[-1]


@pytest.mark.parametrize("step", ["Comparison", "Ruling"])
async def test_a_run_waits_if_nothing_would_work(world, step):
    world.replies[step] = RuntimeError("Your credit balance is too low")
    s = Session(world)
    with pytest.raises(RuntimeError):
        await s.run(start(settle_disagreements=True))
    del world.replies[step]
    state = await s.run(None)
    assert state.values["disagreements"][0]["verdict"] == "second"


async def test_a_settling_researcher_that_fails_does_not_block_the_report(world):
    act, error = world.llm.act, RuntimeError("boom")

    async def failing(messages, tools, data):
        if data["question"] == ASKED:
            raise error
        return await act(messages, tools, data)

    world.llm.act = failing
    s = Session(world)
    state = await s.run(start(settle_disagreements=True))
    assert state.values["report"] and [e["stage"] for e in s.seen("progress")].count("failed") == 1
    assert "Found since:\nNothing" in told(world, "Ruling")[0]

    # If everything would fail, the run waits, and later sends out this researcher again.
    error = RuntimeError("Your credit balance is too low")
    s = Session(world)
    state = await s.run(start(settle_disagreements=True))
    assert state.next == ("collect",) and not s.seen("report")
    world.llm.act = act
    state = await s.run(Command(resume=True))
    assert state.values["report"] and state.values["disagreements"][0]["basis"] == ["3-1"]
    assert "These two sources disagree" in told(world, "researcher")[-1]


def test_which_failures_stop_everything():
    class Denied(Exception):
        status_code = 401

    assert stops_everything(Denied()) and stops_everything(ConnectionError())
    assert stops_everything(RuntimeError("Your credit balance is too low"))
    assert not stops_everything(BadRequest()) and not stops_everything(ModelOutputError("?"))


def test_only_pairs_that_make_sense_are_kept():
    def finding(id_, url, claim):
        return {"id": id_, "url": url, "title": "", "claim": claim, "quote": claim}

    release = SAYS.format(60, "their maker promises in a statement that many papers printed")
    findings = [
        finding("1-1", MAKER, release),
        finding("1-2", MAKER, "Heat pumps cut the heating bills of flats by 50 percent."),
        finding("1-3", "https://copy.example", release),
        finding("2-1", LAB, SAYS.format(24, "a field study found")),
        finding("2-2", AGENCY, "Gas boilers were sold more often last year."),
    ]
    prints = {MAKER: fingerprint(release), "https://copy.example": fingerprint(release)}
    sources = describe(number_sources(findings), prints)
    new = new_disagreements(
        [
            pair("1-1", "9-9"),  # no such finding
            pair("1-1", "1-2"),  # one source
            pair("1-1", "1-3"),  # one text on two sites
            pair("1-1", "2-2"),  # not about the same thing
            pair("[2-1]", "finding 1-1", question=" "),
            pair("1-2", "2-1"),  # the same two sources again
        ],
        sources,
        [],
    )
    assert [(d["first"], d["second"]) for d in new] == [("2-1", "1-1")]
    assert new[0]["question"] == "Who is right about savings on heating bills?"
    assert new_disagreements([pair("1-1", "2-1")], sources, new) == []


async def test_a_report_that_hides_the_better_side_is_sent_back_then_flagged(world):
    drafts = []

    async def write(system, user, data):
        drafts.append(user)
        weaker = next(s["n"] for s in data["sources"] if s["url"] == MAKER)
        yield f"Heat pumps cut heating bills in cold climates by 60 percent [{weaker}]."

    world.llm.write = write
    s = Session(world)
    await s.run(start(settle_disagreements=True))
    assert len(drafts) == 2 and "disagrees about savings on heating bills" in drafts[1]
    [doubt] = s.seen("report")[0]["doubts"]
    assert doubt["reason"].endswith("disagrees about savings on heating bills")

    world.replies["Ruling"] = {"reason": "Different homes.", "verdict": "both"}
    s = Session(world)
    await s.run(start(settle_disagreements=True))
    assert not s.seen("report")[0]["doubts"]


async def test_the_reviewer_can_not_make_a_disagreement_disappear(world):
    decide = world.llm.decide

    async def review(schema, system, user, data):
        if schema.__name__ != "Review" or not told(world, "Comparison"):
            return await decide(schema, system, user, data)
        weak = [{"finding_id": f["id"], "reason": "Contradicted"} for f in data["findings"]]
        return {"assessment": "", "weak_findings": weak, "gaps": []}

    world.llm.decide = review
    s = Session(world)
    state = (await s.run(start(settle_disagreements=True))).values
    assert "3-1" in state["rejected"]
    [item] = s.seen("report")[0]["disagreements"]
    assert all(side["n"] for side in item["sides"])


async def test_what_the_user_leaves_out_no_longer_counts(world):
    s = Session(world)
    await s.run(start(settle_disagreements=True, choose_evidence=True))
    assert s.seen("disagreements")[-1]["items"][0]["verdict"] == "second"
    # The ruling rests on this finding, so it goes too. The disagreement stays.
    await s.run(Command(resume={"choices": {"3-1": "drop"}, "questions": []}))
    [item] = s.seen("report")[0]["disagreements"]
    assert (item["verdict"], item["reason"]) == ("", "")

    s = Session(world)
    await s.run(start(settle_disagreements=True, choose_evidence=True))
    await s.run(Command(resume={"choices": {MAKER: "drop"}, "questions": []}))
    assert s.seen("report")[0]["disagreements"] == []


def test_stop_continue_and_delete_while_a_case_is_settled(open_client, world):
    normal, slow = world.search, True

    async def search(query, key):
        if slow and query == ASKED:
            await asyncio.sleep(3600)
        return await normal(query, key)

    def begin_settling(client):
        run = client.post("/api/runs", json=RUN | {"settle_disagreements": True}).json()
        events = client.app.state.manager.events[run["id"]]
        while not (events[-1].get("stage") == "searching" and events[-1]["id"] == "3"):
            time.sleep(0.02)
        return run["id"]

    world.search = search
    with open_client() as client:
        deleted, stopped = begin_settling(client), begin_settling(client)
        assert client.delete(f"/api/runs/{deleted}").status_code == 204
        assert client.post(f"/api/runs/{stopped}/stop").status_code == 202
    world.told.clear()
    with open_client() as client:  # another server process
        assert [r["id"] for r in client.get("/api/runs").json()] == [stopped]
        slow = False
        assert client.post(f"/api/runs/{stopped}/resume").status_code == 202
        events = follow(client, stopped, "done")
        assert last(events, "report")["disagreements"][0]["basis"] == ["3-1"]
        assert not told(world, "Comparison")  # it had been done, and is not paid for again
        text = client.get(f"/api/runs/{stopped}/report.md").text
        assert "## Disagreements between sources\n- **savings on heating bills**: Source" in text


def test_a_finished_run_can_have_its_disagreements_settled(open_client, world):
    gaps = [{"question": "What do heat pumps cost?", "why": ""}]
    world.settings.max_rounds = 1
    world.replies["Review"] = {"assessment": "", "weak_findings": [], "gaps": gaps}
    with open_client() as client:
        run = client.post("/api/runs", json=RUN).json()
        follow(client, run["id"], "done")
        world.settings.max_rounds = 2
        world.told.clear()
        url = f"/api/runs/{run['id']}"
        new, events = branch(client, url, settle_disagreements=True)
        # It sends out one researcher, and none for the question that was left open.
        assert questions(events)[-1:] == [ASKED] and last(events, "round")["round"] == 2
        assert len(told(world, "Review")) == 1  # of what was new
        assert {ASKED in text for text in told(world, "researcher")} == {True}
        assert last(events, "report")["disagreements"][0]["verdict"] == "second"

        # A version of that one keeps the ruling, unless what it rests on is gone.
        url = f"/api/runs/{new['id']}"
        world.told.clear()
        _, events = branch(client, url)
        assert last(events, "disagreements")["items"][0]["verdict"] == "second"
        assert last(events, "report")["disagreements"][0]["verdict"] == "second"
        assert not told(world, "Ruling")
        _, events = branch(client, url, choices={"3-1": "drop"})
        assert last(events, "disagreements")["items"][0]["verdict"] == ""
        _, events = branch(client, url, plan=questions(events)[:2])
        assert last(events, "disagreements")["items"][0]["verdict"] == ""
        assert last(events, "report")["disagreements"][0]["verdict"] == ""
        _, events = branch(client, url, plan=questions(events)[:1])  # without either side
        assert last(events, "report")["disagreements"] == []


def test_new_research_is_not_mistaken_for_that_of_an_old_case(open_client, world):
    with open_client() as client:
        run = client.post("/api/runs", json=RUN | {"settle_disagreements": True}).json()
        before = follow(client, run["id"], "done")
        assert last(before, "report")["disagreements"][0]["basis"] == ["3-1"]
        run, events = branch(client, f"/api/runs/{run['id']}", plan=questions(before)[:2])
        world.told.clear()
        new = "How loud are they?"  # it gets the id that the settling question had
        _, events = branch(client, f"/api/runs/{run['id']}", plan=[*questions(before)[:2], new])
        assert last(events, "round")["questions"][0]["id"] == "3"
        [brief] = {text for text in told(world, "researcher")}
        assert new in brief and "disagree" not in brief
        [item] = last(events, "report")["disagreements"]
        assert (item["question_id"], item["basis"], item["verdict"]) == ("", [], "")


def test_a_case_that_nobody_looked_into_can_be_researched_later(open_client, world):
    world.settings.max_rounds = 1
    world.replies["Ruling"] = {"reason": "Too little to go on.", "verdict": "unclear"}
    with open_client() as client:
        run = client.post("/api/runs", json=RUN | {"settle_disagreements": True}).json()
        before = follow(client, run["id"], "done")
        assert last(before, "report")["disagreements"][0]["verdict"] == "unclear"
        world.settings.max_rounds = 2
        del world.replies["Ruling"]
        _, events = branch(client, f"/api/runs/{run['id']}", settle_disagreements=True)
        assert questions(events)[-1] == ASKED
        [item] = last(events, "report")["disagreements"]
        assert (item["verdict"], item["basis"]) == ("second", ["3-1"])


def test_only_three_cases_are_researched_at_once(open_client, world):
    async def search(query, _key):
        pair_ = (3, 4) if "evidence" in query else (1, 2)
        return [{"url": f"https://s{n}.example", "title": "", "text": ""} for n in pair_]

    async def fetch(url):
        return SAYS.format(10 * int(url[9]), "a study found")

    def compares(*pairs):
        world.replies["Comparison"] = {"contradictions": [pair(*ids) for ids in pairs]}

    world.search, world.fetch, world.settings.max_questions = search, fetch, 9
    world.replies["Ruling"] = {"reason": "", "verdict": "unclear"}
    with open_client() as client:
        world.settings.max_rounds = 1
        compares(("1-1", "1-2"), ("1-1", "2-1"), ("1-1", "2-2"))
        run = client.post("/api/runs", json=RUN | {"settle_disagreements": True}).json()
        assert len(last(follow(client, run["id"], "done"), "report")["disagreements"]) == 3
        world.settings.max_rounds = 2
        compares(("1-2", "2-1"), ("1-2", "2-2"), ("2-1", "2-2"))
        _, events = branch(client, f"/api/runs/{run['id']}", settle_disagreements=True)
        assert len(last(events, "report")["disagreements"]) == 6
        assert len(last(events, "round")["questions"]) == 3


def test_a_ruling_outlives_research_that_found_nothing():
    case = {"question_id": "3", "basis": [], "verdict": "first", "reason": "Original data."}
    assert without_research(case) == case | {"question_id": ""}


async def test_every_event_lists_only_what_still_counts(world):
    s = Session(world)
    await s.run(start(settle_disagreements=True, choose_evidence=True))
    [item] = s.seen("disagreements")[-1]["items"]
    assert item["verdict"] == "second"
    more = {"choices": {MAKER: "drop"}, "questions": ["How loud are they?"]}
    await s.run(Command(resume=more))
    assert s.seen("disagreements")[-1]["items"] == []


def test_a_half_settled_case_is_finished_by_a_new_version(open_client, world):
    normal = world.search

    async def search(query, key):
        if query == ASKED:
            await asyncio.sleep(3600)
        return await normal(query, key)

    world.search = search
    with open_client() as client:
        run = client.post("/api/runs", json=RUN | {"settle_disagreements": True}).json()
        events, url = client.app.state.manager.events[run["id"]], f"/api/runs/{run['id']}"
        while not (events[-1].get("stage") == "searching" and events[-1]["id"] == "3"):
            time.sleep(0.02)
        client.post(f"{url}/stop")
        assert follow_until_rest(client, run["id"]) == "stopped"
        world.search = normal
        world.told.clear()
        _, events = branch(client, url, settle_disagreements=True)
        assert "These two sources disagree" in told(world, "researcher")[0]
        assert last(events, "report")["disagreements"][0]["basis"] == ["3-1"]


def test_what_models_must_return_fits_strict_modes():
    found = [
        m
        for _, m in inspect.getmembers(schemas, inspect.isclass)
        if m.__module__ == "research_team.schemas"
    ]
    models = [m for m in found if issubclass(m, BaseModel)]
    assert schemas.Ruling in models and len(models) > 5
    for model in models:
        schema = model.model_json_schema()
        assert set(schema["required"]) == set(schema["properties"]), model
        # These would be a default and a dict field.
        assert not {'"default"', '"additionalProperties"'} & set(
            re.findall(r'"\w+"', json.dumps(schema))
        )
