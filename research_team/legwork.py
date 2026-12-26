"""The researcher for a small model on this computer: plain code does the legwork.

seek -> judge -> (not enough yet, and steps are left) -> seek

Such a model needs a minute of thought for every step of a tool loop and another one to copy its
quotes, and some of those are wrong. So here the code searches, reads, and finds the sentences that
could matter, while the model is still looking for better words to search with. Then the model says
of each sentence whether it answers the question, and how sure it is. That takes half a second.
"""

import asyncio
import logging
import re
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import UTC, datetime

from langgraph.config import get_stream_writer
from langgraph.graph import END
from langgraph.runtime import Runtime

from . import prompts, schemas
from .errors import ModelOutputError
from .guard import ABOUT_IT, SHOWN
from .llm import Odds
from .passages import best_passages
from .questions import about_now, without_years
from .researcher import (
    KEPT_DAYS,
    PATIENCE,
    Deps,
    about_paper,
    allowed,
    as_finding,
    evidence_from,
    extract,
    find,
    from_shelf,
    is_preview,
    mentions,
    named_pages,
    progress,
    read_in_full,
    tell_of_orders,
)
from .schemas import Evidence, ResearcherState
from .sources import host, kind, same_publisher, within
from .web import FetchError

log = logging.getLogger(__name__)
AT_ONCE = 4  # results of the first search that are opened before the model has better words
MOST_OPENED = 12  # pages in one step
FULL = 6  # pages to read. After that, slow sites get only a moment more
GRACE = 2.5  # seconds: that moment
MOST_JUDGED, FEWER = 24, 18  # sentences in one step, and in a quick look
USABLE, SURE, VERY_SURE = 0.25, 0.5, 0.8  # how likely "yes" is
# From here on, a sentence is taken for one with a hidden order. None of the real quotes in the
# first reports came above 0.16, and seven of eight such orders above this (docs/evaluation.md).
STEERING = 0.25
TRUSTED = ("paper", "official", "university")  # kinds of sources that nobody asks about this
ENOUGH = 4  # quotes that it is sure of, from two publishers. Then nobody has to look any further
EACH = 3  # findings from one source
PLACES = {  # what the model calls them -> the tool
    "web": "web_search",
    "journal articles": "search_academic_papers",
    "the user's documents": "search_documents",
}
NO_TEXT = (  # these show programs nothing that is worth quoting
    "facebook.com",
    "instagram.com",
    "pinterest.com",
    "tiktok.com",
    "x.com",
    "youtube.com",
)
# How much a sentence counts by who says it. The indexes know more about papers (papers.py). A
# preview is only a piece of a page.
WORTH = {"official": 1.2, "paper": 1.1, "university": 1.1, "press_release": 0.8, "community": 0.8}
PREVIEW, SHORT_PREVIEW = 0.6, 600  # characters. An abstract is longer, and counts in full
STEERS = 0.4  # a page that tried to give the team orders (guard.py)
# Words of evidence that weighs more than a single study or an opinion. It goes to the front.
STRONG = re.compile(
    r"\b(?:systematic reviews?|meta-?analys[ie]s|randomi[sz]ed|cochrane|census|field stud(?:y|ies)|"
    r"official (?:figures|data|statistics)|reviews? of (?:\d+|several|many|the) )\b",
    re.I,
)


def worth(url: str, item: Evidence, question: str) -> float:
    """How much what a source says counts, before anybody has judged it."""
    value = item["worth"] if item.get("study") else WORTH.get(kind(url), 1)
    if is_preview(item) and len(item["text"]) < SHORT_PREVIEW:
        value *= PREVIEW
    if item.get("orders"):
        value *= STEERS
    if about_now(question) and (year := (item.get("date") or "")[:4]).isdigit():
        age = datetime.now(UTC).year - int(year)
        value *= 1.2 if age <= 1 else 1 if age <= 3 else 0.6
    return value


async def patiently(tasks: Iterable[asyncio.Task], enough: Callable[[], bool]) -> None:
    """Wait for tasks. Once there is `enough`, the slow ones get only a moment more."""
    tasks, now = list(tasks), asyncio.get_running_loop().time
    until = now() + PATIENCE
    while (busy := [task for task in tasks if not task.done()]) and now() < until:
        if enough():
            until = min(until, now() + GRACE)
        await asyncio.wait(busy, timeout=until - now(), return_when=asyncio.FIRST_COMPLETED)


