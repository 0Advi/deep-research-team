"""What the models must return, and what the graph keeps in its state.

Model output schemas have no defaults and no dict fields: strict JSON-schema modes reject
the first and can silently empty the second.
"""

import operator
import re
from typing import Annotated, Literal, TypedDict

from langgraph.graph.message import add_messages
from pydantic import AfterValidator, BaseModel, Field, create_model

LONGEST_COMMENT = 400


def shorten(text: str) -> str:
    """Asked for one sentence, a small model may write down all its thoughts. Keep the start."""
    if len(text) <= LONGEST_COMMENT:
        return text
    ends = re.finditer(r"[.!?](?=\s+[^a-z\s])|[。！？]", text[:LONGEST_COMMENT])
    end = max((m.end() for m in ends), default=0)
    return text[:end] if end > LONGEST_COMMENT / 4 else text[: LONGEST_COMMENT - 1] + "…"


Comment = Annotated[str, AfterValidator(shorten)]  # what a model tells the reader


class PlannedQuestion(BaseModel):
    question: str = Field(description="One specific question that can be answered with sources")
    why: Comment = Field(description="What it adds to the overall answer, in one short sentence")


class Plan(BaseModel):
    questions: list[PlannedQuestion]


class ExtractedFinding(BaseModel):
    claim: str = Field(description="One factual statement that answers part of the question")
    quote: str = Field(description="Sentence copied word for word from the source")
    source: str = Field(description="Id of the source the quote was copied from, such as E1")
    confidence: Literal["high", "medium", "low"]


class Extraction(BaseModel):
    # The prompt asks for 6, but a small model goes on for as long as it can. Two more leave room
    # for repeats. A provider may ignore this, so a longer list has to stay valid.
    findings: list[ExtractedFinding] = Field(json_schema_extra={"maxItems": 8})


def searches(places: list[str]) -> type[BaseModel]:
    """The form on which a small model says what to look for, and in which of these `places`."""
    words = Field(description="What to type into the search field, 3 to 8 words")
    one = create_model("Search", where=(Literal[tuple(places)], ...), words=(str, words))
    several = Field(json_schema_extra={"minItems": 1, "maxItems": 4})
    return create_model("Searches", searches=(list[one], several))


def one_for_each(schema: type[BaseModel], field: str, items: list) -> type[BaseModel]:
    """The schema, with room for exactly one entry per item in one of its lists. Told to judge every
    finding, a small model may stop after the first three, and nobody would notice the others. As
    in Extraction, a provider may ignore this."""
    old, count = schema.model_fields[field], len(items)
    limits = {"minItems": count, "maxItems": count}
    exact = Field(description=old.description, json_schema_extra=limits)
    return create_model(schema.__name__, __base__=schema, **{field: (old.annotation, exact)})


class Judgement(BaseModel):
    finding_id: str
    # Before the verdict, because models that do not think beforehand judge better after writing it.
    reason: Comment = Field(description="What speaks for or against it, in one short sentence")
    verdict: Literal["use", "leave_out"]


class Review(BaseModel):
    # Not a list of the weak ones only: a small model puts everything on it.
    findings: list[Judgement] = Field(description="Every finding, each with a verdict")
    assessment: Comment = Field(
        description="For a reader who does not know the ids: how well the evidence answers the "
        "question, in 1-2 sentences"
    )
    gaps: list[PlannedQuestion] = Field(description="Follow-up questions; empty if none matter")


class Outlook(BaseModel):
    """What a small model says about the evidence as a whole. The code has judged each piece."""

    assessment: Comment = Field(
        description="How well the evidence answers the question, in 1-2 sentences for a reader"
    )
    gaps: list[PlannedQuestion] = Field(
        description="Follow-up questions; empty if none matter", json_schema_extra={"maxItems": 3}
    )


class Stance(BaseModel):
    finding_id: str
    answer: Literal["yes", "no", "unclear"]


class Stances(BaseModel):
    findings: list[Stance]


class StatementCheck(BaseModel):
    statement: int = Field(description="Number of the statement")
    reason: Comment = Field(description="What the quotes do or do not say, in one short sentence")
    verdict: Literal["supported", "goes_too_far", "not_supported"]


class FactCheck(BaseModel):
    checks: list[StatementCheck]


class Correction(BaseModel):
    statement: int = Field(description="Number of the statement")
    wrong: Comment = Field(
        description="What it says that its quotes do not say, or say differently, in a few words"
    )
    corrected: str = Field(
        description="The statement in one sentence that says only what its quotes say, or nothing "
        "if they say nothing about it"
    )


class Corrections(BaseModel):
    corrections: list[Correction]


