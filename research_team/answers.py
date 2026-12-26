"""Answering a question about a finished report: from the pages behind it, and not only from the few
quotes that the report needed."""

import asyncio

from . import prompts
from .graph import PASSES
from .legwork import SURE
from .llm import LLM
from .passages import best_passages
from .sources import kind
from .verify import around, cited_statements, unsupported_numbers

LOOKED_AT, ADDED = 12, 6  # passages of the pages that are looked at, and that an answer may use


async def more_evidence(
    llm: LLM, question: str, overall: str, sources: list[dict], pages: dict[str, dict]
) -> tuple[list[dict], list[dict]]:
    """What the pages say to the question beyond the quotes that the report has: its sources with
    that added, and the same as findings. `pages` are those that the team has read for it."""
    known = {e["quote"] for source in sources for e in source["evidence"]}
    texts = {url: page["text"] for url, page in pages.items()}
    passages = await asyncio.to_thread(
        best_passages, texts, question, overall, most=LOOKED_AT, known=known
    )
    if passages and llm.judges:
        asks = [prompts.sentence(question, passage.text) for passage in passages]
        odds = await llm.odds(prompts.system(prompts.JUDGE), asks)
        rated = zip(passages, odds, strict=True)
        passages = [passage for passage, chance in rated if chance.get("yes", 0) >= SURE]
    # A source keeps its number, and one that nobody has used so far gets the next.
    numbered = {s["url"]: s | {"evidence": [*s["evidence"]]} for s in sources}
    findings = []
    for n, passage in enumerate(passages[:ADDED], 1):
        url, page = passage.source, pages[passage.source]
        if url not in numbered:
            about = {
                key: page.get(key, "") for key in ("title", "date", "copy", "study", "authors")
            }
            highest = max((s["n"] for s in numbered.values()), default=0)
            numbered[url] = {"n": highest + 1, "url": url, "kind": kind(url), "evidence": []}
            numbered[url] |= about | {"link": "", "read_at": page["read_at"][:10]}
            numbered[url] |= {"same_as": None, "why": ""}
        before, after = await asyncio.to_thread(around, passage.text, page["text"])
        found = {"id": f"more-{n}", "claim": passage.text, "quote": passage.text}
        added = found | {"before": before, "after": after, "preview": False}
        numbered[url]["evidence"].insert(0, added)  # the reader wants to see this one first
        findings.append(found | {"url": url, "title": page["title"], "confidence": "medium"})
    return list(numbered.values()), findings


async def unproven(llm: LLM, text: str, sources: list[dict], question: str) -> list[dict]:
    """The statements of an answer that their sources may not support."""
    statements, doubts, rest = cited_statements(text), {}, []
    for i, statement in enumerate(statements):
        if reason := unsupported_numbers(statement, sources, question):
            doubts[i] = reason
        else:
            rest.append(i)
    if rest and llm.judges:
        evidence = {source["n"]: source for source in sources}
        asks = [prompts.support(statements[i], evidence) for i in rest]
        odds = await llm.odds(prompts.system(prompts.SUPPORTED), asks)
        for i, chance in zip(rest, odds, strict=True):
            if chance.get("yes", 0) < PASSES:
                doubts[i] = prompts.UNSURE
    return [{"statement": statements[i]["text"], "reason": doubts[i]} for i in sorted(doubts)]
