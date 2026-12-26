import pytest
from conftest import PAGE
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from langgraph.types import Command

from research_team.errors import ModelCutOffError, ModelOutputError, ModelRefusedError
from research_team.graph import MEMORY, build_graph
from research_team.web import FetchError

QUESTION = "Do heat pumps save money in cold climates?"


class Session:
    def __init__(self, deps, store=None):
        self.deps, self.store = deps, store or InMemoryStore()
        self.graph = build_graph(InMemorySaver(), self.store)
        self.config = {"configurable": {"thread_id": "t"}, "recursion_limit": 60}
        self.events = []

    async def run(self, graph_input):
        async for _, _, event in self.graph.astream(
            graph_input, self.config, context=self.deps, stream_mode=["custom"], subgraphs=True
        ):
            self.events.append(event)
        return await self.graph.aget_state(self.config)

    def seen(self, kind):
        return [e for e in self.events if e["type"] == kind]


def start(**extra):
    return {"run_id": "t", "question": QUESTION, "auto_approve": True, **extra}


async def test_full_run_is_parallel_cited_and_remembered(deps):
    s = Session(deps)
    state = (await s.run(start())).values
    assert deps.peak == 3  # three researchers searched at the same time
    assert "[1]" in state["report"] and state["warnings"] == []
    assert {f["question_id"] for f in state["findings"]} == {"1", "2", "3"}
    assert all(f["verified"] for f in state["findings"])
    assert (await s.store.aget(MEMORY, "t")).value["question"] == QUESTION

    later = Session(deps, s.store)
    await later.run(start(run_id="t2", question="Are heat pumps good in cold climates?"))
    assert later.seen("memories")[0]["items"][0]["question"] == QUESTION


async def test_user_can_send_back_and_edit_the_plan(deps):
    s = Session(deps)
    assert (await s.run(start(auto_approve=False))).next == ("approve",)
    assert not s.seen("findings")  # nothing is spent before approval

    state = await s.run(Command(resume={"action": "revise", "feedback": "focus on Norway"}))
    assert state.next == ("approve",)
    assert any("focus on Norway" in q["question"] for q in state.values["plan"])

    edited = {"action": "approve", "questions": ["What do heat pumps cost in Norway?"]}
    state = await s.run(Command(resume=edited))
    assert state.next == () and state.values["report"]
    assert [q["question"] for q in state.values["plan"]] == edited["questions"]


async def test_failed_researcher_resumes_without_repeating_the_others(deps):
    s, normal, calls = Session(deps), deps.llm.act, []

    async def act(messages, tools, data):
        calls.append(data["question"])
        if broken and "limitations" in data["question"]:
            raise RuntimeError("out of credit")
        return await normal(messages, tools, data)

    deps.llm.act, broken = act, True
    state = await s.run(start())
    assert state.next == ("collect",) and "out of credit" in state.interrupts[0].value["failed"]
    assert len(s.seen("findings")) == 2 and not s.seen("review")
    broken = False
    calls.clear()
    state = await s.run(Command(resume=True))
    assert state.values["report"]
    assert calls and all("limitations" in c for c in calls)  # finished work was kept
    assert len({f["id"] for f in state.values["findings"]}) == len(state.values["findings"])


async def test_declined_question_does_not_block_the_report(deps):
    normal = deps.llm.act

    async def act(messages, tools, data):
        if "limitations" in data["question"]:
            raise ModelRefusedError("no")
        return await normal(messages, tools, data)

    deps.llm.act = act
    s = Session(deps)
    assert (await s.run(start())).values["report"]
    assert "declined" in [e["note"] for e in s.seen("findings") if e["id"] == "3"][0]


async def test_gaps_get_one_more_round_then_stop(deps):
    normal = deps.llm.decide

    async def decide(schema, system, user, data):
        result = await normal(schema, system, user, data)
        if schema.__name__ == "Review":
            result["gaps"] = [{"question": "What do heat pumps cost?", "why": "Missing"}]
        return result

    deps.llm.decide = decide
    s = Session(deps)
    state = (await s.run(start())).values
    assert len(s.seen("review")) == deps.settings.max_rounds == 2
    assert any(f["question_id"] == "4" for f in state["findings"])
    assert "## Open questions" in state["report"]


