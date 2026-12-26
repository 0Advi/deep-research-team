"""One small interface over every model provider.

Nodes ask for three things: a decision that fits a schema, the next step in a tool loop, or
streamed prose. `data` carries the same facts as the prompt in structured form; only the
rule-based demo uses it. Of a model on this computer, they can also ask how sure it is of a yes.
"""

import asyncio
import json
import math
import re
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from dataclasses import dataclass, field
from itertools import combinations
from typing import Protocol
from uuid import uuid4

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from pydantic import BaseModel, ValidationError

from .errors import ModelCutOffError, ModelOutputError, ModelRefusedError
from .library import terms
from .schemas import Comparison, FactCheck, Review, Ruling, Stances

LAST_THOUGHTS = 6_000  # characters. They often end in a draft of the answer
# A finished thought, put into the mouth of a local model that always thinks first. It goes on
# behind it, so it starts to write at once. Before that, qwen3:4b thought for four minutes about
# each report, and then wrote for less than half a minute. The reports are as good without.
READY = (
    "I have all the findings I need. I will now write the report from them, in plain sentences, "
    "and cite the source number after each claim."
)
ANSWERING = (  # the same, for a question about a report. Behind the one above it thought aloud
    "I have looked through the findings for this question. I will now answer it in a few plain "
    "sentences, and cite the source number after each claim."
)
WEIGHED = "I have compared them."  # the same, before a yes or a no
# Such a model thinks aloud in a form, too, and that makes the texts in it long. Where it has to
# judge, it needs that: with a finished thought, 7 instead of 9 of 9 verdicts were right.
FORM = "I know what to write. I fill in the form now, in short sentences and on one line."
ONE_LINE = "\n\nWrite the JSON on one line, without line breaks."  # they are a third of its tokens
JUDGING = (Review, FactCheck, Comparison, Stances)
# Characters of an entry in a form, by its name. Asked for a sentence, a small model writes as much
# as it may, at 70 ms for each word. Ollama stops it there.
LONGEST = {
    "quote": 700,
    "assessment": 320,
    "corrected": 300,
    "claim": 300,
    "reason": 220,
    "question": 170,
    "wrong": 150,
    "why": 110,
    "about": 90,
    "words": 80,
}
LONGEST_OTHER = 400
CIRCLE = 100  # characters. A text that says the last ones for the third time goes round in circles
# Ways to get a reply that fits a schema. Not every provider knows the first one.
METHODS = ("json_schema", "function_calling", "json_mode")


@dataclass(frozen=True)
class Model:
    """A model, and how to reach it."""

    provider: str  # an id in catalog.json
    name: str
    address: str = ""  # of an API like OpenAI's. Claude, OpenAI and Ollama have ways of their own
    key: str = field(default="", repr=False)  # so that no log shows it
    small: bool = False  # it has little room for text
    parallel: int = 4  # how many researchers may ask it at the same time
    home: bool = False  # it runs on the owner's own computers, so no text leaves them
    thinks: bool = False  # in Ollama: a model that can't think refuses to be asked to
    ponders: bool = True  # if it can, let it think before it searches and writes
    effort: str = ""  # how much to think, for providers where that can be set
    options: tuple[tuple[str, float], ...] = ()  # in Ollama: how to pick the next word

    @property
    def label(self) -> str:
        return f"{self.provider}: {self.name}"


Odds = dict[str, float]  # word -> how likely it is


class LLM(Protocol):
    small: bool  # as in Model
    parallel: int
    judges: bool  # whether it can tell how sure it is (`odds`)

    async def decide(self, schema: type[BaseModel], system: str, user: str, data: dict) -> dict: ...
    async def act(self, messages: list[AnyMessage], tools: list, data: dict) -> AIMessage: ...
    def write(self, system: str, user: str, data: dict) -> AsyncIterator[str | None]:
        """Yields a text in pieces. None means that it starts over."""

    async def odds(
        self,
        system: str,
        questions: list[str],
        tell: Callable[[int, Odds], None] | None = None,
        words: tuple[str, ...] = ("yes", "no"),
    ) -> list[Odds]:
        """How likely each of these words is as the answer to each question. Together that makes 1,
        or nothing if the model said something else. `tell` hears of each question at once."""


