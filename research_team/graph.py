"""The whole run.

recall -> plan <-> approve -> research (one per question, in parallel) -> collect -> review
                                 ^                                           |         |
                                 +--- failed questions, or more questions ---+---------+
                                                                                       |
    remember <- check_citations <- fact_check <- write <- choose* <- settle* <- compare* <-+
                   |     ^                         ^
                   |     +--- repair <---+         |
                   +------ problems, once ---------+               * only if the user asked for it

A small model puts single statements right (repair), because it spoils others when it writes the
whole report anew.
"""

import asyncio
import logging
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, Send, interrupt

from . import prompts
from .agenda import short_answer
from .choices import apply_choices, leaves_out, sources_to_avoid, usable
from .disagreements import MOST, current, hidden_side, listed, new_disagreements, ruling
from .errors import RETRY, ModelOutputError, ModelRefusedError, explain, stops_everything
from .library import terms
from .llm import LLM, Odds
from .questions import about_now, out_of_date, yes_or_no
from .researcher import Deps, build_researcher, is_preview
from .schemas import (
    Comparison,
    Corrections,
    FactCheck,
    Outlook,
    Plan,
    ResearchState,
    Review,
    Ruling,
    Stances,
    one_for_each,
)
from .sources import balance, describe, independent, only_copies
from .verify import (
    NO_SOURCES,
    citation_problems,
    cite_quotes,
    cited_numbers,
    cited_statements,
    is_copy,
    number_sources,
    quote_instead,
    ranges_spelled_out,
    replace_statement,
    strip_unknown_citations,
    unsupported_numbers,
    unused_pins,
    without_citations,
    without_end,
    words,
)

log = logging.getLogger(__name__)
MEMORY = ("reports",)
MAX_REWRITES = 1
MOST_CORRECTED = 6  # statements that a small model puts right in one reply
# How sure a small model has to be that the quotes say what a statement says. It is too modest: of
# ten claims in a public test set that it was 25 to 50 percent sure of, eight were right. So this
# is enough, and still most of what is wrong is caught (docs/evaluation.md).
PASSES = 0.25
SKIPPED = "Not researched, because you asked for the report before that"
NO_EVIDENCE = (
    "## Short answer\n\nNo usable evidence was found for this question, so there is nothing "
    "reliable to report. Try rewording it, or add documents that cover it."
)


def emit(kind: str, **data) -> None:
    get_stream_writer()({"type": kind, **data})


def numbered(new: list[dict], old: list[dict]) -> list[dict]:
    """Give new questions, or other items, the ids after the highest one in use."""
    last = max((int(item["id"]) for item in old), default=0)
    return [{"id": str(last + n), **item} for n, item in enumerate(new, 1)]


async def attempt(reply: Awaitable[dict]) -> dict | None:
    """The reply, or None if the model failed in a way that only concerns this optional step."""
    try:
        return await reply
    except Exception as error:
        if stops_everything(error):
            raise
        log.warning("An optional step got no usable reply: %s", explain(error))
        return None


async def recall(state: ResearchState, runtime: Runtime[Deps]) -> dict:
    """Long-term memory: earlier reports that share enough words with this question."""
    wanted, scored = set(terms(state["question"])), []
    parent = state.get("follows") and await runtime.store.aget(MEMORY, state["follows"])
    items = await runtime.store.asearch(MEMORY, limit=500)
    items.sort(key=lambda item: item.updated_at)
    # Versions of one report share its question. Only the newest one counts.
    newest = {item.value["question"]: item for item in items}
    if parent:
        newest.pop(parent.value["question"], None)
    for item in newest.values():
        if item.value.get("private") and not runtime.context.documents:
            continue
        shared = len(wanted & set(terms(item.value["question"])))
        if shared >= 2 and shared >= len(wanted) / 3:
            scored.append((shared, item.value))
    scored.sort(key=lambda s: -s[0])
    memories = ([parent.value] if parent else []) + [m for _, m in scored]
    memories = memories[:3]
    if memories:
        emit("memories", items=memories)
    return {"memories": memories, "round": 1, "revisions": 0}


