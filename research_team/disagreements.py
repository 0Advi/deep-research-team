"""Findings that contradict each other.

A model finds and judges them (`compare` and `settle` in graph.py). The code here keeps only what
makes sense of its replies, and notices when a report hides one side.
"""

import re

from .library import STOPWORDS
from .sources import original
from .verify import words

MOST = 3  # new ones, and researchers sent out for them, per round
RULINGS = {
    "first": "Source {0} is better supported",
    "second": "Source {1} is better supported",
    "both": "Both can be right",
    "unclear": "The evidence does not settle it",
    "": "This was not judged",
}


def subject(text: str) -> set[str]:
    return set(words(text)) - STOPWORDS


def new_disagreements(pairs: list[dict], sources: list[dict], known: list[dict]) -> list[dict]:
    """Keep the pairs that set one source against another, one for any two sources."""
    owner = {e["id"]: s for s in sources for e in s["evidence"]}
    claims = {e["id"]: subject(e["claim"]) for s in sources for e in s["evidence"]}
    taken = {
        frozenset(owner[i]["n"] for i in (d["first"], d["second"]) if i in owner) for d in known
    }
    kept = []
    for pair in pairs:
        # Small models like to decorate an id: "[1-2]" or "finding 1-2".
        one, other = (re.search(r"\d+-\d+|$", pair[key])[0] for key in ("first_id", "second_id"))
        if pair["verdict"] != "contradiction" or one not in owner or other not in owner:
            continue
        both = frozenset((owner[one]["n"], owner[other]["n"]))
        copies = original(owner[one]) == original(owner[other])
        if copies or both in taken or len(claims[one] & claims[other]) < 2:
            continue  # with hardly a word in common, they can't be about the same thing
        taken.add(both)
        about = pair["about"].strip().rstrip(".")[:200] or "the same point"
        kept.append(
            {
                "first": one,
                "second": other,
                "about": about,
                "question": pair["question"].strip() or f"Who is right about {about}?",
                "question_id": "",
                "basis": [],
                "verdict": "",
                "reason": "",
            }
        )
    return kept[:MOST]


def current(disagreements: list[dict], findings: list[dict]) -> list[dict]:
    """Those between findings that are still used. A ruling no longer counts if evidence that it
    rests on has been left out since."""
    used = {f["id"] for f in findings}
    return [
        d if used.issuperset(d["basis"]) else d | {"verdict": "", "reason": ""}
        for d in disagreements
        if d["first"] in used and d["second"] in used
    ]


def without_research(case: dict) -> dict:
    """The same case, for a run that lacks the question it was researched with. That question's id
    is free again there, so nothing may point at it."""
    alone = {} if case["basis"] else {"verdict": case["verdict"], "reason": case["reason"]}
    return case | {"question_id": "", "basis": [], "verdict": "", "reason": ""} | alone


def listed(disagreements: list[dict], findings: list[dict], sources: list[dict]) -> list[dict]:
    """The disagreements with both sides in full, for events and reports. `sources` are the ones
    of the report, if there is one yet: they give each side the number it is cited by."""
    by_id = {f["id"]: f for f in findings}
    number = {e["id"]: s["n"] for s in sources for e in s["evidence"]}
    items = []
    for d in disagreements:
        sides = [
            {
                k: by_id[i].get(k, "")
                for k in ("id", "claim", "quote", "url", "title", "kind", "date")
            }
            | {"n": number.get(i)}
            for i in (d["first"], d["second"])
        ]
        keys = ("id", "about", "question_id", "basis", "verdict", "reason")
        items.append({k: d[k] for k in keys} | {"sides": sides})
    return items


def ruling(item: dict) -> str:
    """The verdict and its reason, for a reader who knows the sources by their numbers."""
    verdict = RULINGS[item["verdict"]].format(*(side["n"] for side in item["sides"]))
    return f"{verdict}. {item['reason']}".strip()


def hidden_side(statement: dict, cited: set[int], items: list[dict]) -> str | None:
    """A reason if a statement repeats one side, that side isn't the better supported one, and the
    report never cites the other. `cited` are all the numbers that the report cites."""
    said = subject(statement["text"])
    for item in items:
        one, other = item["sides"]
        for side, opposite, wins in ((one, other, "first"), (other, one, "second")):
            claim = subject(side["claim"])
            if (
                item["verdict"] not in (wins, "both")
                and side["n"] in statement["cited"]
                and opposite["n"] not in cited
                and len(said & claim) >= len(claim) / 2
            ):
                return f"Source {opposite['n']} disagrees about {item['about']}"
    return None
