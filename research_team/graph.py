"""The whole run.

recall -> plan <-> approve -> research (one per question, in parallel) -> collect -> review
                                 ^                                           |         |
                                 +--- failed questions, or more questions ---+---------+
                                                                                       |
         remember <- check_citations <- fact_check <- write <- choose (if asked for) <-+
                           |                            ^
                           +------ problems, once ------+
"""

import asyncio
import logging
import re
from datetime import UTC, datetime

from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, Send, interrupt

from . import prompts
from .choices import apply_choices, leaves_out, sources_to_avoid
from .errors import RETRY, ModelOutputError, ModelRefusedError, explain
from .library import terms
from .researcher import Deps, build_researcher
from .schemas import FactCheck, Plan, ResearchState, Review
from .sources import describe, independent, only_copies
from .verify import (
    CITATION,
    citation_problems,
    cited_statements,
    number_sources,
    strip_unknown_citations,
    unsupported_numbers,
    unused_pins,
    usable,
)

log = logging.getLogger(__name__)
MEMORY = ("reports",)
MAX_REWRITES = 1
NO_EVIDENCE = (
    "## Short answer\n\nNo usable evidence was found for this question, so there is nothing "
    "reliable to report. Try rewording it, or add documents that cover it."
)


def emit(kind: str, **data) -> None:
    get_stream_writer()({"type": kind, **data})


def numbered(questions: list[dict], plan: list[dict]) -> list[dict]:
    """Give new questions the ids after the highest one in the plan."""
    last = max((int(q["id"]) for q in plan), default=0)
    return [{"id": str(last + n), **q} for n, q in enumerate(questions, 1)]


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
    if not state.get("auto_approve"):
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
    shared = {"overall_question": state["question"], "avoid": state.get("avoid", [])}
    return [Send("research", shared | {"task": q}) for q in questions]


researcher = build_researcher()


async def research(state: dict, runtime: Runtime[Deps]) -> dict:
    """Run one researcher. A failure is recorded, not raised: raising would make LangGraph
    cancel the researchers still working beside it and lose what they had found."""
    task, findings, evidence, note = state["task"], [], {}, ""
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
        return {"failures": {task["id"]: explain(error)}}
    emit("findings", id=task["id"], findings=findings, note=note)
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
    deps, round_ = runtime.context, state["round"]
    findings = usable(state["findings"], state.get("rejected", {}))
    listing = prompts.evidence_block(findings, describe_sources(state, findings))
    questions = "\n".join(f"{q['id']}. {q['question']}" for q in state["plan"])
    result = await deps.llm.decide(
        Review,
        prompts.system(prompts.REVIEW),
        f"Question: {state['question']}\n\nSub-questions:\n{questions}\n\n"
        f"Findings (the id starts with the sub-question's number):\n{listing or 'None'}",
        {"questions": state["plan"], "findings": findings},
    )
    # The user outranks the reviewer: what they pinned or took back in stays.
    settled = {*state.get("pinned", []), *state.get("rejected", {})}
    ids = {f["id"] for f in findings} - settled
    rejected = {
        w["finding_id"]: w["reason"] or "The reviewer set this aside"
        for w in result["weak_findings"]
        if w["finding_id"] in ids
    }
    gaps = numbered(result["gaps"][:3], state["plan"])
    # A new version costs no more than the user asked for, so there the gaps are only noted.
    more = bool(gaps) and round_ < deps.settings.max_rounds and not state.get("fixed_plan")
    emit("review", round=round_, assessment=result["assessment"], rejected=rejected, gaps=gaps)
    update = {"rejected": rejected, "assessment": result["assessment"], "gaps": gaps}
    if not more:
        return Command(goto="choose" if state.get("choose_evidence") else "write", update=update)
    emit("round", round=round_ + 1, questions=gaps)
    update |= {"plan": [*state["plan"], *gaps], "round": round_ + 1, "gaps": []}
    return Command(goto=fan_out(state, gaps), update=update)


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
    plan, round_ = state["plan"], state["round"] + 1
    questions = numbered(
        [{"question": q, "why": "Asked for by the user"} for q in answer["questions"]], plan
    )
    emit("evidence_chosen", **update, questions=questions)
    update["avoid"] = sources_to_avoid(findings, update["rejected"], state.get("avoid", []))
    if leaves_out(rejected, update["rejected"]):
        # The assessment may repeat what was just left out, and the writer would believe it.
        update["assessment"] = ""
    if not questions:
        return Command(goto="write", update=update)
    emit("round", round=round_, questions=questions)
    update |= {"plan": [*plan, *questions], "round": round_}
    return Command(goto=fan_out(state | update, questions), update=update)


def finding_order(finding: dict) -> list[int]:
    return [int(part) for part in finding["id"].split("-")]


