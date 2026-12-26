"""Finds words in everything that the team has written: reports, quotes and answers.

A few dozen reports are about a megabyte of text, and looking through it takes less than a
millisecond, so this needs no index.
"""

import re
from collections.abc import Iterable

from .library import excerpt
from .verify import without_citations

MOST, EACH = 24, 2  # hits in all, and of one kind in one run


def parts(report: str) -> Iterable[tuple[int, str, str]]:
    """The paragraphs of a report, as (number of the heading above it, that heading, text)."""
    number, heading = -1, ""
    for block in re.split(r"\n\s*\n|\n(?=#)", report):
        if title := re.match(r"#+\s+(.*)", block):
            number, heading = number + 1, title[1].strip()
            block = block[title.end() :]
        if block.strip():
            yield number, heading, without_citations(re.sub(r"[*`#]", "", block))


def places(events: list[dict]) -> Iterable[dict]:
    """Every text of a run that somebody could look for, and where it is on its page."""
    reports = [e for e in events if e["type"] == "report"]
    if reports:
        for number, heading, text in parts(reports[-1]["report"]):
            yield {"kind": "report", "part": f"h{number}", "title": heading, "text": text}
        for source in reports[-1]["sources"]:
            for item in source["evidence"]:
                where = {"part": f"source-{source['n']}", "title": source["title"]}
                yield {"kind": "quote", **where, "text": item["quote"]}
    for n, answer in enumerate(e for e in events if e["type"] == "answer"):
        text = without_citations(answer["text"])
        yield {"kind": "answer", "part": f"answer-{n}", "title": answer["question"], "text": text}


def search(runs: Iterable[tuple[dict, list[dict]]], text: str) -> list[dict]:
    """The places that have all the words, the best first. A quote that several reports use is
    listed once. `runs` are the runs with their events, the newest first."""
    words = [word for word in text.lower().split() if word]
    if not words:
        return []
    hits: list[tuple[float, dict]] = []
    quotes: dict[str, dict] = {}
    for run, events in runs:
        question, taken = run["question"].lower(), {"report": 0, "quote": 0, "answer": 0}
        for place in places(events):
            title, body = place["title"].lower(), place["text"].lower()
            here = [word for word in words if word in body]
            if not here or not all(w in here or w in title or w in question for w in words):
                continue
            if place["kind"] == "quote" and (known := quotes.get(place["text"])):
                known["reports"] += run["id"] not in known["seen"]
                known["seen"].add(run["id"])
                continue
            if taken[place["kind"]] >= EACH:
                continue
            taken[place["kind"]] += 1
            score = sum(3 * (w in question) + 2 * (w in title) + (w in body) for w in words)
            hit = {
                "run": run["id"],
                "question": run["question"],
                "created": run["created"],
                **place,
                "text": excerpt(place["text"], words),
            }
            if place["kind"] == "quote":
                hit |= {"reports": 1, "seen": {run["id"]}}
                quotes[place["text"]] = hit
            hits.append((score, hit))
    hits.sort(key=lambda hit: -hit[0])  # it keeps the newest first among equals
    return [{k: v for k, v in hit.items() if k != "seen"} for _, hit in hits[:MOST]]