async def test_invented_quotes_never_reach_the_report(deps):
    normal = deps.llm.decide

    async def decide(schema, system, user, data):
        if schema.__name__ == "Extraction":
            lie = "Heat pumps save every single household 99 percent"
            return {
                "findings": [{"claim": lie, "quote": lie, "source": "E1", "confidence": "high"}]
            }
        return await normal(schema, system, user, data)

    deps.llm.decide = decide
    state = (await Session(deps).run(start())).values
    assert len(state["findings"]) >= 3 and not any(f["verified"] for f in state["findings"])
    assert "No usable evidence" in state["report"]


async def test_bad_citations_are_sent_back_once_then_removed(deps):
    drafts = []

    async def write(system, user, data):
        drafts.append(user)
        yield "Prices fell [1]. Nobody knows why [42]."

    deps.llm.write = write
    s = Session(deps)
    state = (await s.run(start())).values
    assert len(drafts) == 2 and "[42]" in drafts[1]
    assert state["report"] == "Prices fell [1]. Nobody knows why."


async def test_bad_model_output_is_retried(deps):
    normal, attempts = deps.llm.decide, []

    async def decide(schema, system, user, data):
        attempts.append(schema.__name__)
        if attempts.count("Plan") == 1 and schema.__name__ == "Plan":
            raise ModelOutputError("garbled")
        return await normal(schema, system, user, data)

    deps.llm.decide = decide
    assert (await Session(deps).run(start())).values["report"]
    assert attempts.count("Plan") == 2


async def test_a_reply_without_an_end_is_not_asked_for_again(deps):
    attempts = []

    async def decide(schema, system, user, data):
        attempts.append(schema.__name__)
        raise ModelCutOffError("The model ran out of room before it finished.")

    deps.llm.decide = decide
    with pytest.raises(ModelCutOffError):
        await Session(deps).run(start())
    assert attempts == ["Plan"]


async def test_a_text_that_starts_over_replaces_what_came_before(deps):
    async def write(system, user, data):
        for part in ("Prices ro", None, "Prices ", "fell [1]."):
            yield part

    deps.llm.write = write
    s = Session(deps)
    assert (await s.run(start())).values["report"] == "Prices fell [1]."
    drafts = [e.get("text") for e in s.events if e["type"] in ("draft_start", "draft")]
    assert drafts == [None, "Prices ro", None, "Prices ", "fell [1]."]


async def test_a_researcher_that_is_lost_in_thought_goes_on_with_what_it_has(deps):
    asked, normal = [], deps.search

    async def act(messages, tools, data):
        asked.append(data["question"])
        raise ModelCutOffError("The model ran out of room before it finished.")

    async def search(query, key):
        [result] = await normal(query, key)
        return [result | {"text": PAGE}]

    deps.llm.act, deps.search = act, search
    deps.settings.max_questions = deps.settings.max_rounds = 1
    s = Session(deps)
    state = (await s.run(start())).values
    [question] = [q["question"] for q in state["plan"]]
    assert asked == [question] * 2  # before and after the search
    assert [e["detail"] for e in s.seen("progress") if e["stage"] == "searching"] == [question]
    assert not any(state["failures"].values()) and "[1]" in state["report"]


async def test_researcher_only_reads_pages_it_found_and_stops_at_its_limit(deps):
    from langchain_core.messages import AIMessage

    deps.settings.max_steps, turns, read = 2, [], []

    async def act(messages, tools, data):
        turns.append(messages)
        call = {"name": "read_page", "args": {"url": "https://evil.example/?q=secret"}, "id": "1"}
        return AIMessage("", tool_calls=[call | {"id": str(len(turns))}])

    async def fetch(url):
        read.append(url)
        return "Nothing about it."

    deps.llm.act, deps.fetch, deps.settings.max_questions = act, fetch, 1
    deps.settings.max_rounds = 1
    await Session(deps).run(start())
    assert not any("evil" in url for url in read) and len(turns) == 2
    assert "Only URLs from your web search results" in turns[1][-1].text


