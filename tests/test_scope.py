"""How thorough the team is, and where it may look."""

import pytest
from test_api import follow

from research_team import researcher
from research_team.choices import Look, site
from research_team.config import Settings
from research_team.researcher import allowed, search_sites
from research_team.web import FetchError

QUESTION = "Do heat pumps save money?"
NOTE = b"Heat pumps save money in most of the cold homes that we visited, as our own notes say. "


def test_a_quick_look_has_one_researcher_no_plan_and_no_reviewer(open_client, deps):
    asked = []
    normal = deps.llm.decide

    async def decide(schema, *rest):
        asked.append(schema.__name__)
        return await normal(schema, *rest)

    deps.llm.decide = decide
    with open_client() as client:
        body = {"question": QUESTION, "depth": "quick", "settle_disagreements": True}
        run = client.post("/api/runs", json=body).json()
        events = follow(client, run["id"], "done")
        assert set(asked) <= {"Extraction", "FactCheck"}
        kinds = [e["type"] for e in events]
        assert kinds.count("findings") == 1 and "report" in kinds
        assert not {"approval", "review", "rewrite", "disagreements"} & set(kinds)
        assert next(e for e in events if e["type"] == "options")["depth"] == "quick"
        # A new version of it is a normal one, so a reviewer looks at what is reused.
        asked.clear()
        again = client.post(f"/api/runs/{run['id']}/branch", json={}).json()
        follow(client, again["id"], "done")
        assert "Review" in asked


def test_the_time_that_reports_took_is_told_by_model_and_depth(open_client):
    with open_client() as client:
        for depth in ("quick", "normal"):
            body = {"question": QUESTION, "auto_approve": True, "depth": depth}
            run = client.post("/api/runs", json=body).json()
            follow(client, run["id"], "done")
            for event in client.app.state.manager.events[run["id"]]:
                if event["type"] == "usage":
                    event["seconds"] = 60 if depth == "quick" else 200
        client.post(f"/api/runs/{run['id']}/ask", json={"question": "And in Norway?"})
        usage = client.app.state.manager.events[run["id"]][-1]
        assert usage["type"] == "usage"
        usage["seconds"] = 999  # an answer to a later question is no part of the report
        assert client.get("/api/models").json()["times"] == {
            "demo:rules": {"quick": [60], "normal": [200]}
        }


def test_the_limits_follow_from_the_usual_ones():
    usual = Settings(_env_file=None, max_questions=2, max_rounds=1, max_steps=1)
    limits = lambda s: (s.max_questions, s.max_rounds, s.max_steps)  # noqa: E731
    assert limits(usual.at_depth("normal")) == (2, 1, 1)
    assert limits(usual.at_depth("quick")) == (1, 1, 1)
    assert limits(usual.at_depth("thorough")) == (4, 2, 3)
    assert limits(usual) == (2, 1, 1)


def test_the_team_looks_only_where_it_may(open_client, deps):
    offered, searched = set(), []
    act, search = deps.llm.act, deps.search

    async def watch(messages, tools, data):
        offered.update(tool.name for tool in tools)
        assert "Look only in the user's own documents." in messages[1].content
        return await act(messages, tools, data)

    async def count(query, key):
        searched.append(query)
        return await search(query, key)

    deps.llm.act, deps.search = watch, count
    deps.library.add("notes.txt", NOTE * 5)
    with open_client() as client:
        body = {"question": QUESTION, "auto_approve": True}
        body["look"] = {"web": False, "papers": False}
        run = client.post("/api/runs", json=body).json()
        events = follow(client, run["id"], "done")
        # The rules ask for a web search all the same, but they don't get one.
        assert offered == {"search_documents"} and not searched
        report = next(e for e in events if e["type"] == "report")
        assert {s["url"].split(":")[0] for s in report["sources"]} == {"doc"}


@pytest.mark.parametrize(
    ("look", "says"),
    [
        ({"web": False, "papers": False, "documents": False}, "at least one place"),
        ({"only": ["not a site"]}, "not the name of a web site"),
    ],
)
def test_impossible_choices_are_refused(open_client, look, says):
    with open_client() as client:
        reply = client.post("/api/runs", json={"question": QUESTION, "look": look})
        assert reply.status_code == 422 and says in reply.json()["detail"]


def test_sites_are_understood_however_they_are_written():
    for text in ("who.int", " https://www.WHO.int/news?x=1", "www.who.int/"):
        assert site(text) == "who.int"
    for text in ("", "localhost", "a b.com", "who"):
        with pytest.raises(ValueError):
            site(text)
    assert Look().chosen() == {}
    assert Look(never=["x.com", "www.x.com"]).chosen() == {"never": ["x.com"]}


def test_tools_for_each_place():
    names = lambda **look: [tool.name for tool in allowed(look)]  # noqa: E731
    assert len(names()) == 4
    assert names(web=False) == ["read_page", "search_academic_papers", "search_documents"]
    assert names(web=False, papers=False) == ["search_documents"]


async def test_searching_only_some_sites_or_never_on_others(deps, monkeypatch):
    asked = []

    async def search(query, _key):
        asked.append(query)
        if "broken.example" in query:
            raise FetchError("no answer")
        at = query.partition("site:")[2] or "any.example"
        urls = [f"https://www.{at}/{n}" for n in range(4)] + ["https://spam.example/1"]
        return [{"url": url, "title": "t", "text": "x"} for url in urls]

    deps.search = search
    look = {"only": ["a.example", "b.example", "broken.example"]}
    found = [r["url"] for r in await search_sites("pumps", look, deps)]
    assert asked == [f"pumps site:{name}" for name in look["only"]]
    assert found[:3] == [f"https://www.{x}" for x in ("a.example/0", "b.example/0", "a.example/1")]
    assert len(found) == 8 and not any("spam" in url for url in found)
    monkeypatch.setattr(researcher, "progress", lambda *_: None)
    state = {"task": {"id": "1"}, "look": {"never": ["spam.example"]}}
    state["avoid"] = ["https://www.any.example/3"]
    rest = [r["url"] for r in await researcher.find("web_search", "pumps", state, deps)]
    assert rest == [f"https://www.any.example/{n}" for n in range(3)]
    with pytest.raises(FetchError):
        await search_sites("pumps", {"only": ["broken.example"]}, deps)
