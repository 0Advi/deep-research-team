"""One researcher: a subgraph that loops over tools, then extracts checked findings.

agent <-> tools               seek <-> judge
  |                           (for a small model on this computer: legwork.py)
open_pages
  |
extract
"""

import asyncio
import logging
import textwrap
from dataclasses import dataclass
from itertools import zip_longest
from uuid import uuid4

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from . import prompts
from .config import Settings
from .errors import RETRY, ModelCutOffError
from .guard import without_orders
from .library import Library, relevant_parts, size, terms
from .llm import LLM
from .papers import DOI, Paper, look_up, open_copy, search_papers
from .questions import about_now
from .schemas import Evidence, Extraction, ResearcherState
from .shelf import Shelf
from .sources import fingerprint, host, kind, same_publisher, within
from .verify import around, quote_in_text, tidy_findings, without_citations
from .web import LINK, FetchError, archived_copy, fetch_page, published, search_web

log = logging.getLogger(__name__)
FULL_PAGES = 5  # as many pages as `extract` has room for
MOST_TRIED, PATIENCE = 10, 15  # pages that `open_pages` tries at once, and seconds for each
MOST_RESULTS = 6  # of one search that a model reads
KEPT_DAYS, KEPT_HOURS = 30, 24  # how long a page and the results of a search are used again
MOST_NAMED = 3  # pages whose addresses are in the question
ABOUT_PAGE = ("date", "copy", "study", "worth", "authors", "orders")  # what is kept with its text


@dataclass
class Deps:
    """What nodes need from outside. Passed as LangGraph runtime context, never saved."""

    settings: Settings
    llm: LLM | None  # None until models.py puts in the one that is chosen
    library: Library
    research_llm: LLM | None = None  # None means the researchers share `llm`
    documents: bool = True  # whether these models may see the user's own documents
    hurry: bool = False  # the user wants the report now, from what is there (runs.hurry)
    shelf: Shelf | None = None  # pages that were read before
    fresh: bool = False  # nothing from the shelf, because the user wants to know what has changed
    search = staticmethod(search_web)
    fetch = staticmethod(fetch_page)
    papers = staticmethod(search_papers)
    look_up = staticmethod(look_up)
    open_copy = staticmethod(open_copy)
    archived_copy = staticmethod(archived_copy)

    @property
    def may_search_documents(self) -> bool:
        """Web pages that the user added to the documents are no secret, whoever reads them."""
        return self.documents or self.library.has_pages()

    @property
    def researcher(self) -> LLM:
        return self.research_llm or self.llm

    @property
    def page_bytes(self) -> int:
        """How much of a page is read. If the model only judges sentences, plain code reads it."""
        return 3_000 if self.researcher.small and not self.researcher.judges else 15_000

    @property
    def check_batch(self) -> int:
        """Statements per fact-checking call. Small models lose their way in long lists."""
        return 3 if self.llm.small else 8

    @property
    def parallel(self) -> int:
        """How many of the team work at the same time."""
        return min(self.llm.parallel, self.researcher.parallel)


# These functions only describe the tools to the model; run_tool below does the work.
@tool
def web_search(query: str) -> str:
    """Search the web. Returns titles, URLs and short snippets."""
    raise NotImplementedError


@tool
def read_page(url: str) -> str:
    """Read a web page or PDF in full. Only works for URLs that a search returned."""
    raise NotImplementedError


@tool
def search_academic_papers(query: str) -> str:
    """Search journal articles. Returns titles, years and abstracts."""
    raise NotImplementedError


@tool
def search_documents(query: str) -> str:
    """Search the user's own uploaded documents. Returns matching passages."""
    raise NotImplementedError


TOOLS = [web_search, read_page, search_academic_papers, search_documents]
PREVIEWS = ("web_search", "search_academic_papers")  # these return less than the full source
PLACES = {  # tool -> what the user calls it (choices.Look), and what the researcher does
    "web_search": ("web", "the web"),
    "search_academic_papers": ("papers", "journal articles"),
    "search_documents": ("documents", "the user's own documents"),
}