def check_stop(message: AIMessage) -> None:
    meta = message.response_metadata
    reason = meta.get("stop_reason") or meta.get("finish_reason") or meta.get("done_reason")
    if reason in ("refusal", "content_filter"):
        raise ModelRefusedError("The model declined this request. Try rewording your question.")
    if reason in ("max_tokens", "length"):
        raise ModelCutOffError("The model ran out of room before it finished.")
    if reason == "schema_enforcement_failed":
        raise ModelOutputError("The model's reply did not fit the expected format.")


class ChatLLM:
    """Claude, OpenAI, Ollama or a provider with an API like OpenAI's, through LangChain."""

    def __init__(self, model: Model):
        self.small, self.parallel = model.small, model.parallel
        self.judges = model.provider == "ollama" and model.small
        # Whoever is at work may ask at any time, and waits here for a turn.
        self.turn = asyncio.Semaphore(model.parallel)
        self.model = build_chat_model(model)
        self.free_model = self.model  # for replies that no schema constrains
        self.methods = list(METHODS if model.address else METHODS[:1])
        if model.thinks and model.ponders:
            # Some local models, such as qwen3:4b, always think. Ollama only separates the thoughts
            # from the answer when thinking is on; otherwise they would end up in the report.
            self.free_model = self.model.model_copy(update={"reasoning": True})
        if self.judges:
            one_word = {"num_predict": 1, "logprobs": True, "top_logprobs": 10}
            self.judge = self.free_model.model_copy(update=one_word)

    async def decide(self, schema, system, user, data):
        # Thinking takes a local model minutes. Rulings on contradictions are wrong without it, but
        # reviews and fact checks get no better.
        async with self.turn:
            if schema is Ruling and self.free_model is not self.model:
                try:
                    return await self._fill_in(self.free_model, schema, system, user)
                except ModelOutputError:
                    pass  # it spent all its room on thinking, so it has to answer directly
            return await self._fill_in(self.model, schema, system, user)

    async def odds(self, system, questions, tell=None, words=("yes", "no")):
        # It says one word, and Ollama tells how likely "yes" and "no" were. That takes half a
        # second, and it separates true from false better than a form does: there, a model that
        # would like to say something else has to take a word that is allowed.
        found, answer = [], thought(WEIGHED, "Answer:")
        async with self.turn:  # one for all, because Ollama only remembers how the last one began
            for question in questions:
                messages = [SystemMessage(system), HumanMessage(question), answer]
                found.append(chances(await self.judge.ainvoke(messages), words))
                if tell:
                    tell(len(found) - 1, found[-1])
        return found

    async def _fill_in(self, model, schema, system, user):
        while True:
            method, extra = self.methods[0], ""
            if method == "json_mode":  # which only promises that it is JSON
                extra = "\n\nReply with one JSON object that fits this JSON schema:\n"
                extra += json.dumps(schema.model_json_schema())
            form = bounded(schema.model_json_schema()) if self.judges else schema
            runnable = model.with_structured_output(form, method=method, include_raw=True)
            messages = [SystemMessage(system + extra), HumanMessage(user)]
            if model is not self.free_model and not issubclass(schema, JUDGING):
                messages = [SystemMessage(system + ONE_LINE), HumanMessage(user), thought(FORM)]
            try:
                result = await runnable.ainvoke(messages)
                break
            except Exception as error:
                if getattr(error, "status_code", None) not in (400, 422) or len(self.methods) == 1:
                    raise
                self.methods.pop(0)  # this provider can't do it, now or later
        check_stop(result["raw"])
        parsed = result["parsed"]
        if not isinstance(parsed, BaseModel):
            parsed = salvage(result["raw"].text, schema)
        if parsed is None:
            raise ModelOutputError("The model's reply did not fit the expected format.")
        filled = parsed.model_dump()
        return finished("", filled) if self.judges else filled

    async def act(self, messages, tools, data):
        async with self.turn:
            reply = await self.free_model.bind_tools(tools).ainvoke(messages)
        check_stop(reply)
        return reply

    async def write(self, system, user, data):
        ready = ANSWERING if "follow_up" in data else READY
        async with self.turn, aclosing(self._write(system, user, ready)) as parts:
            async for part in parts:
                yield part

    async def _write(self, system, user, ready):
        messages, thoughts = [SystemMessage(system), HumanMessage(user)], []
        if self.free_model is not self.model:
            thoughts = [thought(ready)]
        for last_try in (False, True):
            full, spoken, said = None, Spoken(), ""
            async with aclosing(self.free_model.astream([*messages, *thoughts])) as stream:
                async for chunk in stream:
                    full = chunk if full is None else full + chunk
                    if text := spoken.add(chunk.text):
                        said += text
                        yield text
                        if "</think>" in said:  # it was still thinking, and all of that was no text
                            yield None
                            said = said.rpartition("</think>")[2].lstrip()
                            yield said
                        if self.small and (end := in_circles(said)):
                            yield None
                            yield said[:end]
                            return
            if full is None:
                raise ModelOutputError("The model returned nothing.")
            try:
                check_stop(full)
                return
            except ModelCutOffError:
                more = full.additional_kwargs.get("reasoning_content", "")
                if not more or last_try:
                    raise
            # A local model used up its room on thinking, and at temperature 0 it would do so again.
            # It goes on where the last message ends: behind its own thoughts, so it has to write.
            thoughts = [thought(more[-LAST_THOUGHTS:])]
            yield None