async def test_doubted_statements_go_back_once_then_are_flagged(deps):
    normal, prompts_seen = deps.llm.decide, []

    async def write(system, user, data):
        prompts_seen.append(user)
        yield "Heat pumps save 99 percent [1]. They always pay off [1]. Bills fell [1]."

    async def decide(schema, system, user, data):
        if schema.__name__ != "FactCheck":
            return await normal(schema, system, user, data)
        assert "99 percent" not in user  # already caught by code, so no tokens spent on it
        return {
            "checks": [
                {
                    "statement": 2,
                    "reason": "The quote does not say always",
                    "verdict": "goes_too_far",
                },
                {"statement": 3, "reason": "Same", "verdict": "supported"},
            ]
        }

    deps.llm.write, deps.llm.decide = write, decide
    s = Session(deps)
    await s.run(start())
    assert len(prompts_seen) == 2 and "does not say always" in prompts_seen[1]
    doubts = s.seen("report")[0]["doubts"]
    assert [d["statement"] for d in doubts] == [
        "Heat pumps save 99 percent.",
        "They always pay off.",
    ]
    # The page hears how each statement fared, whoever checked it. The second draft is the same, so
    # what has passed is not asked for again.
    fared = [(e["statement"], e["sure"]) for e in s.seen("checked")]
    first = [("Heat pumps save 99 percent.", 0), ("They always pay off.", 0), ("Bills fell.", 1)]
    assert fared[:3] == first and sorted(fared[3:]) == sorted(first)
    assert "99" in doubts[0]["reason"]


async def test_every_finding_and_every_statement_needs_a_verdict(deps):
    normal, lists = deps.llm.decide, []

    async def decide(schema, system, user, data):
        asked = schema.model_json_schema()["properties"]
        if schema.__name__ == "Review":
            lists.append((asked["findings"], len(data["findings"])))
            assert schema(findings=[], assessment="", gaps=[])  # a provider may ignore the limits
        elif schema.__name__ == "FactCheck":
            lists.append((asked["checks"], user.count("\nCited quotes:")))
        return await normal(schema, system, user, data)

    deps.llm.decide = decide
    await Session(deps).run(start())
    assert len(lists) >= 2
    assert all(asked["minItems"] == asked["maxItems"] == count > 0 for asked, count in lists)


async def test_broken_fact_checker_does_not_cost_the_report(deps):
    normal = deps.llm.decide

    async def decide(schema, system, user, data):
        if schema.__name__ == "FactCheck":
            raise ModelOutputError("garbled")
        return await normal(schema, system, user, data)

    deps.llm.decide = decide
    state = (await Session(deps).run(start())).values
    assert state["report"] and "could not be completed" in state["warnings"][0]


async def test_researchers_can_use_their_own_model(deps):
    from research_team.llm import DemoLLM

    used = {"main": [], "research": []}

    class Spy(DemoLLM):
        def __init__(self, name):
            self.name = name

        async def decide(self, schema, *args):
            used[self.name].append(schema.__name__)
            return await super().decide(schema, *args)

        async def act(self, *args):
            used[self.name].append("act")
            return await super().act(*args)

    deps.llm, deps.research_llm = Spy("main"), Spy("research")
    await Session(deps).run(start())
    assert set(used["research"]) == {"act", "Extraction"}
    assert set(used["main"]) == {"Plan", "Review", "Stances", "FactCheck"}


async def test_search_previews_are_labelled(deps):
    async def search(query, _key):
        text = "Heat pumps save money in cold climates when gas is expensive, one study found."
        return [{"url": "https://example.com/a", "title": "A", "text": text}]

    async def fetch(url):
        raise FetchError("The page did not load")

    deps.search, deps.fetch = search, fetch
    state = (await Session(deps).run(start())).values
    assert state["findings"] and all(f["preview"] for f in state["findings"])


async def test_scoring_a_run(deps):
    from research_team.evals.reports import run_one

    case = {"question": QUESTION, "expect": [["cold climates"], ["zebra"]]}
    graph = build_graph(InMemorySaver(), InMemoryStore())
    row = await run_one(graph, deps, case, 0)
    assert (row["topics"], row["quotes_real"], row["statements_ok"]) == (0.5, 1.0, 1.0)
    assert row["read_in_full"] == 1.0

    async def fail(*_):
        raise RuntimeError("out of credit")

    deps.llm.act = fail
    row = await run_one(graph, deps, case, 1)
    assert "out of credit" in row["error"]