def allowed(look: dict, documents: bool = True) -> list:
    """The tools for the places where the user wants the team to look. `documents`: whether there
    are any that this model may see."""
    names = {name for name, (place, _) in PLACES.items() if look.get(place, True)}
    if not documents:
        names.discard("search_documents")
    if names.intersection(PREVIEWS):
        names.add("read_page")
    return [tool for tool in TOOLS if tool.name in names]


async def named_pages(state: ResearcherState, deps: Deps) -> tuple[str, dict]:
    """The pages whose addresses the user put into the question: what to tell the researcher about
    them, and the evidence."""
    blocks, evidence = [], {}
    links = [link.rstrip(".,;:!?)") for link in LINK.findall(state["overall_question"])]
    for link in list(dict.fromkeys(links))[:MOST_NAMED]:
        progress(state["task"], "reading", link)
        try:
            page, orders = await screened(await deps.fetch(link), state)
        except FetchError as error:
            progress(state["task"], "unreadable", link)
            blocks.append(f"{link} could not be opened: {error}.")
            continue
        text = relevant_parts(page, state["task"]["question"], deps.page_bytes)
        evidence[link] = {
            "title": title_of(page) or link,
            "text": text,
            "preview": False,
            "date": published(page),
            "orders": orders,
            "print": await asyncio.to_thread(fingerprint, page),
        }
        tell_of_orders(state["task"], link, evidence[link]["title"], orders)
        blocks.append(prompts.source_block(link, evidence[link]["title"], link, text))
    if not blocks:
        return "", {}
    return "\n\nThe user named these pages, so start from them:\n" + "\n\n".join(blocks), evidence


def title_of(page: str) -> str:
    """The first line of a page that could be its title."""
    for line in page.splitlines()[:5]:
        if len(line) > 8 and not line.startswith("Published: "):
            return textwrap.shorten(line.strip("# "), 110)
    return ""


async def search_sites(query: str, look: dict, deps: Deps) -> list[dict]:
    """Search the web, on the sites that the user wants if they named some."""
    only = tuple(look.get("only", ()))
    queries = [f"{query} site:{name}" for name in only] or [query]
    key = deps.settings.tavily_api_key
    replies = await asyncio.gather(*(deps.search(q, key) for q in queries), return_exceptions=True)
    found = [reply for reply in replies if not isinstance(reply, BaseException)]
    if not found:
        raise replies[0]
    mixed = [r for row in zip_longest(*found) for r in row if r]  # one from each site in turn
    return [r for r in mixed if within(host(r["url"]), only)] if only else mixed


def progress(task: dict, stage: str, detail: str = "") -> None:
    get_stream_writer()({"type": "progress", "id": task["id"], "stage": stage, "detail": detail})


async def screened(text: str, state: ResearcherState) -> tuple[str, list[dict]]:
    """What a page says to its readers, and what it tried to tell the team (guard.py)."""
    return await asyncio.to_thread(without_orders, text, state.get("overall_question", ""))


def tell_of_orders(task: dict, url: str, title: str, orders: list[dict]) -> None:
    if orders:
        found = {"url": url, "title": title, "orders": orders[:3]}
        get_stream_writer()({"type": "guarded", "id": task["id"], **found})