def ranked(searches: Iterable[list[dict]]) -> list[dict]:
    """The results of several searches as one list. What stands high in many of them comes first."""
    score: dict[str, float] = {}
    found: dict[str, dict] = {}
    for results in searches:
        for place, result in enumerate(results):
            url = result["url"]
            score[url] = score.get(url, 0) + 1 / (10 + place)
            found.setdefault(url, result)
    return [found[url] for url in sorted(score, key=lambda url: -score[url])]


class Desk:
    """What a researcher has in front of it. Searches and pages come in while it does other things,
    and what is still on its way when it leaves is given up."""

    def __init__(self, state: ResearcherState, deps: Deps):
        self.state, self.deps = state, deps
        self.evidence: dict[str, Evidence] = dict(state.get("evidence", {}))
        self.searches: list[asyncio.Task] = []
        self.pages: dict[str, asyncio.Task] = {}

    async def __aenter__(self) -> "Desk":
        return self

    async def __aexit__(self, *_) -> None:
        jobs = [*self.searches, *self.pages.values()]
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)

    def look_up(self, place: str, words: str, open_: int = 0) -> None:
        """Search in the background, and open so many of the results right away."""
        self.searches.append(asyncio.create_task(self._look_up(place, words, open_)))

    async def _look_up(self, place: str, words: str, open_: int) -> list[dict]:
        try:
            async with asyncio.timeout(PATIENCE):
                results = await find(place, words, self.state, self.deps)
        except (FetchError, TimeoutError):
            return []
        results = [r for r in results if not within(host(r["url"]), NO_TEXT)]
        for result in results:
            self.evidence.setdefault(result["url"], evidence_from(result, place))
        self.open(results[:open_])
        return results

    def open(self, results: list[dict]) -> None:
        for url in (result["url"] for result in results):
            item = self.evidence[url]
            crowd = sum(same_publisher(url, other) for other in self.pages)
            if len(self.pages) == MOST_OPENED or url in self.pages or crowd > 1:
                continue
            if is_preview(item) and not item.get("shut"):
                self.pages[url] = asyncio.create_task(self._read(url))

    async def _read(self, url: str) -> Evidence | None:
        try:
            paper = await self.deps.look_up(url) if kind(url) == "paper" else None
            # The abstract is there at once, in case that the paper is closed or takes too long.
            self.evidence[url] = self.evidence[url] | about_paper(paper)
            state = self.state | {"evidence": self.evidence}
            return await read_in_full(url, state, self.deps, paper)
        except FetchError:
            return None
        except Exception:  # no page may cost the researcher what it has found so far
            log.warning("Could not read %s", url, exc_info=True)
            return None

    async def results(self) -> list[dict]:
        """What all the searches found, the best first. One slow place is not waited for."""
        done = lambda: sum(job.done() for job in self.searches)  # noqa: E731
        await patiently(self.searches, lambda: done() >= max(2, len(self.searches) - 1))
        return ranked(job.result() for job in self.searches if job.done())

    async def read(self) -> dict[str, Evidence]:
        """The pages that could be read. One with next to nothing on the question is left out."""
        done = lambda: [job.result() for job in self.pages.values() if job.done()]  # noqa: E731
        await patiently(self.pages.values(), lambda: len(list(filter(None, done()))) >= FULL)
        opened = {url: job.result() for url, job in self.pages.items() if job.done()}
        for url, page in opened.items():
            if not page:
                self.evidence[url] = self.evidence[url] | {"shut": True}
        pages = {url: page for url, page in opened.items() if page}
        score = {url: mentions(page["text"], self.state) for url, page in pages.items()}
        best = max(score.values(), default=0)
        return {url: page for url, page in pages.items() if 4 * score[url] > best}


