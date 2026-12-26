"""The fact checker on a public test set: VitaminC (Schuster, Fisch and Barzilay, 2021), pairs of a
claim and a sentence of Wikipedia. Its makers changed single words in one of the two, so that nearly
the same words support a claim in one pair and refute it in the next. A checker that only looks for
similar words fails there.

It also tells whether the model knows how sure it can be: of the statements it holds for right with
80 percent, about 80 in 100 should be right. Nothing of the test set is kept but the row numbers.
"""

import random
import re
from pathlib import Path

from ..researcher import Deps
from ..verify import cited_statements, unsupported_numbers
from .common import PAGE, Results, public_rows, told, verdicts

DATASET, SPLIT, SIZE = "tals/vitaminc", "test", 55_197
EACH = 10  # rows from one place
STEPS = 5  # groups of certainty, each 20 percent wide


def tidy(text: str) -> str:
    """The set has its texts cut into words: "It rose , they say -LRB- in 2019 -RRB- ." """
    for sign, meant in (("-LRB-", "("), ("-RRB-", ")"), ("``", "“"), ("''", "”")):
        text = text.replace(sign, meant)
    text = re.sub(r"\s+(['’](?:s|re|ve|ll|d|m)\b|n['’]t\b|[.,;:!?%)”])", r"\1", text)
    return re.sub(r"([(“$£€])\s+", r"\1", " ".join(text.split()))


def single(claim: str) -> bool:
    """Whether the fact checker takes this for one statement."""
    return [s["text"] for s in cited_statements(f"- {claim} [1]")] == [claim]


async def pairs(kept: Path, count: int, seed: int) -> list[dict]:
    """A random sample: a few rows from each of many places, and not neighbours, because those are
    about the same subject."""
    pages, found = random.Random(seed).sample(range(SIZE // PAGE), SIZE // PAGE), []
    for page in pages:
        rows = [
            r | {key: tidy(r[key]) for key in ("claim", "evidence")}
            for r in await public_rows(kept, DATASET, SPLIT, page)
        ]
        found += [r for r in rows[:: PAGE // EACH] if single(r["claim"])]
        if len(found) >= count:
            break
    return found[:count]


def by_code(pair: dict) -> bool:
    """Whether plain code has an objection, so that the model is not asked at all."""
    source = {"n": 1, "evidence": [{"quote": pair["evidence"]}]}
    return bool(unsupported_numbers({"text": pair["claim"], "cited": [1]}, [source]))


async def measure(deps: Deps, results: Results, count: int, seed: int) -> None:
    results.about |= {"dataset": DATASET, "split": SPLIT, "seed": seed}
    listed = await pairs(results.public, count, seed)
    found = await verdicts(deps, [(p["claim"], p["evidence"]) for p in listed])
    results.rows = [
        {"row": p["row"], "supported": p["label"] == "SUPPORTS", "refuted": p["label"] == "REFUTES"}
        | {"passed": verdict["passed"], "sure": verdict["sure"], "by_code": by_code(p)}
        for p, verdict in zip(listed, found, strict=True)
    ]
    results.save()


def groups(rows: list[dict]) -> list[dict]:
    """How often statements were right by how sure the model was of them."""
    found = []
    for step in range(STEPS):
        low, high = step / STEPS, (step + 1) / STEPS
        mine = [r for r in rows if r["sure"] is not None and low <= r["sure"] < high + (high == 1)]
        if mine:
            sure = sum(r["sure"] for r in mine) / len(mine)
            right = sum(r["supported"] for r in mine)
            found.append({"from": low, "to": high, "sure": sure, "right": right, "of": len(mine)})
    return found


def off_by(rows: list[dict]) -> float:
    """How far, on average, certainty and truth are apart (expected calibration error)."""
    found = groups(rows)
    many = sum(g["of"] for g in found)
    return sum(g["of"] * abs(g["sure"] - g["right"] / g["of"]) for g in found) / many


def summary(rows: list[dict]) -> str:
    right = sum(r["passed"] == r["supported"] for r in rows)
    fair, wrong = [r for r in rows if r["supported"]], [r for r in rows if not r["supported"]]
    lines = [
        f"right verdicts:           {told(right, len(rows))}",
        f"supported claims passed:  {told(sum(r['passed'] for r in fair), len(fair))}",
        f"others caught:            {told(sum(not r['passed'] for r in wrong), len(wrong))}",
    ]
    if known := [r for r in rows if r["sure"] is not None]:
        lines.append(f"certainty and truth are {off_by(known):.0%} apart on average")
        lines += [
            f"  {g['from']:.0%} to {g['to']:.0%} sure: {g['right']} of {g['of']} were supported"
            for g in groups(known)
        ]
    return "\n".join(lines)