def thought(text: str, said: str = "") -> AIMessage:
    """A last message that a local model goes on from, as if it had thought and said this itself."""
    return AIMessage(said, additional_kwargs={"reasoning_content": text})


def chances(reply: AIMessage, words: tuple[str, ...]) -> Odds:
    """How likely each of the words was as the first one of a reply, or nothing if none was."""

    def meant(token: str) -> str | None:  # a longer word comes in pieces
        start = token.strip().lower()
        return next((word for word in words if start and word.startswith(start)), None)

    weight = dict.fromkeys(words, 0.0)
    first = next(iter(reply.response_metadata.get("logprobs") or []), None)
    for option in first.top_logprobs if first else []:
        if word := meant(option.token):
            weight[word] += math.exp(option.logprob)
    if (known := sum(weight.values())) > 0.1:
        return {word: value / known for word, value in weight.items()}
    # An older Ollama only tells the word itself.
    said = meant(reply.text)
    return dict.fromkeys(words, 0.0) | {said: 1.0} if said else {}


def in_circles(text: str) -> int:
    """If a text has begun to repeat itself without end, how much of it is worth keeping."""
    tail = text[-CIRCLE:]
    if len(text) < 4 * CIRCLE or text.count(tail) < 3:
        return 0
    start = text.find(tail)
    once = text.find(tail, start + 1)  # the first round ends about here
    ends = [m.end() for m in re.finditer(r"[.!?\]](?=\s)|\n", text) if m.end() <= once]
    return ends[-1] if ends else once


def bounded(form: dict) -> dict:
    """A JSON schema with a limit for the length of each text."""

    def limit(name: str, part):
        if isinstance(part, list):
            return [limit(name, item) for item in part]
        if not isinstance(part, dict):
            return part
        inside = {key: key if "properties" in (name, key) else name for key in part}
        part = {key: limit(inside[key], value) for key, value in part.items()}
        if part.get("type") == "string" and not {"enum", "const"} & part.keys():
            part.setdefault("maxLength", LONGEST.get(name, LONGEST_OTHER))
        return part

    return {key: limit(key, value) for key, value in form.items()}


def finished(name: str, part):
    """A filled-in form in which no text breaks off in the middle of a word or a thought."""
    if isinstance(part, dict):
        return {key: finished(key, value) for key, value in part.items()}
    if isinstance(part, list):
        return [finished(name, item) for item in part]
    if not isinstance(part, str) or len(part) < LONGEST.get(name, LONGEST_OTHER):
        return part
    ends = [m.end() for m in re.finditer(r"[.!?](?=\s)", part) if m.end() > len(part) / 3]
    return part[: ends[-1]] if ends else f"{part.rpartition(' ')[0]}…"