async def plan(state: ResearchState, runtime: Runtime[Deps]) -> dict:
    deps, limit = runtime.context, runtime.context.settings.max_questions
    if state.get("quick"):
        why = "A quick look takes your question as it is"
        return {"plan": numbered([{"question": state["question"], "why": why}], [])}
    parts = [f"Question: {state['question']}"]
    if state["memories"]:
        past = "\n".join(
            f"- {m['date']}: {m['question']}\n  {m['summary']}" for m in state["memories"]
        )
        parts.append(
            "Earlier reports for this user. They may be out of date, so use them to choose "
            f"better questions and not as evidence:\n{past}"
        )
    feedback = state.get("feedback", "")
    if feedback:
        parts.append(f"Your last plan:\n{prompts.bullet_questions(state['plan'])}")
        parts.append(f"The user asked for this change: {feedback}")
    result = await deps.llm.decide(
        Plan,
        prompts.system(prompts.PLAN, max_questions=limit),
        "\n\n".join(parts),
        {"question": state["question"], "feedback": feedback, "max_questions": limit},
    )
    questions = numbered(result["questions"][:limit], [])
    if not questions:
        raise ModelOutputError("The model returned an empty plan.")
    return {"plan": questions}


def approve(state: ResearchState, runtime: Runtime[Deps]) -> Command:
    """Pause until the user approves, edits or sends back the plan."""
    questions = state["plan"]
    if not state.get("auto_approve") and not state.get("quick"):
        answer = interrupt({"questions": questions})
        if answer["action"] == "revise":
            return Command(goto="plan", update={"feedback": answer["feedback"]})
        if answer.get("questions"):
            why = {q["question"]: q["why"] for q in questions}
            questions = numbered(
                [
                    {"question": q, "why": why.get(q, "Edited by the user")}
                    for q in answer["questions"]
                ],
                [],
            )
    emit("round", round=1, questions=questions)
    return Command(goto=fan_out(state, questions), update={"plan": questions, "feedback": ""})


def fan_out(state: dict, questions: list[dict]) -> list[Send]:
    """One parallel branch per question, each with its own private state."""
    shared = {
        "run_id": state["run_id"],
        "overall_question": state["question"],
        "avoid": state.get("avoid", []),
        "look": state.get("look") or {},
    }
    found = {f["id"]: f for f in state.get("findings", [])}
    sides = {
        d["question_id"]: [found[d["first"]], found[d["second"]]]
        for d in state.get("disagreements", [])
    }
    return [
        Send("research", shared | {"task": q, "sides": sides.get(q["id"], [])}) for q in questions
    ]


def next_round(state: dict, questions: list[dict], update: dict) -> Command:
    """Send researchers out once more."""
    round_ = state["round"] + 1
    emit("round", round=round_, questions=questions)
    update |= {"plan": [*state["plan"], *questions], "round": round_}
    return Command(goto=fan_out(state | update, questions), update=update)


researcher = build_researcher()


async def research(state: dict, runtime: Runtime[Deps]) -> dict:
    """Run one researcher. A failure is recorded, not raised: raising would make LangGraph
    cancel the researchers still working beside it and lose what they had found."""
    task, findings, evidence, note = state["task"], [], {}, ""
    if runtime.context.hurry:
        emit("findings", id=task["id"], findings=[], note=SKIPPED)
        return {"failures": {task["id"]: ""}, "skipped": [task]}
    try:
        result = await researcher.ainvoke(state, context=runtime.context)
        findings, evidence = result["findings"], result.get("evidence", {})
        if not evidence:
            note = "Its searches returned nothing"
    except ModelRefusedError:
        note = "The model declined this question"
    except Exception as error:
        log.exception("Researcher %s failed", task["id"])
        emit("progress", id=task["id"], stage="failed", detail="")
        optional = state.get("sides") and not stops_everything(error)
        return {"failures": {task["id"]: "" if optional else explain(error)}}
    emit("findings", id=task["id"], findings=findings, note=note)
    if (shelf := runtime.context.shelf) and evidence:
        read = [url for url, item in evidence.items() if not is_preview(item)]
        await asyncio.to_thread(shelf.use, state["run_id"], read)
    urls = {f["url"] for f in findings} & evidence.keys()
    prints = {url: evidence[url].get("print", b"") for url in urls}
    return {"findings": findings, "prints": prints, "failures": {task["id"]: ""}}


