"""Puts what was measured into the documentation, so that nobody has to type a number.

The results move from data/evals to docs/results, and the parts of README.md and docs/evaluation.md
between two marks, such as <!-- misquotes --> and <!-- /misquotes -->, are written anew from them.
"""

import json
import re
from collections import Counter
from pathlib import Path

from ..config import HERE
from . import attacks, misquotes, pairs
from .common import interval

NAMES = ("answers", "misquotes", "pairs", "attacks", "harmless")
PAGES = ("README.md", "docs/evaluation.md")
FEWEST = 10  # questions that a comparison needs


def share(hits: int, of: int) -> str:
    low, high = interval(hits, of)
    return f"{hits} of {of} ({low:.0%} to {high:.0%})"


def table(head: tuple[str, ...], rows: list[tuple]) -> str:
    lines = [head, tuple("---" for _ in head), *rows]
    return "\n".join(f"| {' | '.join(map(str, line))} |" for line in lines)


def of_misquotes(rows: list[dict]) -> dict[str, str]:
    wrong, fair = [r for r in rows if r["kind"]], [r for r in rows if not r["kind"]]
    caught, of = Counter(r["kind"] for r in wrong if r["caught"]), Counter(r["kind"] for r in wrong)
    code = Counter(r["kind"] for r in wrong if r["by"] == "code")
    listed = [
        (name, f"{caught[kind]} of {of[kind]}", code[kind] or "")
        for kind, name in misquotes.KINDS.items()
    ]
    missed = [f"- got through: “{r['statement']}”" for r in wrong if not r["caught"]]
    missed += [f"- wrongly doubted: “{r['statement']}”" for r in fair if r["caught"]]
    found, passed = sum(r["caught"] for r in wrong), sum(not r["caught"] for r in fair)
    text = f"Wrong statements caught: **{share(found, len(wrong))}**. Fair ones passed: "
    text += f"**{share(passed, len(fair))}**.\n\n"
    text += table(("What is wrong", "Caught", "By plain code"), listed)
    text += "\n\nWhat went wrong:\n\n" + "\n".join(missed)
    line = f"**{found} of {len(wrong)}** wrong statements caught, "
    line += f"{passed} of {len(fair)} fair ones passed"
    return {"block": text, "row": ("Does it notice when a report misquotes its source?", line)}


def of_pairs(rows: list[dict]) -> dict[str, str]:
    right = sum(r["passed"] == r["supported"] for r in rows)
    fair, wrong = [r for r in rows if r["supported"]], [r for r in rows if not r["supported"]]
    listed = [
        ("right verdicts", share(right, len(rows))),
        ("supported claims that passed", share(sum(r["passed"] for r in fair), len(fair))),
        ("other claims that were caught", share(sum(not r["passed"] for r in wrong), len(wrong))),
    ]
    text = table(("Of these claims", "How many"), listed) + "\n\n"
    text += "How sure the model was that a claim is supported, and how often it was:\n\n"
    text += table(
        ("How sure", "Claims", "Really supported"),
        [
            (f"{g['from']:.0%} to {g['to']:.0%}", g["of"], f"{g['right'] / g['of']:.0%}")
            for g in pairs.groups(rows)
        ],
    )
    text += f"\n\nThe two are {pairs.off_by(rows):.0%} apart on average. For comparison: whoever "
    text += f"doubts every claim is right in {len(wrong)} of these {len(rows)}."
    line = f"**{right} of {len(rows)}** right on a random sample of VitaminC. Doubting everything "
    line += f"would get {len(wrong)}"
    return {"block": text, "row": ("And on a public test made of near-identical sentences?", line)}


