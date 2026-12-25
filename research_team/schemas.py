"""What the models must return, and what the graph keeps in its state.

Model output schemas have no defaults and no dict fields: strict JSON-schema modes reject
the first and can silently empty the second.
"""

import operator
from typing import Annotated, Literal, TypedDict

from langgraph.graph.message import add_messages
from pydantic import BaseModel, Field


class PlannedQuestion(BaseModel):
    question: str = Field(description="One specific question that can be answered with sources")
    why: str = Field(description="What it adds to the overall answer, in one short sentence")


class Plan(BaseModel):
    questions: list[PlannedQuestion]


class ExtractedFinding(BaseModel):
    claim: str = Field(description="One factual statement that answers part of the question")
    quote: str = Field(description="Sentence copied word for word from the source")
    source: str = Field(description="Id of the source the quote was copied from, such as E1")
    confidence: Literal["high", "medium", "low"]


class Extraction(BaseModel):
    findings: list[ExtractedFinding]


class WeakFinding(BaseModel):
    finding_id: str
    reason: str = Field(description="Why it should not be used, in one short sentence")


class Review(BaseModel):
    assessment: str = Field(description="How well the evidence answers the question, 1-2 sentences")
    weak_findings: list[WeakFinding]
    gaps: list[PlannedQuestion] = Field(description="Follow-up questions; empty if none matter")


class StatementCheck(BaseModel):
    statement: int = Field(description="Number of the statement")
    reason: str = Field(description="What the quotes do or do not say, in one short sentence")
    verdict: Literal["supported", "goes_too_far", "not_supported"]


class FactCheck(BaseModel):
    checks: list[StatementCheck]


class Draft(BaseModel):
    text: str = Field(description="The complete text that was asked for, in Markdown")


class Question(TypedDict):
    id: str
    question: str
    why: str


class Finding(TypedDict):
    id: str
    question_id: str
    claim: str
    quote: str
    confidence: str
    url: str
    title: str
    verified: bool
    preview: bool  # quoted from a search result, not from a page read in full
    kind: str  # see sources.KINDS
    date: str  # when the source says it was published: a year, a day or nothing


class Evidence(TypedDict):
    title: str
    text: str
    preview: bool
    date: str
    print: bytes  # fingerprint of the whole text; `text` may be only a part of it


class Doubt(TypedDict):
    """A statement in the report that its cited quotes may not support."""

    statement: str
    reason: str


def fuller(old: dict[str, bytes], new: dict[str, bytes]) -> dict[str, bytes]:
    """Merge fingerprints. One researcher may have read a page that another saw a preview of, and
    the longer text has the longer fingerprint."""
    return old | {url: p for url, p in new.items() if len(p) >= len(old.get(url, b""))}


class ResearchState(TypedDict, total=False):
    """State of the whole run."""

    run_id: str
    question: str
    follows: str  # id of the run this one follows up on
    auto_approve: bool
    choose_evidence: bool  # pause before writing, for the user to choose the evidence
    memories: list[dict]
    feedback: str
    plan: list[Question]
    fixed_plan: bool  # in a new version of a run, only the user adds questions
    round: int
    findings: Annotated[list[Finding], operator.add]
    prints: Annotated[dict[str, bytes], fuller]  # url -> fingerprint of its text
    failures: Annotated[dict[str, str], operator.or_]  # question id -> error, "" once done
    # Finding id -> reason, or None if the user took it back in.
    rejected: Annotated[dict[str, str | None], operator.or_]
    pinned: list[str]  # ids of the findings that the user wants in the report
    avoid: list[str]  # addresses of the sources that the user left out completely
    assessment: str
    gaps: list[Question]
    sources: list[dict]
    draft: str
    problems: list[str]
    doubts: list[Doubt]
    fact_checked: bool
    revisions: int
    report: str
    warnings: list[str]


class ResearcherState(TypedDict, total=False):
    """Private state of one researcher. Its chat history never reaches the main graph."""

    overall_question: str
    task: Question
    avoid: list[str]  # see ResearchState
    messages: Annotated[list, add_messages]
    evidence: Annotated[dict[str, Evidence], operator.or_]
    steps: int
    findings: list[Finding]