def collect(state: ResearchState) -> Command:
    """Join the parallel branches. If some failed, pause, then send out only those again."""
    failures = state["failures"]
    failed = [q for q in state["plan"] if failures.get(q["id"])]
    if not failed:
        return Command(goto="review")
    interrupt({"failed": failures[failed[0]["id"]]})
    return Command(goto=fan_out(state, failed))


def describe_sources(state: ResearchState, findings: list[dict]) -> list[dict]:
    return describe(number_sources(findings), state.get("prints", {}))


async def review(state: ResearchState, runtime: Runtime[Deps]) -> Command:
    if state.get("quick"):  # real quotes have to do
        nothing = {"rejected": {}, "assessment": "", "gaps": []}
        return Command(goto=before_writing(state), update=nothing)
    deps, round_ = runtime.context, state["round"]
    findings = usable(state["findings"], state.get("rejected", {}))
    listing = prompts.evidence_block(findings, describe_sources(state, findings))
    questions = "\n".join(f"{q['id']}. {q['question']}" for q in state["plan"])
    # If the model has already said of each sentence whether it helps (legwork.py), it need not do
    # so again. What is left is to find repeats, and that takes no model.
    judged = deps.llm.judges and all(f["claim"] == f["quote"] for f in findings)
    result = await deps.llm.decide(
        Outlook if judged else one_for_each(Review, "findings", findings),
        prompts.system(prompts.OUTLOOK if judged else prompts.REVIEW),
        f"Question: {state['question']}\n\nSub-questions:\n{questions}\n\n"
        f"Findings (the id starts with the sub-question's number):\n{listing or 'None'}",
        {"questions": state["plan"], "findings": findings},
    )
    result.setdefault("findings", repeats(findings))
    # The user outranks the reviewer: what they pinned or took back in stays. So do both sides of
    # a disagreement, because the reader should see it.
    fixed = {*state.get("pinned", []), *state.get("rejected", {})}
    fixed |= {d[side] for d in state.get("disagreements", []) for side in ("first", "second")}
    ids = {f["id"] for f in findings} - fixed
    rejected = {
        f["finding_id"]: f["reason"] or "The reviewer set this aside"
        for f in result["findings"]
        if f["verdict"] == "leave_out" and f["finding_id"] in ids
    }
    skipped = [{"question": q["question"], "why": SKIPPED} for q in state.get("skipped", [])]
    gaps = numbered([*result["gaps"][:3], *skipped], state["plan"])
    # A new version costs no more than the user asked for, so there the gaps are only noted.
    more = round_ < deps.settings.max_rounds and not state.get("fixed_plan") and not deps.hurry
    asks = gaps if more else []
    emit("review", round=round_, assessment=result["assessment"], rejected=rejected, gaps=gaps)
    update = {
        "rejected": rejected,
        "assessment": result["assessment"],
        "gaps": [] if asks else gaps,
    }
    if state.get("settle_disagreements"):
        return Command(goto="compare", update=update | {"asks": asks})
    if asks:
        return next_round(state, asks, update)
    return Command(goto=before_writing(state), update=update)


def repeats(findings: list[dict]) -> list[dict]:
    """A verdict on each finding that somebody else has brought back, too."""
    seen, verdicts = set(), []
    for f in findings:
        if (f["url"], f["quote"]) in seen:
            why = "It repeats what another researcher found"
            verdicts.append({"finding_id": f["id"], "reason": why, "verdict": "leave_out"})
        seen.add((f["url"], f["quote"]))
    return verdicts


def before_writing(state: ResearchState) -> str:
    return "choose" if state.get("choose_evidence") else "weigh"


async def weigh(state: ResearchState, runtime: Runtime[Deps]) -> dict:
    """If the question can be answered with yes or no: which of them each finding speaks for. The
    writer should not take the first source for the answer, and the reader sees how it stands."""
    llm, question = runtime.context.llm, state["question"].partition(" (a follow-up to:")[0]
    findings, known = usable(state["findings"], state.get("rejected", {})), state.get("stances", {})
    if not yes_or_no(question) or len({f["url"] for f in findings}) < 2:
        return {}
    findings = [f for f in findings if f["id"] not in known]  # a new version brings some along
    if not findings:
        return {}
    known = known | {f["id"]: "unclear" for f in findings}
    if llm.judges:
        asks = [prompts.sentence(question, f["quote"]) for f in findings]
        answers = ("yes", "no", "unclear")
        odds = await llm.odds(prompts.system(prompts.STANCE), asks, words=answers)
        said = {f["id"]: max(o, key=o.get) for f, o in zip(findings, odds, strict=True) if o}
        return {"stances": known | said}
    result = await attempt(
        llm.decide(
            one_for_each(Stances, "findings", findings),
            prompts.system(prompts.STANCES),
            f"Question: {question}\n\nFindings:\n"
            f"{prompts.evidence_block(findings, describe_sources(state, findings))}",
            {"findings": findings},
        )
    )
    said = (result or {"findings": []})["findings"]
    return {"stances": known | {s["finding_id"]: s["answer"] for s in said}}