class Contradiction(BaseModel):
    first_id: str = Field(description="Id of one finding")
    second_id: str = Field(description="Id of the finding that contradicts it")
    about: Comment = Field(description="What they disagree about, in a few words")
    question: str = Field(description="A question whose answer would show which side is right")
    # A small model names a pair whether or not there is one. If it also has to judge the pair, it
    # takes the wrong ones back.
    reason: Comment = Field(
        description="Why they contradict or can both be true, in one short sentence"
    )
    verdict: Literal["contradiction", "both can be true"]


class Comparison(BaseModel):
    contradictions: list[Contradiction] = Field(description="Empty if nothing contradicts")


class Ruling(BaseModel):
    verdict: Literal["first", "second", "both", "unclear"]
    reason: Comment = Field(
        description="The fact that decides it, in one or two short sentences for a reader who has "
        "not seen these instructions. Call each source by its title, not first or second"
    )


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
    before: str  # what stands around the quote in the source
    after: str
    link: str  # where a page is on the web, if the user added it to the documents
    copy: str  # where the text was read, if not at the source itself
    authors: str
    study: str  # of a paper: what kind of study it is, and how often it is cited (papers.py)
    read_at: str  # the day, if it was read for earlier research
    orders: int  # how many times its page gave orders to AI, which were left out (guard.py)


class Evidence(TypedDict):
    title: str
    text: str
    preview: bool
    date: str
    link: str
    copy: str
    authors: str
    study: str
    worth: float  # how much a paper counts, or 0 if nobody knows (papers.py)
    said: str  # what a search engine quoted from the page
    read_at: str
    shut: bool  # somebody tried to open it, and could not
    orders: list[dict]  # what its page tried to tell an AI: why and said (guard.py)
    print: bytes  # fingerprint of the whole text; `text` may be only a part of it


class Doubt(TypedDict):
    """A statement in the report that its cited quotes may not support."""

    statement: str
    reason: str


class Disagreement(TypedDict):
    """Two findings that can't both be true, and what a judge made of them."""

    id: str
    first: str  # finding ids
    second: str
    about: str
    question: str  # what would show which side is right
    question_id: str  # that question's id once a researcher was sent out with it
    basis: list[str]  # ids of further findings that the judge saw
    verdict: str  # as in Ruling; "" means not judged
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
    settle_disagreements: bool  # look for contradictions, and have each one researched and judged
    quick: bool  # one researcher, no plan, no reviewer and no second draft
    look: dict  # where the researchers may look (choices.Look); empty means everywhere
    memories: list[dict]
    feedback: str
    plan: list[Question]
    fixed_plan: bool  # in a new version of a run, only the user adds questions
    round: int
    findings: Annotated[list[Finding], operator.add]
    prints: Annotated[dict[str, bytes], fuller]  # url -> fingerprint of its text
    failures: Annotated[dict[str, str], operator.or_]  # question id -> error, "" once done
    skipped: Annotated[list[Question], operator.add]  # nobody took these, because of `Deps.hurry`
    # Finding id -> reason, or None if the user took it back in.
    rejected: Annotated[dict[str, str | None], operator.or_]
    pinned: list[str]  # ids of the findings that the user wants in the report
    avoid: list[str]  # addresses of the sources that the user left out completely
    assessment: str
    gaps: list[Question]
    asks: list[Question]  # gaps that `compare` sends out along with its own questions
    stances: dict[str, str]  # finding id -> the answer it speaks for: "yes", "no" or "unclear"
    disagreements: list[Disagreement]
    compared: list[str]  # ids of the findings that `compare` has seen
    sources: list[dict]
    draft: str
    problems: list[str]
    doubts: list[Doubt]
    fact_checked: bool
    passed: list[str]  # statements that the fact checker had no doubts about, with their citations
    corrected: list[dict]  # statements that were put right one by one: before, after and why
    revisions: int
    report: str
    warnings: list[str]


class ResearcherState(TypedDict, total=False):
    """Private state of one researcher. Its chat history never reaches the main graph."""

    run_id: str
    overall_question: str
    task: Question
    avoid: list[str]  # see ResearchState
    look: dict
    sides: list[Finding]  # the two findings to settle, if that is the task
    messages: Annotated[list, add_messages]
    evidence: Annotated[dict[str, Evidence], operator.or_]
    steps: int
    tried: list[str]  # what was searched for, if plain code does the legwork (legwork.py)
    judged: dict[str, tuple[str, float]]  # sentence -> its page, and how sure the model is of it
    vetted: list[str]  # sentences that speak to readers and not to a machine
    findings: list[Finding]
