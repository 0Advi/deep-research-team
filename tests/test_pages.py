"""The pages that the app opens itself when a researcher's model read too few."""

import asyncio

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from research_team import researcher
from research_team.web import FetchError

TASK = {"id": "1", "question": "Do heat pumps save money in cold climates?", "why": "It matters"}
SNIPPET = "A snippet that says heat pumps save money."
GOOD = "Heat pumps save money in cold climates when they replace electric heating, a study found."
FAIR = "Heat pumps save money in most of the homes that this magazine has visited in four years."
POOR = "Heat pumps are quiet, and there are models of many sizes and colours for each kind of home."

SHUT, WALL, BUG = "https://shut.example/a", "https://wall.example/a", "https://bug.example/a"
WEAK, BEST, SECOND = "https://weak.example/a", "https://best.example/a", "https://second.example/a"
SAME = "https://www.best.example/b"
WEB = {
    SHUT: FetchError("The site answered with error 403"),
    WALL: "Security check before opening. Switch on JavaScript and load this page again, please.",
    BUG: ValueError("a library stumbled over this page"),
    WEAK: POOR,
    BEST: GOOD,
    SAME: GOOD,
    SECOND: FAIR,
}


async def research(deps, web=WEB, opens=()):
    """Run a researcher whose model searches, opens the pages in `opens`, and stops. `web` maps
    each address to the text of its page, or to the error that it gives."""
    tried, steps = [], []

    def calls(name, key, values):
        return [{"name": name, "args": {key: v}, "id": f"{name} {v}"} for v in values]

    async def act(messages, tools, data):
        turn = sum(isinstance(m, AIMessage) for m in messages)
        if turn == 0:
            wanted = calls("web_search", "query", ["savings"])
            wanted += calls("search_documents", "query", ["savings"])
        else:
            wanted = calls("read_page", "url", opens) if turn == 1 else []
        return AIMessage("", tool_calls=wanted)

    async def search(query, _key):
        return [{"url": url, "title": url, "text": SNIPPET} for url in web]

    async def fetch(url):
        tried.append(url)
        if isinstance(web[url], Exception):
            raise web[url]
        await asyncio.sleep(5 if web[url] == "slow" else 0)
        return web[url]

    deps.llm.act, deps.search, deps.fetch = act, search, fetch
    graph, state = researcher.build_researcher(), {}
    async for mode, data in graph.astream(
        {"overall_question": TASK["question"], "task": TASK},
        context=deps,
        stream_mode=["custom", "values"],
    ):
        if mode == "custom":
            steps.append((data["stage"], data["detail"]))
        else:
            state = data
    read = [url for url, item in state["evidence"].items() if not item["preview"]]
    return state, [url for url in read if not url.startswith("doc://")], tried, steps


async def test_the_best_pages_are_opened_if_the_model_only_searched(deps):
    state, read, tried, steps = await research(deps)
    assert sorted(tried) == sorted(WEB)
    assert read == [BEST, SECOND]  # not one off topic, nor a second one from the same publisher
    assert state["evidence"][BEST]["text"] == GOOD and state["evidence"][WALL]["text"] == SNIPPET
    assert not state["findings"][0]["preview"] and state["findings"][0]["url"] == BEST
    at = steps.index(("opening", ""))
    assert steps[at + 1 : at + 3] == [("reading", BEST), ("reading", SECOND)]


async def test_the_app_only_steps_in_if_the_model_opened_too_few(deps):
    deps.settings.min_pages = 2
    _, read, tried, _ = await research(deps, opens=[SECOND])
    assert set(read) == {SECOND, BEST} and tried.count(SECOND) == 1
    _, read, tried, steps = await research(deps, opens=[SECOND, WEAK])
    assert set(read) == {SECOND, WEAK} and len(tried) == 2 and ("opening", "") not in steps
    deps.settings.min_pages = 0
    _, read, tried, _ = await research(deps)
    assert read == tried == []


async def test_documents_neither_count_as_pages_nor_get_fetched(deps):
    deps.settings.min_pages = 1
    deps.library.add("notes.txt", b"Our savings with the new heat pump were 200 euros last year.")
    state, read, tried, _ = await research(deps, {BEST: GOOD})
    assert any(url.startswith("doc://") for url in state["evidence"])
    assert read == tried == [BEST]


async def test_a_page_that_hides_its_text_does_not_replace_its_preview(deps):
    deps.settings.min_pages = 0
    state, read, _, steps = await research(deps, opens=[WALL, BEST])
    assert read == [BEST] and state["evidence"][WALL]["text"] == SNIPPET
    assert ("unreadable", WALL) in steps and ("unreadable", BEST) not in steps
    told = {m.tool_call_id: m.text for m in state["messages"] if isinstance(m, ToolMessage)}
    assert "shows something else" in told[f"read_page {WALL}"]


async def test_nothing_is_lost_if_no_page_opens(deps):
    state, read, _, steps = await research(deps, {SHUT: WEB[SHUT], WALL: WEB[WALL]})
    assert read == [] and set(state["evidence"]) == {SHUT, WALL}
    assert steps[steps.index(("opening", "")) + 1] == ("unreadable", "")


async def test_a_slow_site_does_not_hold_up_the_researcher(deps, monkeypatch):
    monkeypatch.setattr(researcher, "PATIENCE", 0.05)
    async with asyncio.timeout(2):
        _, read, _, _ = await research(deps, {BEST: "slow", SECOND: FAIR})
    assert read == [SECOND]


@pytest.mark.parametrize("found", [2, researcher.MOST_TRIED + 5])
async def test_the_number_of_pages_is_limited(deps, found):
    web = {f"https://site{n}.example/": FAIR for n in range(found)}
    last = f"https://site{min(found, researcher.MOST_TRIED) - 1}.example/"
    _, read, tried, steps = await research(deps, web | {last: GOOD})
    assert len(tried) == min(found, researcher.MOST_TRIED)
    assert len(read) == min(found, researcher.FULL_PAGES)
    assert steps[steps.index(("opening", "")) + 1] == ("reading", last)  # the best one comes first
    deps.settings.min_pages = 99
    _, read, _, _ = await research(deps, web, opens=[*web][:7])
    assert len(read) == min(found, 7)  # more than there is room for, so no others are added


async def test_the_web_is_searched_if_the_model_looked_only_elsewhere(deps):
    asked = []

    async def act(messages, tools, data):
        done = any(isinstance(m, AIMessage) for m in messages)
        call = {"name": "search_academic_papers", "args": {"query": "savings"}, "id": "1"}
        return AIMessage("", tool_calls=[] if done else [call])

    async def papers(query):
        return []

    async def search(query, _key):
        asked.append(query)
        return [{"url": BEST, "title": "Heat pumps", "text": SNIPPET}]

    async def fetch(url):
        return WEB[url]

    deps.llm.act, deps.papers, deps.search, deps.fetch = act, papers, search, fetch
    graph, start = researcher.build_researcher(), {"overall_question": "", "task": TASK}
    state = await graph.ainvoke(start, context=deps)
    assert asked == [TASK["question"]] and not state["evidence"][BEST]["preview"]
    asked.clear()
    state = await graph.ainvoke(start | {"look": {"web": False}}, context=deps)
    assert not asked and not state.get("evidence")