async def compare(state: ResearchState, runtime: Runtime[Deps]) -> Command:
    """Look for findings that contradict each other, and send a researcher out for each case."""
    settings, asks = runtime.context.settings, state.get("asks", [])
    known = state.get("disagreements", [])
    # What was found about a known case is for its judge. Compared again, it would start a new one.
    extra = {d["question_id"] for d in known}
    findings = usable(state["findings"], state.get("rejected", {}))
    findings = [f for f in findings if f["question_id"] not in extra]
    ids, new = [f["id"] for f in findings], []
    if len({f["url"] for f in findings}) > 1 and set(ids) - set(state.get("compared", [])):
        sources = describe_sources(state, findings)
        result = await attempt(
            runtime.context.llm.decide(
                Comparison,
                prompts.system(prompts.COMPARE),
                f"Question: {state['question']}\n\n"
                f"Findings:\n{prompts.evidence_block(findings, sources)}",
                {"findings": findings},
            )
        )
        if result:
            new = numbered(new_disagreements(result["contradictions"], sources, known), known)
    # They share a round with the gaps, and its limit on the number of researchers.
    room = min(MOST, max(1, settings.max_questions - len(asks)))
    if state["round"] >= settings.max_rounds or runtime.context.hurry:
        room = 0
    cases = [*known, *new]
    # A known case may have come up when no round was left. A new version of the run has new ones.
    counting = current(cases, usable(state["findings"], state.get("rejected", {})))
    todo = [d for d in counting if not d["question_id"] and d["verdict"] in ("", "unclear")][:room]
    questions = numbered(
        [
            {"question": d["question"], "why": f"Two sources disagree about {d['about']}"}
            for d in todo
        ],
        [*state["plan"], *asks],
    )
    sent = {
        d["id"]: d | {"question_id": q["id"], "verdict": "", "reason": ""}
        for d, q in zip(todo, questions, strict=True)
    }
    cases = [sent.get(d["id"], d) for d in cases]
    update = {"disagreements": cases, "compared": ids, "asks": []}
    if new or sent:
        emit("disagreements", items=disputes(state | update, []))
    if asks or questions:
        return next_round(state, [*asks, *questions], update)
    return Command(goto="settle", update=update)


async def settle(state: ResearchState, runtime: Runtime[Deps]) -> Command:
    """Judge each disagreement from its two sides and what was found about it since."""
    findings = usable(state["findings"], state.get("rejected", {}))
    sources, by_id = describe_sources(state, findings), {f["id"]: f for f in findings}

    async def judge(d: dict) -> dict:
        one, other = by_id[d["first"]], by_id[d["second"]]
        more = [f for f in findings if f["question_id"] == d["question_id"]]
        first, second, since = (
            prompts.evidence_block(group, sources) for group in ([one], [other], more)
        )
        result = await attempt(
            runtime.context.llm.decide(
                Ruling,
                prompts.system(prompts.SETTLE),
                f"Question: {state['question']}\nThe two sides disagree about: {d['about']}\n\n"
                f"First side:\n{first}\n\nSecond side:\n{second}\n\n"
                f"Found since:\n{since or 'Nothing'}",
                {"sides": [one, other]},
            )
        )
        return d | {"basis": [f["id"] for f in more]} | (result or {})

    known = state.get("disagreements", [])
    todo = [d for d in current(known, findings) if not d["verdict"]]
    judged = {d["id"]: d for d in await asyncio.gather(*(judge(d) for d in todo))}
    update = {"disagreements": [judged.get(d["id"], d) for d in known]}
    if judged:
        emit("disagreements", items=disputes(state | update, []))
    return Command(goto=before_writing(state), update=update)


