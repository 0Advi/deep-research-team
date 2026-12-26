"""Works out a new version of a run from the research that the run already paid for.

The new version gets a thread of its own, seeded with part of the old thread's state. So the old run
stays as it is, and either one can be continued or deleted without the other.
"""

from langgraph.types import Send

from .choices import LEFT_OUT, Choice, apply_choices, leaves_out, sources_to_avoid, usable
from .disagreements import current, listed, without_research
from .graph import fan_out, numbered

MOST_ADDED = 8


def plain(question: str) -> str:
    return " ".join(question.lower().split())


def carry_over(
    state: dict, plan: list[str] | None, choices: dict[str, Choice]
) -> tuple[dict, list[dict], bool]:
    """Return the state to start from, the questions that still need a researcher, and whether
    questions or evidence are gone, so that the reviewer has to look at the rest again.

    `plan` lists every question of the new version; None means the same ones. Raises ValueError,
    with a message for the user, if there would be nothing to reuse or nothing to write from.
    """
    old, before = state["plan"], state.get("rejected", {})
    chosen = apply_choices(state["findings"], before, state.get("pinned", []), choices)
    wanted = {plain(q): q for q in (plan or [q["question"] for q in old])}
    done = {i for i, error in state.get("failures", {}).items() if not error}
    known = [q for q in old if plain(q["question"]) in wanted]
    for q in known:
        wanted.pop(plain(q["question"]), None)
    kept = [q for q in known if q["id"] in done]
    added = [q for q in known if q["id"] not in done]  # it failed or was cut off, so do it again
    added += numbered([{"question": q, "why": "Added by the user"} for q in wanted.values()], old)
    findings = [f for f in state["findings"] if f["question_id"] in {q["id"] for q in kept}]
    ids, urls = {f["id"] for f in findings}, {f["url"] for f in findings}
    rejected = {i: reason for i, reason in chosen["rejected"].items() if i in ids}
    fewer = len(known) < len(old) or leaves_out(findings, before, rejected)
    if fewer:
        # What the reviewer set aside may have repeated something that is gone, and counts again.
        rejected = {i: reason for i, reason in rejected.items() if reason in (None, LEFT_OUT)}
    if not findings:
        raise ValueError("None of the research would be reused. Start a new run instead.")
    if len(added) > MOST_ADDED:
        raise ValueError(f"Add at most {MOST_ADDED} questions at a time.")
    if not added and not usable(findings, rejected):
        raise ValueError("Keep at least one piece of evidence, or add a question.")
    seed = {
        "question": state["question"],
        "auto_approve": True,
        "plan": [*kept, *added],
        "round": 2 if added else 1,  # what is reused counts as the first round
        "fixed_plan": True,
        "look": state.get("look") or {},
        "revisions": 0,
        "findings": findings,
        "prints": {url: p for url, p in state.get("prints", {}).items() if url in urls},
        "failures": {q["id"]: "" for q in kept},
        "rejected": rejected,
        "pinned": [i for i in chosen["pinned"] if i in ids],
        "stances": {i: said for i, said in state.get("stances", {}).items() if i in ids},
        "avoid": sources_to_avoid(state["findings"], chosen["rejected"], state.get("avoid", [])),
        "disagreements": [
            d if d["question_id"] in {q["id"] for q in known} else without_research(d)
            for d in state.get("disagreements", [])
            if {d["first"], d["second"]} <= ids
        ],
    }
    if "assessment" in state:  # otherwise the run was cut off before its first review
        # The old review may be about what is no longer there.
        seed["assessment"] = "" if fewer else state["assessment"]
        seed["gaps"] = [] if fewer else state.get("gaps", [])
    return seed, added, fewer


def first_step(
    seed: dict,
    added: list[dict],
    reviewed: bool,
    choose_evidence: bool = False,
    settle_disagreements: bool = False,
) -> str | list[Send]:
    """Where the new version starts. `reviewed`: the reviewer has judged exactly what is reused."""
    if added:
        return fan_out(seed, added)
    if not reviewed:
        return "review"
    if settle_disagreements:
        return "compare"
    return "choose" if choose_evidence else "weigh"


def history(
    parent: str, seed: dict, added: list[dict], notes: dict[str, str], reviewed: bool
) -> list[dict]:
    """The events that show what is reused, as if the new version had found it itself.

    `notes` has the remark, if any, that came with the findings of each question. For `reviewed`,
    see `first_step`.
    """
    kept = [q for q in seed["plan"] if q not in added]
    rejected, pinned = seed["rejected"], seed["pinned"]
    events = [
        {
            "type": "branch",
            "branch_of": parent,
            "reused": [q["id"] for q in kept],
            "added": [q["id"] for q in added],
            "rejected": rejected,
        },
        {"type": "round", "round": 1, "questions": kept},
    ]
    for q in kept:
        found = [f for f in seed["findings"] if f["question_id"] == q["id"]]
        note = notes.get(q["id"], "")
        events.append({"type": "findings", "id": q["id"], "findings": found, "note": note})
    if reviewed:  # otherwise the reviewer is about to look at all of it again
        by_reviewer = {i: why for i, why in rejected.items() if why not in (None, LEFT_OUT)}
        events.append(
            {
                "type": "review",
                "round": 1,
                "assessment": seed["assessment"],
                "rejected": by_reviewer,
                "gaps": seed["gaps"],
            }
        )
    findings = usable(seed["findings"], rejected)
    if cases := current(seed["disagreements"], findings):
        events.append({"type": "disagreements", "items": listed(cases, findings, [])})
    if pinned or any(reason in (None, LEFT_OUT) for reason in rejected.values()):
        choice = {"rejected": rejected, "pinned": pinned, "questions": added}
        events.append({"type": "evidence_chosen", **choice})
    if added:
        events.append({"type": "round", "round": 2, "questions": added})
    return events