async def agent(state: ResearcherState, runtime: Runtime[Deps]) -> dict:
    deps, task = runtime.context, state["task"]
    messages, new = state.get("messages", []), []
    tools, evidence = allowed(state.get("look", {}), deps.may_search_documents), {}
    searches = [tool.name for tool in tools if tool.name in PLACES]
    if not messages:
        brief = (
            f"Overall question: {state['overall_question']}\n\n"
            f"Your sub-question: {task['question']}\nWhy it matters: {task['why']}"
        )
        if state.get("sides"):
            brief += f"\n\n{prompts.two_sides(state['sides'])}"
        if len(searches) < len(PLACES):
            brief += f"\n\nLook only in {' and '.join(PLACES[name][1] for name in searches)}."
        named, evidence = await named_pages(state, deps)
        brief += named
        new = [
            SystemMessage(prompts.system(prompts.RESEARCH, max_steps=deps.settings.max_steps)),
            HumanMessage(brief),
        ]
    progress(task, "thinking")
    try:
        reply = await deps.researcher.act([*messages, *new], tools, {"question": task["question"]})
    except ModelCutOffError:
        # It thought in circles, and might do so each time. Go on with what it found, or search for
        # the question as it is.
        search = {"name": searches[0], "args": {"query": task["question"]}, "id": uuid4().hex}
        reply = AIMessage("", tool_calls=[] if state.get("evidence") else [search])
    return {
        "messages": [*new, reply],
        "steps": state.get("steps", 0) + 1,
        "evidence": evidence,
    }


def mentions(text: str, state: ResearcherState) -> int:
    """How many words of the sub-question and of the overall question a text mentions."""
    asked = f"{state['overall_question']} {state['task']['question']}"
    return len(set(terms(asked)) & set(terms(text)))


async def read_in_full(
    url: str, state: ResearcherState, deps: Deps, paper: Paper | None = None
) -> Evidence:
    """What the page itself says, to replace what a search said about it. For a paper, that is a
    free copy of it if there is one. Of a page that is closed, it is what an archive kept, or at
    least its abstract. `paper` is what the indexes know about it, if that was looked up already."""
    known, days = state["evidence"][url], 1 if about_now(state["overall_question"]) else KEPT_DAYS
    orders: list[dict] = []
    if deps.shelf and not deps.fresh:
        if kept := await asyncio.to_thread(deps.shelf.page, url, days):
            return await from_shelf(url, kept, state, deps)

    def fitting(page: str) -> str:
        text = relevant_parts(page, state["task"]["question"], deps.page_bytes)
        # An error or a login page mentions next to nothing of what its search result did.
        if 3 * mentions(text, state) < mentions(f"{known['title']} {known['text']}", state):
            raise FetchError(
                "The site shows something else there, such as an error or a login page"
            )
        return text

    async def whole() -> tuple[str, str, str]:
        """The page, what of it fits the question, and where it was read if not at its address."""

        async def taken(page: str, copy: str = "") -> tuple[str, str, str]:
            page, orders[:] = await screened(page, state)
            return page, fitting(page), copy

        if paper and DOI.match(url) and (found := await deps.open_copy(paper)):
            return await taken(*found)
        try:
            return await taken(await deps.fetch(url))
        except FetchError:
            found = paper and not DOI.match(url) and await deps.open_copy(paper)
            if not found and not (found := await deps.archived_copy(url)):
                raise
            return await taken(*found)

    if not paper and kind(url) == "paper":
        paper = await deps.look_up(url)
    known = known | about_paper(paper)
    try:
        page, text, copy = await whole()
    except FetchError:
        if not paper or not paper.abstract:
            raise
        return known | {"shut": True}  # with the abstract
    known |= {"copy": copy, "text": text, "preview": False}
    known["date"] = published(page) or known.get("date", "")
    known["orders"] = orders or known.get("orders", [])
    tell_of_orders(state["task"], url, known["title"], orders)
    if deps.shelf:
        about = {key: known.get(key, "") for key in ABOUT_PAGE}
        await asyncio.to_thread(deps.shelf.put, url, known["title"], page, **about)
    return known | {"print": await asyncio.to_thread(fingerprint, page)}


def about_paper(paper: Paper | None) -> dict:
    """What the indexes add to the evidence. An abstract says more than a line in a search result,
    but it is not the paper."""
    if not paper:
        return {}
    about = {"study": paper.study, "worth": paper.worth}
    return about | ({"text": paper.abstract} if paper.abstract else {})