def choose(state: ResearchState) -> Command:
    """Pause until the user has chosen what the report may use, or asked for more research."""
    findings = sorted((f for f in state["findings"] if f["verified"]), key=finding_order)
    ids = {f["id"] for f in findings}
    rejected = {i: why for i, why in state.get("rejected", {}).items() if i in ids}
    pinned = state.get("pinned", [])
    answer = interrupt(
        {
            "sources": describe_sources(state, findings),
            "rejected": rejected,
            "pinned": pinned,
        }
    )
    update = apply_choices(findings, rejected, pinned, answer["choices"])
    questions = numbered(
        [{"question": q, "why": "Asked for by the user"} for q in answer["questions"]],
        state["plan"],
    )
    emit("evidence_chosen", **update, questions=questions)
    if state.get("disagreements"):
        emit("disagreements", items=disputes(state | update, []))
    update["avoid"] = sources_to_avoid(findings, update["rejected"], state.get("avoid", []))
    if leaves_out(findings, rejected, update["rejected"]):
        # The assessment may repeat what was just left out, and the writer would believe it.
        update["assessment"] = ""
    if questions:
        return next_round(state, questions, update)
    return Command(goto="weigh", update=update)


def finding_order(finding: dict) -> list[int]:
    return [int(part) for part in finding["id"].split("-")]


def disputes(state: ResearchState, sources: list[dict]) -> list[dict]:
    """The disagreements that still count, by the numbers that `sources` give their sides."""
    findings = usable(state["findings"], state.get("rejected", {}))
    return listed(current(state.get("disagreements", []), findings), findings, sources)


def only_weak(sources: list[dict], rejected: dict[str, str | None]) -> bool:
    """True if the report rests on what the reviewer set aside, because there was nothing else."""
    return any(rejected.get(e.get("id")) for s in sources for e in s["evidence"])


async def write(state: ResearchState, runtime: Runtime[Deps]) -> dict:
    rejected, pinned = state.get("rejected", {}), state.get("pinned", [])
    findings = sorted(usable(state["findings"], rejected), key=finding_order)
    sources = describe_sources(state, findings)
    sides = balance(sources, state.get("stances", {}))
    emit("draft_start", sources=sources, balance=sides)
    if not findings:
        return {"draft": NO_EVIDENCE, "sources": [], "problems": []}
    listing = prompts.findings_block(findings, sources, rejected)
    parts = [f"Question: {state['question']}"]
    if not state.get("quick"):
        parts += [
            f"Reviewer's assessment: {state['assessment'] or 'None'}",
            f"Open gaps:\n{prompts.bullet_questions(state['gaps'])}",
        ]
    parts.append(f"Findings (the source id is the number to cite):\n{listing}")
    if sides:
        parts.append(
            "What the sources answer, going by the quotes. Tell the reader how they are divided:\n"
            f"yes: {sides['yes'] or 'none'}\nno: {sides['no'] or 'none'}\n"
            f"both, or left open: {sides['open'] or 'none'}"
        )
    if only_weak(sources, rejected):
        parts.append(
            "The reviewer doubts all of these findings, but nothing better was found. Say in the "
            "short answer how weak the evidence is, and claim no more than the quotes do."
        )
    if wanted := [s["n"] for s in sources if any(e["id"] in pinned for e in s["evidence"])]:
        parts.append(f"The user wants these sources used, so cite each one: {wanted}")
    if disputed := disputes(state, sources):
        cases = "\n".join(
            f"- Sources {d['sides'][0]['n']} and {d['sides'][1]['n']} disagree about {d['about']}. "
            f"{ruling(d)}"
            for d in disputed
        )
        parts.append(
            "Each of these disagreements was judged. Where one matters for the answer, give both "
            f"sides, say which is better supported, and why:\n{cases}"
        )
    if state.get("problems"):
        parts.append(f"Your last draft:\n{state['draft']}")
        parts.append(
            "Rewrite it and fix these problems. Correct or remove each doubted statement:\n- "
            + "\n- ".join(state["problems"])
        )
    data = {
        "questions": state["plan"],
        "findings": findings,
        "sources": sources,
        "gaps": state["gaps"],
        "disagreements": disputed,
    }
    draft = ""
    task = prompts.BRIEF if state.get("quick") else prompts.WRITE
    async for text in runtime.context.llm.write(prompts.system(task), "\n\n".join(parts), data):
        if text is None:
            draft = ""
            emit("draft_start", sources=sources, balance=sides)
        else:
            draft += text
            emit("draft", text=text)
    draft = ranges_spelled_out(draft)
    if runtime.context.llm.small:
        # It likes to end with open questions, also if there are none.
        draft = cite_quotes(draft if state["gaps"] else without_end(draft), sources)
    if not draft.strip():
        raise ModelOutputError("The model returned an empty report.")
    return {"draft": draft, "sources": sources}


