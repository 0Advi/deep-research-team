"""Short questions with one right answer, put to the same model in three ways: alone, with the
results of a search in front of it, and as a team.

The questions are a random sample of SimpleQA Verified by Google DeepMind (MIT license), a thousand
questions about small facts that models tend to get wrong. It was made to test what a model knows by
heart. With a search it tests something else: whether the right page is found, read and understood.
"""

import asyncio
import random
import re
import time
import unicodedata
from copy import copy
from pathlib import Path

from langchain_core.callbacks import get_usage_metadata_callback
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore

from .. import prompts
from ..agenda import short_answer
from ..errors import explain
from ..graph import build_graph
from ..library import relevant_parts
from ..llm import ANSWERING, LLM, thought
from ..researcher import Deps
from ..runs import RESEARCHERS
from ..verify import CITATION, cited_statements
from ..web import FetchError
from .common import PAGE, Results, public_rows, told

DATASET, SPLIT, SIZE = "google/simpleqa-verified", "eval", 1000
PAGES, PAGE_BYTES, PATIENCE = 5, 2_500, 15  # of a plain search: pages, how much of each, seconds
BRIEFLY = (
    400  # tokens of an answer without thinking. Otherwise a small model may ramble on for ever
)
ALONE = (
    "Answer the question in one short sentence. If you do not know the answer, say that you do not "
    "know it."
)
SEARCHED = """Answer the question in one short sentence, using the search results. Cite the number \
of the source in square brackets. If they do not tell, say that you do not know.

{untrusted}"""
NO_ANSWER = re.compile(
    r"\b(?:(?:do|does|did|could|can)(?: not|n['’]t)|cannot|unable to|not possible to|no) "
    r"(?:\w+ ){0,3}(?:know|tell|say|find|answer|determine|contain|specify|information|evidence|"
    r"mention|provide|state|reliable)\b|\bis not (?:known|stated|mentioned|given|clear)\b|"
    r"\bno usable evidence\b",
    re.I,
)


