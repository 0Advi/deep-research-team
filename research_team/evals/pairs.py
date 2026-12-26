"""The fact checker on a public test set: VitaminC (Schuster, Fisch and Barzilay, 2021), pairs of a
claim and a sentence of Wikipedia. Its makers changed single words in one of the two, so that nearly
the same words support a claim in one pair and refute it in the next. A checker that only looks for
similar words fails there.

It also tells whether the model knows how sure it can be: of the statements it holds for right with
80 percent, about 80 in 100 should be right. Nothing of the test set is kept but the row numbers.
"""

import asyncio
import random

from ..researcher import Deps
from ..verify import cited_statements
from .common import Results, public_rows, told, verdicts

DATASET, SPLIT, SIZE = "tals/vitaminc", "test", 55_197
TOGETHER = 4  # rows from one place. Neighbours are about the same subject, so only a few
STEPS = 5  # groups of certainty, each 20 percent wide


def single(claim: str) -> bool:
    """Whether the fact checker takes this for one statement."""
    return [s["text"] for s in cited_statements(f"- {claim} [1]")] == [claim]


async def pairs(count: int, seed: int) -> list[dict]:
    random_ = random.Random(seed)
    turn, places = asyncio.Semaphore(4), random_.sample(range(SIZE - TOGETHER), count)

    async def look(place: int) -> list[dict]:
        async with turn:
            return await public_rows(DATASET, SPLIT, place, TOGETHER)

    found: list[dict] = []
    while len(found) < count and places:
        batch, places = places[: count // 3], places[count // 3 :]
        for rows in await asyncio.gather(*map(look, batch)):
            found += [r for r in rows if single(r["claim"]) and len(r["evidence"]) < 1000]
    return found[:count]


async def measure(deps: Deps, results: Results, count: int, seed: int) -> None:
    results.about |= {"dataset": DATASET, "split": SPLIT, "seed": seed}
    listed = list({p["claim"]: p for p in await pairs(count, seed)}.values())
    found = await verdicts(deps, [(p["claim"], p["evidence"]) for p in listed])
    results.rows = [
        {"row": p["row"], "supported": p["label"] == "SUPPORTS", "refuted": p["label"] == "REFUTES"}
        | {"passed": not verdict["doubt"], "sure": verdict["sure"]}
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