async def write(state: ResearchState, runtime: Runtime[Deps]) -> dict:
    rejected, pinned = state.get("rejected", {}), state.get("pinned", [])
    findings = sorted(usable(state["findings"], rejected), key=finding_order)
    sources = describe_sources(state, findings)
    emit("draft_start", sources=sources)
    if not findings:
        return {"draft": NO_EVIDENCE, "sources": [], "problems": []}
    listing = prompts.findings_block(findings, sources)
    parts = [
        f"Question: {state['question']}",
        f"Reviewer's assessment: {state['assessment'] or 'None'}",
        f"Open gaps:\n{prompts.bullet_questions(state['gaps'])}",
        f"Findings (the source id is the number to cite):\n{listing}",
    ]
    if wanted := [s["n"] for s in sources if any(e["id"] in pinned for e in s["evidence"])]:
        parts.append(f"The user wants these sources used, so cite each one: {wanted}")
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
    }
    draft = ""
    async for text in runtime.context.llm.write(
        prompts.system(prompts.WRITE), "\n\n".join(parts), data
    ):
        draft += text
        emit("draft", text=text)
    if not draft.strip():
        raise ModelOutputError("The model returned an empty report.")
    return {"draft": draft, "sources": sources}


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
    for i, statement in enumerate(statements):
        if reason := unsupported_numbers(statement, sources, state["question"]):
            doubts[i] = reason

    async def check(batch: list[int]) -> bool:
        blocks = []
        for i in batch:
            quotes = "\n".join(
                prompts.source_block(
                    str(n),
                    evidence[n]["title"],
                    evidence[n]["url"],
                    "\n".join(f"- {e['quote']}" for e in evidence[n]["evidence"]),
                )
                for n in statements[i]["cited"]
                if n in evidence
            )
            blocks.append(f"Statement {i + 1}: {statements[i]['text']}\nCited quotes:\n{quotes}")
        try:
            result = await runtime.context.llm.decide(
                FactCheck, prompts.system(prompts.FACT_CHECK), "\n\n".join(blocks), {}
            )
        except (ModelOutputError, ModelRefusedError):
            log.warning("The fact checker gave no usable reply")
            return False
        for c in result["checks"]:
            if c["statement"] - 1 in batch and c["verdict"] != "supported":
                doubts.setdefault(c["statement"] - 1, c["reason"])
        return True

    todo = [i for i in range(len(statements)) if i not in doubts]
    size = runtime.context.settings.check_batch
    batches = [todo[i : i + size] for i in range(0, len(todo), size)]
    complete = all(await asyncio.gather(*(check(b) for b in batches)))
    return {
        "doubts": [
            {"statement": statements[i]["text"], "reason": doubts[i]} for i in sorted(doubts)
        ],
        "fact_checked": complete,
    }


def check_citations(state: ResearchState) -> Command:
    """Send a draft with problems back once, then repair or flag what is left."""
    draft, count = state["draft"], len(state["sources"])
    problems = citation_problems(draft, count) if count else []
    problems += unused_pins(draft, state["sources"], state.get("pinned", []))
    doubts = state.get("doubts", [])
    problems += [f'"{d["statement"]}": {d["reason"]}' for d in doubts]
    if problems and state["revisions"] < MAX_REWRITES:
        emit("rewrite", problems=problems)
        return Command(
            goto="write", update={"problems": problems, "revisions": state["revisions"] + 1}
        )
    report = strip_unknown_citations(draft, count)
    warnings = citation_problems(report, count) if count else []
    warnings += unused_pins(report, state["sources"], state.get("pinned", []))
    if not state.get("fact_checked", True):
        warnings.append("The fact check could not be completed")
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
    )
    return Command(goto="remember", update={"report": report, "warnings": warnings})


async def remember(state: ResearchState, runtime: Runtime[Deps]) -> dict:
    if state["sources"]:
        paragraphs = [p.strip() for p in state["report"].split("\n\n")]
        summary = next((p for p in paragraphs if p and not p.startswith("#")), "")
        await runtime.store.aput(
            MEMORY,
            state["run_id"],
            {
                "question": state["question"],
                "summary": re.sub(r"\s+", " ", CITATION.sub("", summary))[:600],
                "date": datetime.now(UTC).date().isoformat(),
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
        "review", review, retry_policy=RETRY, destinations=("research", "choose", "write")
    )
    graph.add_node("choose", choose, destinations=("research", "write"))
    graph.add_node("write", write, retry_policy=RETRY)
    graph.add_node("fact_check", fact_check, retry_policy=RETRY)
    graph.add_node("check_citations", check_citations, destinations=("write", "remember"))
    graph.add_node("remember", remember)
    graph.add_edge(START, "recall")
    graph.add_edge("recall", "plan")
    graph.add_edge("plan", "approve")
    graph.add_edge("research", "collect")
    graph.add_edge("write", "fact_check")
    graph.add_edge("fact_check", "check_citations")
    graph.add_edge("remember", END)
    return graph.compile(checkpointer=checkpointer, store=store)
