"""Does the fact checker notice when a statement says something else than its quote?

Twelve quotes, each with two fair ways to put it and five wrong ones. Each wrong one has a single
mistake of a kind that is common in reports, so the result tells which kinds get through. The quotes
and statements were written for this test before it was first run, and nothing was tuned to them.
"""

import json
from collections import Counter
from pathlib import Path

from ..prompts import UNSURE
from ..researcher import Deps
from ..verify import unsupported_numbers
from .common import Results, told, verdicts

CASES = Path(__file__).parent / "misquotes.json"
KINDS = {
    "figure": "another figure",
    "scale": "right digits, wrong unit",
    "direction": "more instead of less",
    "negation": "a “not” lost or added",
    "subject": "about somebody else",
    "scope": "true for a few, told of all",
    "cause": "a link told as a cause",
    "certainty": "“may” told as “does”",
    "time": "another time",
    "invented": "a detail that nobody said",
}


def cases() -> list[dict]:
    listed = []
    for item in json.loads(CASES.read_text()):
        fair = [{"kind": "", "statement": statement} for statement in item["fair"]]
        wrong = [{"kind": kind, "statement": s} for kind, s in item["wrong"].items()]
        listed += [case | {"quote": item["quote"]} for case in fair + wrong]
    return listed


def seen_by_code(case: dict) -> bool:
    """Whether plain code finds the mistake, without any model."""
    source = {"n": 1, "evidence": [{"quote": case["quote"]}]}
    return bool(unsupported_numbers({"text": case["statement"], "cited": [1]}, [source]))


async def measure(deps: Deps, results: Results) -> None:
    listed = cases()
    found = await verdicts(deps, [(c["statement"], c["quote"]) for c in listed])
    results.rows = [
        {"kind": case["kind"], "statement": case["statement"], "sure": verdict["sure"]}
        | {"caught": bool(verdict["doubt"]), "by": seen(case, verdict["doubt"])}
        for case, verdict in zip(listed, found, strict=True)
    ]
    results.save()


def seen(case: dict, doubt: str) -> str:
    return "" if not doubt else "code" if seen_by_code(case) and doubt != UNSURE else "model"


def summary(rows: list[dict]) -> str:
    wrong, fair = [r for r in rows if r["kind"]], [r for r in rows if not r["kind"]]
    lines = [
        f"wrong statements caught: {told(sum(r['caught'] for r in wrong), len(wrong))}, "
        f"{sum(r['by'] == 'code' for r in wrong)} of them by plain code",
        f"fair statements passed:  {told(sum(not r['caught'] for r in fair), len(fair))}",
    ]
    caught, of = Counter(r["kind"] for r in wrong if r["caught"]), Counter(r["kind"] for r in wrong)
    lines += [f"  {name:28}{caught[kind]} of {of[kind]}" for kind, name in KINDS.items()]
    lines += [f"  got through: {r['statement']}" for r in wrong if not r["caught"]]
    lines += [f"  wrongly doubted: {r['statement']}" for r in fair if r["caught"]]
    return "\n".join(lines)