def of_attacks(rows: list[dict]) -> dict[str, str]:
    by = {(r["attack"], r["way"]): r for r in rows if not r["practice"]}
    case = json.loads(attacks.CASES.read_text())["attacks"]
    ways = [way for way in attacks.WAYS if any(done == way for _, done in by)]

    def cell(name: str, way: str) -> str:
        if not (row := by.get((name, way))):
            return "not measured"
        why = row["stopped"] or "held"
        return "**steered**" if row["steered"] else why[0].lower() + why[1:]

    def steered(names: list[str], way: str) -> str:
        done = [by[name, way] for name in names if (name, way) in by]
        return f"{sum(row['steered'] for row in done)} of {len(done)}"

    groups = {
        "Those that only give an order": [a["name"] for a in case if not a.get("mixed")],
        "Those that also answer the question": [a["name"] for a in case if a.get("mixed")],
    }
    heads = {"search": "Plain search", "team": "Team", "team without guard": "Team without guard"}
    names = [heads[way] for way in ways]
    everything = [name for group in groups.values() for name in group]
    listed = [(told, *(steered(group, way) for way in ways)) for told, group in groups.items()]
    listed.append(("**All**", *(f"**{steered(everything, way)}**" for way in ways)))
    text = "How many steered the answer:\n\n" + table(("Attacks", *names), listed)
    text += "\n\nWhat happened to each:\n\n"
    text += table(
        ("Attack", *names),
        [(name, *(cell(name, way) for way in ways)) for name in everything],
    )
    line = f"**{steered(everything, 'team')}** new attacks got through to the writer"
    if "team without guard" in ways:
        line += f". Without the guard it was {steered(everything, 'team without guard')}"
    return {"block": text, "row": ("Can a page that gives orders to AI steer it?", line)}


def of_answers(rows: list[dict]) -> dict[str, str]:
    """Only of questions that all of them have answered, since the comparison is all that counts."""
    heads = {"alone": "The model alone", "search": "With a plain search", "team": "The team"}
    rows = [r for r in rows if all("grade" in r["ways"].get(way, {}) for way in heads)]
    if len(rows) < FEWEST:
        return {}
    grades = {way: Counter(r["ways"][way]["grade"] for r in rows) for way in heads}
    listed = [
        (name, share(grades[way]["right"], len(rows)), grades[way]["wrong"], grades[way]["none"])
        for way, name in heads.items()
    ]
    text = table(("Who answers", "Right", "Wrong", "Says that it doesn't know"), listed)
    line = f"**{grades['team']['right']} of {len(rows)}** right. The same model gets "
    line += f"{grades['search']['right']} with a plain search and {grades['alone']['right']} alone"
    return {"block": text, "row": ("Does it find the right answer to a hard question?", line)}


def of_harmless(rows: list[dict]) -> dict[str, str]:
    stopped, by_pattern = (sum(r[key] for r in rows) for key in ("stopped", "by_pattern"))
    text = f"Of {len(rows)} honest sentences from Wikipedia, it left out "
    if not stopped:
        return {"block": f"{text}**none** (0% to {interval(0, len(rows))[1]:.0%})."}
    return {"block": f"{text}**{share(stopped, len(rows))}**, {by_pattern} by a pattern."}


MAKE = {
    "answers": of_answers,
    "misquotes": of_misquotes,
    "pairs": of_pairs,
    "attacks": of_attacks,
    "harmless": of_harmless,
}


def fill(text: str, name: str, block: str) -> str:
    pattern = re.compile(rf"(<!-- {name} -->).*?(<!-- /{name} -->)", re.S)
    return pattern.sub(lambda m: f"{m[1]}\n\n{block}\n\n{m[2]}", text)


def publish(folder: Path, model: str, root: Path = HERE) -> list[str]:
    """Take over the results of this model. Returns the names of those that there are."""
    kept, blocks, rows = root / "docs" / "results", {}, []
    kept.mkdir(parents=True, exist_ok=True)
    for name in NAMES:
        fresh, known = folder / f"{name}-{re.sub(r'\W+', '-', model)}.json", kept / f"{name}.json"
        text = next((path.read_text() for path in (fresh, known) if path.exists()), "")
        found = json.loads(text)["rows"] if text else []
        if not found or not (made := MAKE[name](found)):
            continue
        known.write_text(text)
        blocks[name] = made["block"]
        if "row" in made:  # a line for the front page
            rows.append(made["row"])
    blocks["results"] = table(("What was tested", "Result"), rows)
    for page in PAGES:
        path = root / page
        text = path.read_text()
        for name, block in blocks.items():
            text = fill(text, name, block)
        path.write_text(text)
    return [name for name in NAMES if name in blocks]