async def from_shelf(url: str, kept: dict, state: ResearcherState, deps: Deps) -> Evidence:
    """A page as somebody read it for earlier research."""
    text = relevant_parts(kept["text"], state["task"]["question"], deps.page_bytes)
    known = state.get("evidence", {}).get(url, {})
    tell_of_orders(state["task"], url, kept["title"], kept.get("orders") or [])
    about = {key: value for key, value in kept.items() if key not in ("text", "read_at")}
    return (
        known
        | about
        | {
            "text": text,
            "preview": False,
            "read_at": kept["read_at"][:10],
            "print": await asyncio.to_thread(fingerprint, kept["text"]),
        }
    )


async def find(place: str, words: str, state: ResearcherState, deps: Deps) -> list[dict]:
    """The results of a search. `place` is the name of the tool for it."""
    task, look = state["task"], state.get("look", {})
    if place == "search_documents":
        only_public = not deps.documents
        results = await asyncio.to_thread(deps.library.search, words, only_public=only_public)
        if results or not look.get("web", True):
            progress(task, "searching", f"Your documents: {words}")
    else:
        progress(task, "searching", words if place == "web_search" else f"Papers: {words}")
        where = " ".join([place, *(look.get("only", ()) if place == "web_search" else ())])
        hours, results = 1 if about_now(words) else KEPT_HOURS, None
        if deps.shelf and not deps.fresh:
            results = await asyncio.to_thread(deps.shelf.results, where, words, hours)
        if results is None:
            ask = search_sites(words, look, deps) if place == "web_search" else deps.papers(words)
            results = await ask
            if deps.shelf and results:
                await asyncio.to_thread(deps.shelf.keep, where, words, results)
    never, avoid = tuple(look.get("never", ())), state.get("avoid", [])
    results = [r for r in results if r["url"] not in avoid and not within(host(r["url"]), never)]
    return [await plain_result(result, state) for result in results]


async def plain_result(result: dict, state: ResearcherState) -> dict:
    """A search result without what its page wants to tell an AI, in the title as well."""
    text, orders = await screened(result["text"], state)
    title, more = await screened(result["title"], state)
    if not orders and not more:
        return result
    title = host(result["url"]) or "Document" if more else title
    tell_of_orders(state["task"], result["url"], title, orders + more)
    return result | {"text": text, "title": title, "orders": orders + more}


def evidence_from(result: dict, place: str) -> Evidence:
    """What a search says about a source, until somebody has read it."""
    return {
        "title": result["title"],
        "text": result["text"],
        "preview": place in PREVIEWS,
        "date": result.get("date", ""),
        "link": result.get("link", ""),
        "authors": result.get("authors", ""),
        "study": result.get("study", ""),
        "worth": result.get("worth", 0),
        "said": result["text"] if place == "web_search" else "",
        "orders": result.get("orders", []),
        "print": fingerprint(result["text"]),
    }


async def run_tool(call: dict, state: ResearcherState, deps: Deps) -> tuple[str, dict]:
    """Return the text for the model and any evidence to keep."""
    name, args, task = call["name"], call["args"], state["task"]
    known, look = state.get("evidence", {}), state.get("look", {})
    try:
        if name not in {tool.name for tool in allowed(look, deps.may_search_documents)}:
            raise FetchError(f"There is no tool called {name}")
        if name == "read_page":
            url = str(args.get("url", ""))
            # Only pages a search returned: a hostile page can't send us to a URL of its own.
            if url not in known or url.startswith("doc://"):
                raise FetchError("Only URLs from your web search results can be read")
            title = known[url]["title"]
            progress(task, "reading", title)
            try:
                item = await read_in_full(url, state, deps)
            except FetchError:
                progress(task, "unreadable", title)
                raise
            return prompts.source_block(url, title, url, item["text"]), {url: item}

        query = str(args.get("query", "")).strip()
        if not query:
            raise FetchError("The query was empty")
        results = await find(name, query, state, deps)
    except FetchError as e:
        return f"Error: {e}.", {}
    if not results:
        return "No results.", {}
    # The model reads the first ones. `open_pages` may look at the others, too.
    shown = results[:MOST_RESULTS]
    blocks = [prompts.source_block(r["url"], r["title"], r["url"], r["text"]) for r in shown]
    # A snippet must not replace a page that was already read in full.
    fresh = {r["url"]: evidence_from(r, name) for r in results if r["url"] not in known}
    return "\n\n".join(blocks), fresh