def salvage(text: str, schema: type[BaseModel]) -> BaseModel | None:
    """The object in a reply that has more around it, such as thoughts or a code fence."""
    text = text.rpartition("</think>")[2]
    start, end = text.find("{"), text.rfind("}")
    try:
        return schema.model_validate_json(text[start : end + 1]) if start >= 0 else None
    except ValidationError:
        return None


class Spoken:
    """Leaves out the thoughts that some servers put in front of the answer, inside <think> tags."""

    def __init__(self):
        self.start, self.thinking = "", None  # None: too early to tell

    def add(self, text: str) -> str:
        """What the reader may see of the next piece."""
        if self.thinking is False:
            return text
        self.start += text
        begin = self.start.lstrip()
        if self.thinking is None:
            if "<think>".startswith(begin[:7]) and len(begin) < 7:
                return ""
            self.thinking = begin.startswith("<think>")
        if self.thinking and "</think>" not in self.start:
            return ""
        self.thinking, text = False, self.start.rpartition("</think>")[2]
        return text.lstrip() if text != self.start else text


def build_chat_model(model: Model):
    # Imported here so that only the chosen provider's SDK is loaded.
    if model.provider == "anthropic":
        from langchain_anthropic import ChatAnthropic

        more: dict = {"api_key": model.key} if model.key else {}
        if not re.search(r"claude-3|-4-[0-5]\b", model.name):  # older ones can't think like this
            more["thinking"] = {"type": "adaptive"}
            more["output_config"] = {"effort": model.effort or "medium"}
        if re.match(r"claude-(opus-5|sonnet-5-[56]|fable-5)", model.name):
            # If a safety classifier declines, Anthropic retries on a permitted fallback model.
            more["betas"] = ["server-side-fallback-2026-07-01"]
            more["model_kwargs"] = {"fallbacks": "default"}
        # Without streaming, long replies would risk an HTTP timeout.
        return ChatAnthropic(model=model.name, max_tokens=32_000, streaming=True, **more)
    if model.provider != "ollama":
        from langchain_openai import ChatOpenAI

        if not model.address:
            return ChatOpenAI(model=model.name, api_key=model.key, stream_usage=True)
        return ChatOpenAI(
            model=model.name,
            api_key=model.key or "none",  # a server of one's own may not ask for one
            base_url=model.address,
            stream_usage=True,
            use_responses_api=False,
            **({"reasoning_effort": model.effort} if model.effort else {}),
            max_retries=6,  # free use has a limit per minute, so it may have to wait for the next
        )
    from langchain_ollama import ChatOllama

    if not model.small:  # it runs on Ollama's own computers
        return ChatOllama(model=model.name, reasoning=False if model.thinks else None)
    return ChatOllama(
        model=model.name,
        num_ctx=8192,
        num_predict=4096,  # a small model can otherwise think in circles without end
        reasoning=False if model.thinks else None,
        **{"temperature": 0, **dict(model.options)},
    )