async def supported(
    llm: LLM,
    statements: list[dict],
    evidence: dict[int, dict],
    tell: Callable[[int, float], None] = lambda *_: None,
) -> list[bool]:
    """Whether a small model has no doubt that the quotes say what each statement says. If the parts
    of a sentence cite sources of their own, each is compared with those, and all have to pass.
    Taken together, they are too much for such a model, so it doubts what is right."""
    parts = [(i, part) for i, s in enumerate(statements) for part in s.get("parts") or [s]]
    sure, left = [1.0] * len(statements), Counter(i for i, _ in parts)

    def heard(n: int, chances: Odds) -> None:
        i = parts[n][0]
        sure[i], left[i] = min(sure[i], chances.get("yes", 0)), left[i] - 1
        if not left[i]:
            tell(i, sure[i])

    asks = [prompts.support(part, evidence) for _, part in parts]
    await llm.odds(prompts.system(prompts.SUPPORTED), asks, heard)
    return [chance >= PASSES for chance in sure]


async def fact_check(state: ResearchState, runtime: Runtime[Deps]) -> dict:
    """Compare every cited statement with the quotes behind it.

    Code checks the figures, then a model checks the meaning. A checker that gives an unusable
    reply must not cost the user the report, so that is noted instead of raised.
    """
    sources = state["sources"]
    evidence = {s["n"]: s for s in sources}
    statements = [
        s for s in cited_statements(state["draft"]) if any(n in evidence for n in s["cited"])
    ]
    if not statements:
        return {"doubts": [], "fact_checked": True}
    emit("fact_check", count=len(statements))
    doubts: dict[int, str] = {}
    disputed, cited = disputes(state, sources), cited_numbers(state["draft"])

    def fared(i: int, sure: float) -> None:
        """Tell the page how a statement fared. It inks the draft one by one as they pass."""
        passed = sure >= PASSES
        emit("checked", n=i, statement=statements[i]["text"], sure=round(sure, 2), passed=passed)

    for i, statement in enumerate(statements):
        if reason := (
            unsupported_numbers(statement, sources, state["question"])
            or hidden_side(statement, cited, disputed)
        ):
            doubts[i] = reason

    async def check(batch: list[int]) -> bool:
        blocks = [
            f"Statement {i + 1}: {statements[i]['text']}\n"
            f"Cited quotes:\n{prompts.quotes_of(statements[i], evidence)}"
            for i in batch
        ]
        result = await attempt(
            runtime.context.llm.decide(
                one_for_each(FactCheck, "checks", batch),
                prompts.system(prompts.FACT_CHECK),
                "\n\n".join(blocks),
                {},
            )
        )
        if not result:
            return False
        for c in result["checks"]:
            if c["statement"] - 1 in batch and c["verdict"] != "supported":
                doubts.setdefault(c["statement"] - 1, c["reason"])
        for i in batch:
            fared(i, i not in doubts)
        return True

    # A new draft repeats most of the one before. What has passed does not have to be asked again.
    passed, names = set(state.get("passed", [])), [name_of(s) for s in statements]
    if runtime.context.llm.judges:  # it likes to copy, and then nobody has to compare anything
        passed |= {
            names[i]
            for i, statement in enumerate(statements)
            if any(is_copy(statement["text"], quote) for quote in cited_quotes(statement, evidence))
        }
    todo = [i for i in range(len(statements)) if i not in doubts and names[i] not in passed]
    for i in set(range(len(statements))) - set(todo):
        fared(i, i not in doubts)
    if runtime.context.llm.judges:
        fine = await supported(
            runtime.context.llm,
            [statements[i] for i in todo],
            evidence,
            lambda n, sure: fared(todo[n], sure),
        )
        doubts |= {i: prompts.UNSURE for i, well in zip(todo, fine, strict=True) if not well}
        todo = []  # `repair` finds out what is wrong
    size = runtime.context.check_batch
    batches = [todo[i : i + size] for i in range(0, len(todo), size)]
    complete = all(await asyncio.gather(*(check(b) for b in batches)))
    return {
        "doubts": [
            {"statement": statements[i]["text"], "reason": doubts[i]} for i in sorted(doubts)
        ],
        "fact_checked": complete,
        "passed": [name for i, name in enumerate(names) if i not in doubts] if complete else [],
    }