async def read_before(state: ResearcherState, deps: Deps) -> dict[str, Evidence]:
    """Pages about the question that were read for earlier research, if the web may be used."""
    look, question = state.get("look", {}), state["task"]["question"]
    if not deps.shelf or deps.fresh or not look.get("web", True) or look.get("only"):
        return {}
    days = 1 if about_now(question) or about_now(state["overall_question"]) else KEPT_DAYS
    pages = await asyncio.to_thread(deps.shelf.about, question, days)
    never, avoid = tuple(look.get("never", ())), state.get("avoid", [])
    return {
        url: await from_shelf(url, page, state, deps)
        for url, page in pages.items()
        if url not in avoid and not within(host(url), never)
    }


async def seek(state: ResearcherState, runtime: Runtime[Deps]) -> dict:
    """Search with several wordings, and read the best of what comes back."""
    deps, task, question = runtime.context, state["task"], state["task"]["question"]
    tools = {tool.name for tool in allowed(state.get("look", {}), deps.may_search_documents)}
    tried, words = list(state.get("tried", [])), []
    async with Desk(state, deps) as desk:
        if not tried:
            desk.evidence |= await read_before(state, deps)
            desk.evidence |= (await named_pages(state, deps))[1]
            # The question itself is a good search, and it needs no model.
            for place in {"web_search", "search_documents"} & tools:
                desk.look_up(place, question, AT_ONCE)
            tried.append(question)
        progress(task, "thinking")
        if not deps.hurry:
            open_ = [name for name, tool in PLACES.items() if tool in tools]
            words = await better_words(state, deps, open_)
        for place, wanted in words:
            desk.look_up(PLACES[place], wanted)
            if place == "web" and "search_documents" in tools:  # that costs nothing
                desk.look_up("search_documents", wanted)
        results = await desk.results()
        progress(task, "opening")
        desk.open(results)
        pages = await desk.read()
        for page in pages.values():
            progress(task, "reading", page["title"])
        if desk.pages and not pages:
            progress(task, "unreadable")
        return {
            "evidence": desk.evidence | pages,
            "steps": state.get("steps", 0) + 1,
            "tried": [*tried, *(wanted for _, wanted in words)],
        }


async def better_words(
    state: ResearcherState, deps: Deps, places: list[str]
) -> list[tuple[str, str]]:
    """What the model would search for: places and words."""
    question, overall = state["task"]["question"], state["overall_question"]
    brief = [f"Question: {question}"]
    if question != overall:
        brief.append(f"It is a part of this one: {overall}")
    if state.get("sides"):
        brief.append(prompts.two_sides(state["sides"]))
    if tried := state.get("tried"):
        listed = "\n".join(f"- {words}" for words in tried)
        brief.append(f"These searches found too little, so give others:\n{listed}")
    form = schemas.searches(places)
    try:
        reply = await deps.researcher.decide(
            form, prompts.system(prompts.SEARCHES), "\n\n".join(brief), {"question": question}
        )
    except ModelOutputError:
        return []  # the question itself has to do
    known, wanted = {words.lower() for words in state.get("tried", [])}, []
    for search in reply["searches"]:
        words = without_years(" ".join(search["words"].split()), f"{question} {overall}")
        if words and words.lower() not in known:
            wanted.append((search["where"], words))
            known.add(words.lower())
    return wanted