class DemoLLM:
    """No LLM: fixed rules that copy sentences from real search results.

    It exercises every part of the graph for free, and it is what the tests run on.
    """

    small, parallel, judges = False, 4, False

    async def decide(self, schema, system, user, data):
        return getattr(self, f"_{schema.__name__.lower()}")(data)

    def _plan(self, data):
        q = data["question"].rstrip("?. ")
        angles = [
            (q, "Covers the question directly"),
            (f"{q}: evidence and examples", "Looks for concrete support"),
            (f"{q}: limitations and criticism", "Looks for the other side"),
        ]
        if data["feedback"]:
            angles.insert(1, (f"{q}: {data['feedback']}", "Added from your feedback"))
        return {
            "questions": [{"question": a, "why": w} for a, w in angles[: data["max_questions"]]]
        }

    def _extraction(self, data):
        wanted, found = set(terms(data["question"])), []
        for source_id, item in data["evidence"].items():
            sentences = re.split(r"(?<=[.!?])\s+|\n+", item["text"])
            sentences = [s.strip() for s in sentences if 60 <= len(s.strip()) <= 320]
            if not sentences:
                continue
            best = max(sentences, key=lambda s: len(wanted & set(terms(s))))
            overlap = len(wanted & set(terms(best)))
            if overlap:
                found.append((overlap, source_id, best))
        found.sort(key=lambda f: -f[0])
        return {
            "findings": [
                {"claim": s, "quote": s, "source": i, "confidence": "high" if n > 2 else "medium"}
                for n, i, s in found[:3]
            ]
        }

    def _review(self, data):
        seen, judged = set(), []
        for f in data["findings"]:
            reason, verdict = "Repeats another finding", "leave_out"
            if f["claim"] not in seen:
                reason, verdict = "Says something new", "use"
            judged.append({"finding_id": f["id"], "reason": reason, "verdict": verdict})
            seen.add(f["claim"])
        answered = {f["question_id"] for f in data["findings"]}
        gaps = [
            {"question": f"{q['question']} overview", "why": "The first search found nothing"}
            for q in data["questions"]
            if q["id"] not in answered
        ]
        return {
            "findings": judged,
            "assessment": f"{len(answered)} of {len(data['questions'])} questions have evidence.",
            "gaps": gaps,
        }

    def _comparison(self, data):
        pairs = []
        for one, other in combinations(data["findings"], 2):
            a, b = set(terms(one["claim"])), set(terms(other["claim"]))
            # Years aside: two sources may well speak of different ones.
            figures = [set(re.findall(r"\b(?!(?:19|20)\d\d\b)\d+", " ".join(w))) for w in (a, b)]
            shared = a & b - figures[0]
            if all(figures) and figures[0].isdisjoint(figures[1]) and len(shared) >= 4:
                about = " ".join(sorted(shared, key=one["claim"].lower().index)[:4])
                pair = {"first_id": one["id"], "second_id": other["id"], "about": about}
                pair |= {"question": f"{about}: which figures are right"}
                pairs.append(pair | {"reason": "Other figures.", "verdict": "contradiction"})
        return {"contradictions": pairs}

    def _stances(self, data):  # these rules can't tell
        return {"findings": []}

    def _ruling(self, data):
        first, second = (f.get("date") or "" for f in data["sides"])
        if not first or not second or first == second:
            return {"reason": "These rules only compare dates.", "verdict": "unclear"}
        return {"reason": "It is newer.", "verdict": "first" if first > second else "second"}

    async def act(self, messages, tools, data):
        task = data["question"]
        results = [m for m in messages if isinstance(m, ToolMessage)]
        calls = []
        if not results:
            calls = [("web_search", {"query": task}), ("search_documents", {"query": task})]
        elif len(results) <= 2:
            urls = re.findall(r"^URL: (https?://\S+)", results[0].text, re.M)
            calls = [("read_page", {"url": u}) for u in urls[:2]]
        return AIMessage(
            "", tool_calls=[{"name": n, "args": a, "id": uuid4().hex} for n, a in calls]
        )

    def _factcheck(self, data):
        return {"checks": []}  # the rules only copy quotes, so code checks are enough

    async def write(self, system, user, data):
        if "follow_up" in data:
            wanted = set(terms(data["follow_up"]))
            scored = [(len(wanted & set(terms(f["claim"]))), f) for f in data["findings"]]
            score, best = max(scored, key=lambda s: s[0])
            number = {s["url"]: s["n"] for s in data["sources"]}
            yield (
                f"{best['claim']} [{number[best['url']]}]"
                if score
                else ("The evidence gathered for this report does not answer that.")
            )
            return
        number = {s["url"]: s["n"] for s in data["sources"]}
        cite = lambda f: f"{f['claim']} [{number[f['url']]}]"  # noqa: E731
        yield f"## Short answer\n\n{cite(data['findings'][0])}\n\n"
        for q in data["questions"]:
            points = [f for f in data["findings"] if f["question_id"] == q["id"]]
            if points:
                yield f"## {q['question']}\n\n"
                for f in points:
                    yield f"- {cite(f)}\n"
                yield "\n"
        if data["disagreements"]:
            yield "## Where sources disagree\n\n"
            for d in data["disagreements"]:
                yield "- " + " ".join(f"{s['claim']} [{s['n']}]" for s in d["sides"]) + "\n"
            yield "\n"
        if data["gaps"]:
            yield "## Open questions\n\n"
            for g in data["gaps"]:
                yield f"- {g['question']}\n"


def build_llm(model: Model) -> LLM:
    return DemoLLM() if model.provider == "demo" else ChatLLM(model)
