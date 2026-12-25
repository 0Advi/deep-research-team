"""One small interface over every model provider.

Nodes ask for three things: a decision that fits a schema, the next step in a tool loop, or
streamed prose. `data` carries the same facts as the prompt in structured form; only the
rule-based demo uses it.
"""

import re
from collections.abc import AsyncIterator
from itertools import combinations
from typing import Protocol
from uuid import uuid4

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from pydantic import BaseModel

from .config import Settings
from .errors import ModelCutOffError, ModelOutputError, ModelRefusedError
from .library import terms
from .schemas import Ruling

LAST_THOUGHTS = 6_000  # characters. They often end in a draft of the answer


class LLM(Protocol):
    async def decide(self, schema: type[BaseModel], system: str, user: str, data: dict) -> dict: ...
    async def act(self, messages: list[AnyMessage], tools: list, data: dict) -> AIMessage: ...
    def write(self, system: str, user: str, data: dict) -> AsyncIterator[str | None]:
        """Yields a text in pieces. None means that it starts over."""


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
    """Claude, OpenAI or Ollama, through LangChain."""

    def __init__(self, settings: Settings):
        self.model = build_chat_model(settings)
        self.free_model = self.model  # for replies that no schema constrains
        if settings.llm_provider == "ollama":
            # Some local models, such as qwen3:4b, always think. Ollama only separates the thoughts
            # from the answer when thinking is on; otherwise they would end up in the report.
            self.free_model = self.model.model_copy(update={"reasoning": True})

    async def decide(self, schema, system, user, data):
        # Thinking takes a local model minutes. Rulings on contradictions are wrong without it, but
        # reviews and fact checks get no better.
        if schema is Ruling and self.free_model is not self.model:
            try:
                return await self._fill_in(self.free_model, schema, system, user)
            except ModelOutputError:
                pass  # it spent all its room on thinking, so it has to answer directly
        return await self._fill_in(self.model, schema, system, user)

    async def _fill_in(self, model, schema, system, user):
        runnable = model.with_structured_output(schema, method="json_schema", include_raw=True)
        result = await runnable.ainvoke([SystemMessage(system), HumanMessage(user)])
        check_stop(result["raw"])
        if result["parsed"] is None:
            raise ModelOutputError("The model's reply did not fit the expected format.")
        return result["parsed"].model_dump()

    async def act(self, messages, tools, data):
        reply = await self.free_model.bind_tools(tools).ainvoke(messages)
        check_stop(reply)
        return reply

    async def write(self, system, user, data):
        messages = [SystemMessage(system), HumanMessage(user)]
        while True:
            full = None
            async for chunk in self.free_model.astream(messages):
                full = chunk if full is None else full + chunk
                if chunk.text:
                    yield chunk.text
            if full is None:
                raise ModelOutputError("The model returned nothing.")
            try:
                check_stop(full)
                return
            except ModelCutOffError:
                thoughts = full.additional_kwargs.get("reasoning_content", "")
                if not thoughts or len(messages) > 2:
                    raise
            # A local model used up its room on thinking, and at temperature 0 it would do so again.
            # It goes on where the last message ends: behind its own thoughts, so it has to write.
            last = {"reasoning_content": thoughts[-LAST_THOUGHTS:]}
            messages.append(AIMessage("", additional_kwargs=last))
            yield None


def build_chat_model(settings: Settings):
    # Imported here so that only the chosen provider's SDK is loaded.
    if settings.llm_provider == "anthropic":
        from langchain_anthropic import ChatAnthropic

        return ChatAnthropic(
            model=settings.model,
            max_tokens=32_000,
            streaming=True,  # long replies would otherwise risk an HTTP timeout
            thinking={"type": "adaptive"},
            output_config={"effort": settings.llm_effort},
            # If a safety classifier declines, Anthropic retries on a permitted fallback model.
            betas=["server-side-fallback-2026-07-01"],
            model_kwargs={"fallbacks": "default"},
        )
    if settings.llm_provider == "openai":
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(model=settings.model, stream_usage=True)
    from langchain_ollama import ChatOllama

    return ChatOllama(
        model=settings.model,
        num_ctx=8192,
        num_predict=4096,  # a small model can otherwise think in circles without end
        reasoning=False,
        temperature=0,
    )


class DemoLLM:
    """No LLM: fixed rules that copy sentences from real search results.

    It exercises every part of the graph for free, and it is what the tests run on.
    """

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


def build_llm(settings: Settings) -> LLM:
    return DemoLLM() if settings.llm_provider == "demo" else ChatLLM(settings)


def build_research_llm(settings: Settings) -> LLM | None:
    """The researchers' own model, if one is set."""
    if settings.llm_provider == "demo" or not settings.research_model:
        return None
    return build_llm(settings.model_copy(update={"llm_model": settings.research_model}))
