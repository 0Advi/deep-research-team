"""Runs that wait in line, questions that the team follows, and a Mac that stays awake for it."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from test_api import follow, until

from research_team import agenda
from research_team.agenda import Awake, changes, short_answer
from research_team.questions import out_of_date
from research_team.runs import RunManager

BODY = {"question": "Do heat pumps save money?", "auto_approve": True}


@pytest.fixture
def one_at_a_time(monkeypatch):
    """As with a model on this computer."""
    monkeypatch.setattr(RunManager, "_at_home", lambda *_: True)


@pytest.fixture
def gate(deps):
    """Holds everyone who asks the model until it is opened."""
    normal, gate = deps.llm.decide, asyncio.Event()

    async def wait(*args):
        await gate.wait()
        return await normal(*args)

    deps.llm.decide = wait
    return gate


def listed(client):
    return {r["id"]: (r["status"], r["place"]) for r in client.get("/api/runs").json()}


def test_runs_wait_for_each_other(open_client, one_at_a_time, gate):
    with open_client() as client:
        first, second, third, fourth = (
            client.post("/api/runs", json=BODY).json()["id"] for _ in range(4)
        )
        until(lambda: listed(client)[fourth] == ("queued", 3))
        assert listed(client)[first] == ("running", None)
        assert listed(client)[second] == ("queued", 1)
        # Taken out of the line, and let in beside the one at work
        assert client.post(f"/api/runs/{second}/stop").status_code == 202
        assert listed(client)[second][0] == "stopped" and listed(client)[third] == ("queued", 1)
        assert client.post(f"/api/runs/{fourth}/start").status_code == 202
        assert client.post(f"/api/runs/{fourth}/start").status_code == 409
        until(lambda: listed(client)[fourth][0] == "running")
        client.portal.call(gate.set)
        until(lambda: {s for s, _ in listed(client).values()} == {"done", "stopped"})
        kinds = [e.get("status") for e in follow(client, third, "done") if e["type"] == "status"]
        assert kinds == ["queued", "running", "done"]
        events = client.app.state.manager.events[second]
        assert not any(e["type"] == "usage" for e in events)  # it never began


def test_a_run_that_waits_for_a_decision_gives_its_place_away(open_client, one_at_a_time):
    with open_client() as client:
        asks = client.post("/api/runs", json=BODY | {"auto_approve": False}).json()["id"]
        other = client.post("/api/runs", json=BODY).json()["id"]
        until(lambda: listed(client)[asks][0] == "waiting" and listed(client)[other][0] == "done")


@pytest.mark.parametrize("pause", [0, 0.1])
def test_the_line_outlives_a_restart(open_client, one_at_a_time, gate, monkeypatch, pause):
    publish = RunManager._publish

    async def slow(self, *args):
        await publish(self, *args)
        await asyncio.sleep(pause)  # so that the server stops before the run's place was saved

    monkeypatch.setattr(RunManager, "_publish", slow if pause else publish)
    with open_client() as client:
        first, second = (client.post("/api/runs", json=BODY).json()["id"] for _ in range(2))
        until(lambda: listed(client)[second][0] == "queued")
    gate.set()
    with open_client() as client:
        assert listed(client)[first][0] == "stopped"
        until(lambda: listed(client)[second][0] == "done")


def test_looking_again_tells_what_changed(open_client, deps):
    search = deps.search

    async def other(query, key):
        [found] = await search(query, key)
        return [found | {"url": found["url"].replace("example.com", "news.example")}]

    with open_client() as client:
        run = client.post("/api/runs", json=BODY).json()["id"]
        url = f"/api/runs/{run}/again"
        follow(client, run, "done")
        same = client.post(url).json()["id"]
        told = next(e for e in follow(client, same, "done") if e["type"] == "changes")
        assert (told["new"], told["gone"]) == ([], []) and told["same"] == 3
        deps.search = other
        new = client.post(url).json()["id"]
        told = next(e for e in follow(client, new, "done") if e["type"] == "changes")
        assert len(told["new"]) == len(told["gone"]) == 3 and told["same"] == 0
        assert told["answer"] and "[" not in told["answer"]


def test_a_page_that_says_something_else_by_now_is_told():
    text = (
        "Electricity costs 19.1 cents per kilowatt hour for homes in the north.\n"
        "Homes with gas saved nothing at all, and one in five of them paid more."
    )
    quotes = [
        "Electricity costs 18.34 cents per kilowatt hour for homes in the north. It is dear.",
        "Homes with gas saved nothing at all, and one in five of them paid more.",
        "The government pays a third of every new heat pump.",
    ]
    old = {
        "report": "x",
        "sources": [
            {"n": 1, "url": "a", "title": "A", "evidence": [{"quote": q} for q in quotes]},
            {"n": 2, "url": "b", "title": "B", "evidence": [{"quote": "It was not read again."}]},
        ],
    }
    told = changes(old, old | {"sources": []}, {"a": {"text": text}})["reworded"]
    assert [(item["title"], item["before"], item["after"]) for item in told] == [
        ("A", quotes[0].partition(" It")[0], text.partition("\n")[0]),
        ("A", quotes[2], ""),
    ]
    assert changes(old, old)["reworded"] == []  # pages that nobody has kept tell nothing


@pytest.mark.parametrize(
    ("dates", "year"),
    [
        (["", "2020", "2021-05-01"], "2021"),
        ([str(datetime.now(UTC).year)], ""),
        ([str(datetime.now(UTC).year - 1)], ""),
        ([(datetime.now(UTC) - timedelta(days=100)).date().isoformat(), "2001"], ""),
        (["", ""], ""),
    ],
)
def test_old_sources_are_named_if_somebody_asks_about_now(dates, year):
    assert out_of_date(dates) == year


def test_a_followed_question_is_researched_again_when_it_is_due(open_client):
    with open_client() as client:
        run = client.post("/api/runs", json=BODY).json()["id"]
        url = f"/api/runs/{run}/again"
        follow(client, run, "done")
        assert client.put(url, json={"days": 7}).status_code == 204
        assert client.put(url, json={"days": 3}).status_code == 422
    with open_client() as client:  # it is still known after a restart
        manager = client.app.state.manager
        again = lambda: {r["id"]: r["again"] for r in client.get("/api/runs").json()}  # noqa: E731
        assert again()[run]["days"] == 7
        soon = datetime.now(UTC) + timedelta(days=6)
        client.portal.call(manager.look_at_agenda, soon)
        assert len(again()) == 1
        client.portal.call(manager.look_at_agenda, soon + timedelta(days=2))
        [new] = [i for i in again() if i != run]
        # From now on, the new report is the one that is followed.
        assert again()[run] is None and again()[new]["days"] == 7
        follow(client, new, "done")
        assert client.put(f"/api/runs/{new}/again", json={"days": 0}).status_code == 204
        assert again()[new] is None


def test_what_changed_is_told_by_sources_not_by_words():
    source = lambda n, url, **more: {"n": n, "url": url, "title": "T", "date": ""} | more  # noqa: E731
    text = "## Short answer\n\nIt pays [1].\n\nMore."
    old = {"report": text, "sources": [source(1, "https://www.a.example/x/"), source(2, "b://c")]}
    new = {"report": "", "sources": [source(1, "http://A.example/x"), source(2, "https://new")]}
    told = changes(old, new)
    assert [s["url"] for s in told["new"]] == ["https://new"]
    assert [s["url"] for s in told["gone"]] == ["b://c"]
    assert (told["same"], told["answer"]) == (1, "It pays.")
    assert short_answer("## Only a heading") == ""
    # A small model leaves out the empty line.
    assert short_answer("## Short answer\nIn 1697 [1].\n\n## Reasons\n- More") == "In 1697."
    assert short_answer("## Short answer\nIn 1697 [1].\n## Reasons\n- More") == "In 1697."


def test_the_mac_stays_awake_only_while_somebody_works(monkeypatch):
    started = []

    class Process:
        def __init__(self, command, **_):
            started.append(command)
            self.ended = False

        def terminate(self):
            self.ended = True

        def wait(self):
            assert self.ended

    monkeypatch.setattr(agenda.subprocess, "Popen", Process)
    monkeypatch.setattr(Awake, "possible", True)
    awake = Awake()
    awake.update(busy=True)
    first = awake.process
    awake.update(busy=True)
    assert started[0][:2] == ["caffeinate", "-i"] and len(started) == 1
    awake.update(wanted=False)
    assert first.ended and awake.process is None
    awake.update(wanted=True)
    awake.update(busy=False)
    assert len(started) == 2 and awake.process is None


def test_settings_are_kept(open_client):
    with open_client() as client:
        chosen = {"awake": True, "can_stay_awake": False, "shelf": None}
        assert client.get("/api/settings").json() == chosen
        assert client.put("/api/settings", json={"awake": False}).status_code == 204
    with open_client() as client:
        assert client.get("/api/settings").json()["awake"] is False
