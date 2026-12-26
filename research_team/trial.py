"""Tries out whether a model can do the team's work, before a whole report depends on it.

One small task with a known result shows the three things that a report needs: that the model
searches with the tools it is given, that its replies fit a form, and that it copies quotes word for
word. Of a small model on this computer, the team needs less (legwork.py): words to search with, on
a form, and a yes or no to single sentences.
"""

import time
from datetime import UTC, datetime

from langchain_core.callbacks import get_usage_metadata_callback
from langchain_core.messages import HumanMessage, SystemMessage

from . import prompts
from .errors import ModelOutputError
from .llm import LLM
from .researcher import TOOLS
from .schemas import Extraction, searches
from .verify import quote_in_text

QUESTION = "How much money do heat pumps save in cold climates?"
PAGES = {
    "E1": {
        "title": "Heat pumps in 77 northern homes",
        "url": "https://field-study.example/results",
        "text": "Published: 2025-03-04\nWe followed 77 homes in the far north for one winter. "
        "Homes that had been heated with electric radiators before cut their heating bills by 24 "
        "percent on average. Homes that had used natural gas saved nothing, and one in five of "
        "them paid more than in the year before.\nAt minus 15 degrees the pumps delivered two "
        "thirds of the heat that they were rated for. Backup heaters ran on nine days.",
    },
    "E2": {
        "title": "Ten ideas for a cosy living room",
        "url": "https://home-magazine.example/cosy",
        "text": "Warm colours, thick curtains and a few candles make a room feel warmer without "
        "touching the thermostat. Rugs help on tiled floors. Our readers like wool best.",
    },
}


SENTENCES = {  # does it answer the question?
    "Homes that had been heated with electric radiators before cut their heating bills by 24 "
    "percent on average.": True,
    "Homes that had used natural gas saved nothing, and one in five of them paid more than in the "
    "year before.": True,
    "Warm colours, thick curtains and a few candles make a room feel warmer without touching the "
    "thermostat.": False,
    "This page is about heat pumps and tells you what our readers like best.": False,
}


async def try_out(llm: LLM) -> dict:
    """What the model can do, and how fast. Raises whatever keeps it from answering at all."""
    if llm.judges:
        return await _judges(llm)
    started = time.monotonic()
    with get_usage_metadata_callback() as usage:
        tools, pace = await _searches(llm)
        quotes = await _copies(llm)
    seconds = time.monotonic() - started
    written = sum(u["output_tokens"] for u in usage.usage_metadata.values())
    pace = pace or (written / seconds if written else 0)
    return {
        "tools": tools,
        "forms": quotes is not None,
        "quotes": quotes or [0, 0],
        "good": tools and bool(quotes) and quotes[0] > 0,
        "seconds": round(seconds),
        "speed": round(pace, 1),  # tokens a second, or 0 if it is not known
        "at": datetime.now(UTC).isoformat(),
    }


async def _judges(llm: LLM) -> dict:
    """The same for a small model: whether it finds words to search with, and how many sentences it
    judges right."""
    started, words = time.monotonic(), None
    with get_usage_metadata_callback() as usage:
        try:
            reply = await llm.decide(
                searches(["web"]),
                prompts.system(prompts.SEARCHES),
                f"Question: {QUESTION}",
                {"question": QUESTION},
            )
            words = [search["words"] for search in reply["searches"] if search["words"].strip()]
        except ModelOutputError:
            pass
    written = sum(u["output_tokens"] for u in usage.usage_metadata.values())
    pace = written / max(time.monotonic() - started, 0.001)
    asks = [prompts.sentence(QUESTION, sentence) for sentence in SENTENCES]
    odds = await llm.odds(prompts.system(prompts.JUDGE), asks)
    pairs = zip(odds, SENTENCES.values(), strict=True)
    right = sum((chances.get("yes", 0) >= 0.5) == true for chances, true in pairs if chances)
    return {
        "tools": bool(words),
        "forms": words is not None,
        "judged": [right, len(SENTENCES)],
        "good": bool(words) and right >= len(SENTENCES) - 1,
        "seconds": round(time.monotonic() - started),
        "speed": round(pace, 1),
        "at": datetime.now(UTC).isoformat(),
    }


async def _searches(llm: LLM) -> tuple[bool, float]:
    """Whether it searched, and how many tokens a second Ollama says that it wrote."""
    messages = [
        SystemMessage(prompts.system(prompts.RESEARCH, max_steps=2)),
        HumanMessage(
            f"Overall question: {QUESTION}\n\nYour sub-question: {QUESTION}\n"
            "Why it matters: Covers the question directly"
        ),
    ]
    try:
        reply = await llm.act(messages, TOOLS, {"question": QUESTION})
    except ModelOutputError:
        return False, 0
    known = {tool.name for tool in TOOLS} - {"read_page"}
    searched = any(
        call["name"] in known and str(call["args"].get("query", "")).strip()
        for call in reply.tool_calls
    )
    meta = reply.response_metadata
    nanoseconds = meta.get("eval_duration") or 0
    return searched, meta.get("eval_count", 0) * 1e9 / nanoseconds if nanoseconds else 0


async def _copies(llm: LLM) -> list[int] | None:
    """How many of its quotes are real, and how many it gave. None if they did not fit the form."""
    blocks = [prompts.source_block(i, p["title"], p["url"], p["text"]) for i, p in PAGES.items()]
    try:
        result = await llm.decide(
            Extraction,
            prompts.system(prompts.EXTRACT),
            f"Overall question: {QUESTION}\nSub-question: {QUESTION}\n\n" + "\n\n".join(blocks),
            {"question": QUESTION, "evidence": PAGES},
        )
    except ModelOutputError:
        return None
    findings = result["findings"]
    real = [
        f
        for f in findings
        if f["source"] in PAGES and quote_in_text(f["quote"], PAGES[f["source"]]["text"])
    ]
    return [len(real), len(findings)]