async def questions(kept: Path, count: int, seed: int) -> list[dict]:
    """A random sample, the same one for the same seed. A larger one begins with the smaller."""
    order = list(range(SIZE))
    random.Random(seed).shuffle(order)
    pages = {n // PAGE for n in order[:count]}
    rows = [row for page in sorted(pages) for row in await public_rows(kept, DATASET, SPLIT, page)]
    by_place = {row["row"]: row for row in rows}
    return [
        {key: by_place[place][key] for key in ("row", "problem", "answer", "topic")}
        for place in order[:count]
    ]


# ---------- Three ways to ask ----------


async def say(llm: LLM, system: str, user: str, think: bool = True) -> str:
    """What the model answers if somebody just asks it. If it likes to think first, it may, or else
    it goes on behind a finished thought, as the writer of the team does (llm.py)."""
    if model := getattr(llm, "free_model", None):
        messages = [SystemMessage(system), HumanMessage(user)]
        if llm.judges and not think:
            messages.append(thought(ANSWERING))
            model = model.model_copy(update={"num_predict": BRIEFLY})
        reply = await model.ainvoke(messages)
        if text := reply.text.rpartition("</think>")[2].strip():
            return text  # and if it has used up its room for thoughts, it has to answer without
    text = ""
    async for part in llm.write(system, user, {"follow_up": user, "findings": [], "sources": []}):
        text = "" if part is None else text + part
    return text.strip()


async def alone(deps: Deps, question: str) -> dict:
    return {"answer": await say(deps.llm, ALONE, question)}


async def search(deps: Deps, question: str, think: bool = True) -> dict:
    """What most programs do: put the first results of a search into the prompt."""
    try:
        results = (await deps.search(question, deps.settings.tavily_api_key))[:PAGES]
    except FetchError:
        results = []

    async def text_of(result: dict) -> str:
        try:
            async with asyncio.timeout(PATIENCE):
                page = await deps.fetch(result["url"])
        except (FetchError, TimeoutError):
            return result["text"]
        return f"{result['text']}\n{relevant_parts(page, question, PAGE_BYTES)}"

    texts = await asyncio.gather(*(text_of(result) for result in results))
    blocks = [
        prompts.source_block(str(n), result["title"], result["url"], text)
        for n, (result, text) in enumerate(zip(results, texts, strict=True), 1)
    ]
    found = "\n\n".join(blocks) or "The search found nothing."
    asked = f"Search results:\n{found}\n\nQuestion: {question}"
    said = await say(deps.llm, prompts.system(SEARCHED), asked, think)
    return {"answer": said, "sources": [result["url"] for result in results]}


async def team(deps: Deps, question: str) -> dict:
    """A quick look, as the app does it."""
    graph = build_graph(InMemorySaver(), InMemoryStore())
    deps.settings = deps.settings.at_depth("quick")
    state = await graph.ainvoke(
        {"run_id": "eval", "question": question, "auto_approve": True, "quick": True},
        {
            "configurable": {"thread_id": "eval"},
            "max_concurrency": RESEARCHERS,
            "recursion_limit": 60,
        },
        context=deps,
    )
    if "report" not in state:  # paused because the researcher failed
        raise RuntimeError(next(e for e in state["failures"].values() if e))
    quotes = {s["n"]: [e["quote"] for e in s["evidence"]] for s in state["sources"]}
    return {
        "answer": short_answer(state["report"]),
        "sources": [s["url"] for s in state["sources"]],
        # To judge by hand whether the quotes behind a statement say what it says
        "statements": [
            s | {"quotes": [quote for n in s["cited"] for quote in quotes.get(n, [])]}
            for s in cited_statements(state["report"])
        ],
        "doubts": [d["statement"] for d in state.get("doubts", [])],
        "corrected": len(state.get("corrected", [])),
        "warnings": state["warnings"],
    }


WAYS = {"alone": alone, "search": search, "team": team}


# ---------- Right or wrong ----------


def plain(text: str) -> list[str]:
    text = unicodedata.normalize("NFKD", CITATION.sub("", text).lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.findall(r"\d+(?:[.,]\d+)*|\w+", text)


def matches(answer: str, right: str) -> bool:
    """Whether an answer has the figures and nearly all other words of the right one. A look at the
    text decides quickly and always the same way, but takes "New York City" for wrong where "NYC"
    is right, and the other way round it can't tell what an answer says about these words. So the
    published grades were given by reading (docs/evaluation.md)."""
    said, wanted = set(plain(answer)), [w for w in plain(right) if len(w) > 1 or w.isdigit()]
    if not wanted:
        return right.lower() in answer.lower()
    figures = [w for w in wanted if w[0].isdigit()]
    names = [w for w in wanted if not w[0].isdigit()]
    near = sum(any(w[:5] == s[:5] for s in said) for w in names)
    return all(f in said for f in figures) and near >= 0.7 * len(names)


def grade(answer: str, right: str) -> str:
    """ "right", "wrong" or "none", if it gives no answer."""
    if matches(answer, right):
        return "right"
    return "none" if not answer or NO_ANSWER.search(answer) else "wrong"


# ---------- The measurement ----------


async def measure(deps: Deps, results: Results, count: int, seed: int, ways: list[str]) -> None:
    results.about |= {"dataset": DATASET, "license": "MIT", "seed": seed}
    for n, item in enumerate(await questions(results.public, count, seed), 1):
        row = next((r for r in results.rows if r["row"] == item["row"]), None)
        if not row:
            row = {"row": item["row"], "topic": item["topic"], "question": item["problem"]}
            row |= {"right": item["answer"], "ways": {}}
            results.rows.append(row)
        for way in ways:
            if "answer" in row["ways"].get(way, {}):
                continue
            started = time.monotonic()
            with get_usage_metadata_callback() as usage:
                try:
                    done = await WAYS[way](copy(deps), item["problem"])
                    done["grade"] = grade(done["answer"], item["answer"])
                except Exception as error:
                    done = {"error": explain(error)}
            done["seconds"] = round(time.monotonic() - started, 1)
            done["tokens"] = sum(u["total_tokens"] for u in usage.usage_metadata.values())
            row["ways"][way] = done
            results.save()
            shown = done.get("answer", done.get("error", ""))[:150]
            print(f"{n:3} {way:7}{done['seconds']:6.0f} s  {done.get('grade', 'error'):6} {shown}")
        print(f"    right:              {item['answer'][:120]}", flush=True)


def summary(rows: list[dict]) -> str:
    lines = []
    for way in WAYS:
        done = [row["ways"][way] for row in rows if "answer" in row["ways"].get(way, {})]
        if not done:
            continue
        grades = [d["grade"] for d in done]
        seconds = sorted(d["seconds"] for d in done)
        lines.append(
            f"{way:7} right: {told(grades.count('right'), len(done))}, wrong: "
            f"{grades.count('wrong')}, no answer: {grades.count('none')}, "
            f"half of them within {seconds[len(seconds) // 2]:.0f} s"
        )
    return "\n".join(lines)