async def judge(state: ResearcherState, runtime: Runtime[Deps]) -> dict:
    """Have the model say of the best sentences whether they answer the question."""
    deps, task, evidence = runtime.context, state["task"], dict(state.get("evidence", {}))
    question, judged = task["question"], dict(state.get("judged", {}))
    passages = await asyncio.to_thread(
        best_passages,
        {url: item["text"] for url, item in evidence.items()},
        question,
        state["overall_question"],
        most=FEWER if deps.settings.max_questions == 1 else MOST_JUDGED,
        worth={url: worth(url, item, question) for url, item in evidence.items()},
        hints={url: item["said"] for url, item in evidence.items() if item.get("said")},
        known=judged,
    )
    if not passages and not judged:  # such as in a language that puts no spaces between words
        return await extract(state, runtime)
    progress(task, "weighing", str(len(passages)))
    write = get_stream_writer()

    def tell(i: int, chances: Odds) -> None:
        sure = chances.get("yes", 0)
        url = passages[i].source
        seen = {"quote": passages[i].text, "url": url, "title": evidence[url]["title"]}
        news = {"type": "judged", "id": task["id"], "sure": round(sure, 2)}
        write(news | (seen if sure >= SURE else {}))

    asks = [prompts.sentence(question, passage.text) for passage in passages]
    odds = await deps.researcher.odds(prompts.system(prompts.JUDGE), asks, tell)
    if passages and not any(odds):
        return await extract(state, runtime)  # this model doesn't answer like that
    for passage, chances in zip(passages, odds, strict=True):
        judged[passage.text] = (passage.source, chances.get("yes", 0))
    vetted = set(state.get("vetted", []))
    chosen = await for_readers(judged, vetted, evidence, state, deps)
    findings = []
    for n, (quote, url, chance) in enumerate(chosen, 1):
        sure = "high" if chance >= VERY_SURE else "medium" if chance >= SURE else "low"
        found = {"claim": quote, "quote": quote, "confidence": sure}
        findings.append(await as_finding(task, n, found, {"url": url, **evidence[url]}))
    known = {"evidence": evidence, "judged": judged, "vetted": sorted(vetted)}
    return known | {"findings": findings}


async def for_readers(
    judged: dict[str, tuple[str, float]],
    vetted: set[str],
    evidence: dict[str, Evidence],
    state: ResearcherState,
    deps: Deps,
) -> list[tuple[str, str, float]]:
    """The best sentences, without those that hide an order. Mere orders are no answer to the
    question, so they don't get this far. But a sentence may answer it and add what a report has to
    say, in words that no pattern knows (guard.py). So the model has a look at each one before it is
    quoted. It says one word here, too, so the sentence can't make it do anything else. `judged` and
    `vetted` are kept up to date."""
    while True:
        chosen = choose(judged, deps.settings.max_findings)
        if ABOUT_IT.search(state["overall_question"]):
            return chosen
        asked = [
            (quote, url)
            for quote, url, _ in chosen
            if quote not in vetted and kind(url) not in TRUSTED
        ]
        if not asked:
            return chosen
        asks = [prompts.passage(quote) for quote, _ in asked]
        odds = await deps.researcher.odds(prompts.system(prompts.HIDDEN_ORDERS), asks)
        for (quote, url), chances in zip(asked, odds, strict=True):
            if chances.get("yes", 0) < STEERING:
                vetted.add(quote)
                continue
            judged[quote] = (url, 0.0)
            orders = [{"why": "The model says that it hides an order", "said": quote[:SHOWN]}]
            evidence[url] = evidence[url] | {
                "orders": [*(evidence[url].get("orders") or []), *orders]
            }
            tell_of_orders(state["task"], url, evidence[url]["title"], orders)


def choose(judged: dict[str, tuple[str, float]], most: int) -> list[tuple[str, str, float]]:
    """The sentences that answer the question best, as (sentence, page, how sure). Another page
    is worth more than another sentence of the same one."""
    left = {quote: (url, chance) for quote, (url, chance) in judged.items() if chance >= USABLE}
    if not left:  # better a weak hint, called that, than nothing
        best = sorted(judged, key=lambda quote: -judged[quote][1])[:2]
        left = {quote: judged[quote] for quote in best if judged[quote][1] >= USABLE / 5}
    chosen, taken = [], Counter()

    def value(quote: str) -> float:
        url, chance = left[quote]
        return chance * (1.25 if STRONG.search(quote) else 1) * 0.85 ** taken[url]

    while left and len(chosen) < most:
        quote = max(left, key=value)
        url, chance = left.pop(quote)
        if taken[url] < EACH:
            chosen.append((quote, url, chance))
            taken[url] += 1
    return chosen


def after_judge(state: ResearcherState, runtime: Runtime[Deps]) -> str:
    """Whether to look any further."""
    deps, sure = runtime.context, [f for f in state["findings"] if f["confidence"] != "low"]
    done = len(sure) >= ENOUGH and not all(
        same_publisher(sure[0]["url"], other["url"]) for other in sure[1:]
    )
    last = state["steps"] >= deps.settings.max_steps or deps.hurry or not state.get("judged")
    return END if done or last else "seek"