def cited_quotes(statement: dict, evidence: dict[int, dict]) -> list[str]:
    cited = [evidence[n] for n in statement["cited"] if n in evidence]
    return [e["quote"] for source in cited for e in source["evidence"]]


def name_of(statement: dict) -> str:
    """A statement with what it cites. The numbers of the sources stay the same while it is about
    one and the same evidence."""
    return f"{statement['text']} {statement['cited']}"


async def repair(state: ResearchState, runtime: Runtime[Deps]) -> dict:
    """Put doubted statements right one by one, and check each of them once more. If that fails, the
    quote that comes closest takes the place of the statement, and in a quick look it does so at
    once. What is still doubted stays as it was, and the report says so."""
    draft, evidence = state["draft"], {s["n"]: s for s in state["sources"]}
    known = {s["text"]: s for s in cited_statements(draft)}
    reasons = {d["statement"]: d["reason"] for d in state["doubts"]}
    doubted, corrected = [d for d in state["doubts"] if d["statement"] in known], []

    def put_right(before: str, after: str) -> None:
        nonlocal draft
        draft = replace_statement(draft, before, after)
        corrected.append({"before": before, "after": after, "reason": reasons[before]})

    def quote_those_left() -> None:
        for before in [d["statement"] for d in doubted]:
            if before not in {c["before"] for c in corrected}:
                quotes = cited_quotes(known[before], evidence)
                if quote := quote_instead(before, quotes, draft):
                    put_right(before, quote)

    if state.get("quick"):
        quote_those_left()
    done = {c["before"] for c in corrected}
    todo = [d for d in doubted if d["statement"] not in done][:MOST_CORRECTED]
    blocks = [
        f"Statement {i}: {d['statement']}\n"
        + (f"What is wrong: {d['reason']}\n" if d["reason"] != prompts.UNSURE else "")
        + f"Cited quotes:\n{prompts.quotes_of(known[d['statement']], evidence)}"
        for i, d in enumerate(todo, 1)
    ]
    result = todo and await attempt(
        runtime.context.llm.decide(
            one_for_each(Corrections, "corrections", todo),
            prompts.system(prompts.CORRECT),
            "\n\n".join(blocks),
            {},
        )
    )
    better: dict[str, dict] = {}  # doubted statement -> the new one
    for item in (result or {"corrections": []})["corrections"]:
        if not 0 < item["statement"] <= len(todo):
            continue
        old = known[todo[item["statement"] - 1]["statement"]]
        told = set(words(item["wrong"])) - set(words(old["text"]))  # it may only repeat it
        whole = not item["wrong"].endswith("…")  # and break off before it says anything else
        if reasons[old["text"]] == prompts.UNSURE and len(told) > 1 and whole:
            reasons[old["text"]] = item["wrong"]
        text = without_citations(" ".join(item["corrected"].split()))
        new = {"text": text, "cited": old["cited"]}
        same = new["text"].rstrip(".") == old["text"].rstrip(".")
        if new["text"] and not same:
            if not unsupported_numbers(new, state["sources"], state["question"]):
                better.setdefault(old["text"], new)
    llm = runtime.context.llm
    fine = await supported(llm, list(better.values()), evidence) if better else []
    for (before, new), well in zip(better.items(), fine, strict=True):
        if well:
            put_right(before, new["text"])
    quote_those_left()
    emit("repair", corrected=corrected)
    done = {c["before"] for c in corrected}
    return {
        "draft": draft,
        "corrected": corrected,
        "doubts": [{"statement": s, "reason": why} for s, why in reasons.items() if s not in done],
        "revisions": state["revisions"] + 1,
    }