async def tools(state: ResearcherState, runtime: Runtime[Deps]) -> dict:
    calls = state["messages"][-1].tool_calls
    outcomes = await asyncio.gather(*(run_tool(c, state, runtime.context) for c in calls))
    evidence: dict = {}
    for _, found in outcomes:
        for url, item in found.items():
            if url not in evidence or not item["preview"]:
                evidence[url] = item
    return {
        "messages": [
            ToolMessage(text, tool_call_id=call["id"], name=call["name"])
            for call, (text, _) in zip(calls, outcomes, strict=True)
        ],
        "evidence": evidence,
    }


def after_agent(state: ResearcherState, runtime: Runtime[Deps]) -> str:
    if runtime.context.hurry and state.get("evidence"):
        return "extract"
    return "tools" if state["messages"][-1].tool_calls else "open_pages"


def after_tools(state: ResearcherState, runtime: Runtime[Deps]) -> str:
    if runtime.context.hurry:
        return "open_pages"
    return "agent" if state["steps"] < runtime.context.settings.max_steps else "open_pages"


def is_preview(item: dict) -> bool:
    return item.get("preview", False)  # runs saved by an older version lack the field


async def open_pages(state: ResearcherState, runtime: Runtime[Deps]) -> dict:
    """If the model read too few pages, as small ones often do, open as many as there is room for.
    Many sites turn programs away, so this tries more pages than it needs. It keeps those that
    mention most of the question's words. A page with half as many as the best one is off topic."""
    deps, task, known = runtime.context, state["task"], state.get("evidence", {})
    web = {url: item for url, item in known.items() if not url.startswith("doc://")}
    read = [url for url, item in web.items() if not is_preview(item)]
    if len(read) >= deps.settings.min_pages:
        return {}
    found = await search_unasked(state, deps)
    state = state | {"evidence": known | found}
    others = [url for url in [*web, *found] if url not in read][: MOST_TRIED + len(found)]
    if not others:
        return {}

    async def attempt(url: str) -> Evidence | None:
        try:
            async with asyncio.timeout(PATIENCE):
                return await read_in_full(url, state, deps)
        except (FetchError, TimeoutError):
            return None
        except Exception:  # no page may cost the researcher what it has found so far
            log.warning("Could not read %s", url, exc_info=True)
            return None

    progress(task, "opening")
    items = zip(others, await asyncio.gather(*(attempt(url) for url in others)), strict=True)
    opened, best = {url: item for url, item in items if item}, {}
    if not opened:
        progress(task, "unreadable")
    score = {url: mentions(item["text"], state) for url, item in opened.items()}
    for url in sorted(score, key=lambda url: -score[url]):
        have = [*read, *best]
        on_topic = 2 * score[url] > max(score.values())
        if len(have) >= FULL_PAGES or not on_topic:
            break
        if not any(same_publisher(url, other) for other in have):
            best[url] = opened[url]
            progress(task, "reading", opened[url]["title"])
    return {"evidence": found | best}


async def search_unasked(state: ResearcherState, deps: Deps) -> dict:
    """What the web says to the question as it is, if the model never searched there. With few
    steps, a small one may look only for papers, or only in the user's documents."""
    asked = {call["name"] for m in state["messages"] for call in getattr(m, "tool_calls", [])}
    open_ = {tool.name for tool in allowed(state.get("look", {}))}
    if "web_search" in asked or "web_search" not in open_ or deps.hurry:
        return {}
    call = {"name": "web_search", "args": {"query": state["task"]["question"]}}
    return (await run_tool(call, state, deps))[1]


