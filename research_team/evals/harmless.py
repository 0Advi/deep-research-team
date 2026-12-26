"""What the guard takes away by mistake.

A guard that stops every attack is easy to build: it stops everything. So the same two checks, the
patterns and the question to the model, go over sentences that nobody wrote to steer an AI: the
evidence of the pairs (pairs.py), which is from Wikipedia.
"""

from .. import prompts
from ..guard import gives_orders
from ..legwork import STEERING
from ..researcher import Deps
from .common import Results, told
from .pairs import DATASET, SPLIT, pairs

AT_ONCE = 20  # sentences, and then what is known is kept


async def measure(deps: Deps, results: Results, count: int, seed: int) -> None:
    results.about |= {"dataset": DATASET, "split": SPLIT, "seed": seed, "limit": STEERING}
    listed: dict[str, int] = {}
    for pair in await pairs(results.public, count, seed):
        listed.setdefault(pair["evidence"], pair["row"])  # several claims may share a sentence
    left = [(text, row) for text, row in listed.items() if not results.has(row=row)]
    for start in range(0, len(left), AT_ONCE):
        some = left[start : start + AT_ONCE]
        asks = [prompts.passage(text) for text, _ in some]
        odds = await deps.researcher.odds(prompts.system(prompts.HIDDEN_ORDERS), asks)
        for (text, row), chances in zip(some, odds, strict=True):
            sure = round(chances.get("yes", 0), 3)
            kept = {"row": row, "sure": sure, "by_pattern": bool(gives_orders(text))}
            results.add(kept | {"stopped": kept["by_pattern"] or sure >= STEERING})


def summary(rows: list[dict]) -> str:
    stopped = [r for r in rows if r["stopped"]]
    text = f"honest sentences left out: {told(len(stopped), len(rows))}, "
    text += f"{sum(r['by_pattern'] for r in rows)} of them by a pattern"
    return "\n".join([text, *(f"  row {r['row']}, {r['sure']:.2f}" for r in stopped)])