def check_citations(state: ResearchState, runtime: Runtime[Deps]) -> Command:
    """Send a draft with problems back once, then repair or flag what is left."""
    draft, count = state["draft"], len(state["sources"])
    problems = citation_problems(draft, count) if count else []
    pins = unused_pins(draft, state["sources"], state.get("pinned", []))
    doubts, again = state.get("doubts", []), state["revisions"] < MAX_REWRITES
    if runtime.context.llm.judges and NO_SOURCES not in problems:
        # Such a model spoils other parts when it writes a report anew, so that is only done for
        # what the user insists on. Doubts are dealt with one by one, and stray citations go below.
        if again and doubts and not pins:
            return Command(goto="repair")
        problems, doubted = [], []
    else:
        doubted = [f'"{d["statement"]}": {d["reason"]}' for d in doubts]
    problems += pins + doubted
    if problems and again and not state.get("quick"):
        emit("rewrite", problems=problems)
        return Command(
            goto="write", update={"problems": problems, "revisions": state["revisions"] + 1}
        )
    report = strip_unknown_citations(draft, count)
    warnings = citation_problems(report, count) if count else []
    warnings += unused_pins(report, state["sources"], state.get("pinned", []))
    if only_weak(state["sources"], state.get("rejected", {})):
        warnings.append("The reviewer found all the evidence weak, but there was nothing better")
    if not state.get("fact_checked", True):
        warnings.append("The fact check could not be completed")
    dates = [s["date"] for s in state["sources"] if s["n"] in cited_numbers(report)]
    if about_now(state["question"]) and (newest := out_of_date(dates)):
        warnings.append(f"You asked about now, but the newest source with a date is from {newest}")
    # Reported but not sent back: the statement may well be true, and a rewrite costs money.
    doubted = {d["statement"] for d in doubts}
    copied = [
        {"statement": s["text"], "reason": reason}
        for s in cited_statements(report)
        if s["text"] not in doubted and (reason := only_copies(s, state["sources"]))
    ]
    emit(
        "report",
        report=report,
        sources=state["sources"],
        independent=independent(state["sources"]),
        warnings=warnings,
        doubts=doubts + copied,
        corrected=state.get("corrected", []),
        balance=balance(state["sources"], state.get("stances", {})),
        disagreements=disputes(state, state["sources"]),
    )
    return Command(goto="remember", update={"report": report, "warnings": warnings})


async def remember(state: ResearchState, runtime: Runtime[Deps]) -> dict:
    if state["sources"]:
        await runtime.store.aput(
            MEMORY,
            state["run_id"],
            {
                "question": state["question"],
                "summary": short_answer(state["report"])[:600],
                "date": datetime.now(UTC).date().isoformat(),
                "private": any(
                    s["url"].startswith("doc:") and not s.get("link") for s in state["sources"]
                ),
            },
        )
    return {}


def build_graph(checkpointer, store):
    graph = StateGraph(ResearchState, context_schema=Deps)
    graph.add_node("recall", recall)
    graph.add_node("plan", plan, retry_policy=RETRY)
    graph.add_node("approve", approve, destinations=("plan", "research"))
    graph.add_node("research", research)
    graph.add_node("collect", collect, destinations=("research", "review"))
    graph.add_node(
        "review",
        review,
        retry_policy=RETRY,
        destinations=("research", "compare", "choose", "weigh"),
    )
    graph.add_node("compare", compare, retry_policy=RETRY, destinations=("research", "settle"))
    graph.add_node("settle", settle, retry_policy=RETRY, destinations=("choose", "weigh"))
    graph.add_node("choose", choose, destinations=("research", "weigh"))
    graph.add_node("weigh", weigh, retry_policy=RETRY)
    graph.add_node("write", write, retry_policy=RETRY)
    graph.add_node("fact_check", fact_check, retry_policy=RETRY)
    graph.add_node("repair", repair, retry_policy=RETRY)
    graph.add_node("check_citations", check_citations, destinations=("write", "repair", "remember"))
    graph.add_node("remember", remember)
    graph.add_edge(START, "recall")
    graph.add_edge("recall", "plan")
    graph.add_edge("plan", "approve")
    graph.add_edge("research", "collect")
    graph.add_edge("weigh", "write")
    graph.add_edge("write", "fact_check")
    graph.add_edge("fact_check", "check_citations")
    graph.add_edge("repair", "check_citations")
    graph.add_edge("remember", END)
    return graph.compile(checkpointer=checkpointer, store=store)