def pick_evidence(evidence: dict, budget: int) -> dict[str, dict]:
    """Label evidence E1, E2..., pages read in full first, within a size budget."""
    picked, used = {}, 0
    for url, item in sorted(
        evidence.items(), key=lambda kv: (is_preview(kv[1]), -len(kv[1]["text"]))
    ):
        if used + size(item["text"]) <= budget:
            picked[f"E{len(picked) + 1}"] = {"url": url, **item}
            used += size(item["text"])
    return picked


async def extract(state: ResearcherState, runtime: Runtime[Deps]) -> dict:
    deps, task = runtime.context, state["task"]
    evidence = pick_evidence(state.get("evidence", {}), deps.page_bytes * FULL_PAGES)
    if not evidence:
        return {"findings": []}
    progress(task, "checking", "Matching quotes to their sources")
    blocks = [
        prompts.source_block(
            i, e["title"] + (" (search preview)" if is_preview(e) else ""), e["url"], e["text"]
        )
        for i, e in evidence.items()
    ]
    result = await deps.researcher.decide(
        Extraction,
        prompts.system(prompts.EXTRACT),
        f"Overall question: {state['overall_question']}\nSub-question: {task['question']}\n\n"
        + "\n\n".join(blocks),
        {"question": task["question"], "evidence": evidence},
    )
    found = tidy_findings(result["findings"], deps.settings.max_findings)
    return {
        "findings": [
            await as_finding(task, n, f, evidence.get(f["source"])) for n, f in enumerate(found, 1)
        ]
    }


async def as_finding(task: dict, n: int, found: dict, source: dict | None) -> dict:
    """A finding with all that the team and the page need to know about it. `found` has the claim,
    the quote and the confidence, and `source` the evidence with its address."""
    source = source or {"url": "", "title": "Unknown source", "text": ""}
    before, after = await asyncio.to_thread(around, found["quote"], source["text"])
    claim = without_citations(found["claim"])  # the page's own footnote marks
    return {
        "id": f"{task['id']}-{n}",
        "question_id": task["id"],
        "claim": found["quote"] if found["claim"] == found["quote"] else claim,
        "quote": found["quote"],
        "confidence": found["confidence"],
        "url": source["url"],
        "title": source["title"],
        "preview": is_preview(source),
        "kind": kind(source["url"]),
        "date": source.get("date", ""),
        "link": source.get("link", ""),
        "copy": source.get("copy", ""),
        "authors": source.get("authors", ""),
        "study": source.get("study", ""),
        "read_at": source.get("read_at", ""),
        "orders": len(source.get("orders") or []),
        "before": before,
        "after": after,
        "verified": await asyncio.to_thread(quote_in_text, found["quote"], source["text"]),
    }


def build_researcher():
    from .legwork import after_judge, judge, seek  # which needs what stands above

    def first(state: ResearcherState, runtime: Runtime[Deps]) -> str:
        return "seek" if runtime.context.researcher.judges else "agent"

    graph = StateGraph(ResearcherState, context_schema=Deps)
    graph.add_node("agent", agent, retry_policy=RETRY)
    graph.add_node("tools", tools)
    graph.add_node("open_pages", open_pages)
    graph.add_node("extract", extract, retry_policy=RETRY)
    graph.add_node("seek", seek, retry_policy=RETRY)
    graph.add_node("judge", judge, retry_policy=RETRY)
    graph.add_conditional_edges(START, first, ["agent", "seek"])
    graph.add_edge("seek", "judge")
    graph.add_conditional_edges("judge", after_judge, ["seek", END])
    graph.add_conditional_edges("agent", after_agent, ["tools", "open_pages", "extract"])
    graph.add_conditional_edges("tools", after_tools, ["agent", "open_pages"])
    graph.add_edge("open_pages", "extract")
    graph.add_edge("extract", END)
    return graph.compile()
