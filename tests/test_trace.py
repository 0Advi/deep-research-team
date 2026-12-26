"""The recording of a run: what is kept, what the page gets, and what goes to a collector."""

import json

import httpx
import pytest
from conftest import PAGE
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from test_api import follow
from test_graph import QUESTION, Session
from test_graph import start as beginning

from research_team import trace
from research_team.llm import DemoLLM
from research_team.trace import Recorder, Traces, otlp
from research_team.web import FetchError

USED = {"input_tokens": 30, "output_tokens": 5, "total_tokens": 35}


class Speaking(DemoLLM):
    """The rules, but each form and each text also takes a call of a real chat model."""

    async def _call(self, system, user, answer="Fine."):
        reply = AIMessage(answer, usage_metadata=USED, response_metadata={"done_reason": "stop"})
        messages = [SystemMessage(system), HumanMessage(user)]
        await FakeMessagesListChatModel(responses=[reply]).ainvoke(messages)

    async def decide(self, schema, system, user, data):
        await self._call(system, user, f"A {schema.__name__}")
        return await super().decide(schema, system, user, data)

    async def write(self, system, user, data):
        await self._call(system, user, "A report")
        async for text in super().write(system, user, data):
            yield text


async def recorded(deps, **extra):
    session, recorder = Session(deps), Recorder()
    session.config["callbacks"] = [recorder]
    session.deps = recorder.watch(deps)
    await session.run(beginning(**extra))
    return recorder.finished()


async def test_every_step_model_call_search_and_page_is_on_the_record(deps):
    deps.llm = Speaking()
    spans = await recorded(deps)
    steps = [s["name"] for s in spans if s["kind"] == "step"]
    assert steps[0] == "plan" and steps[-2:] == ["write", "fact_check"]
    assert {s["lane"] for s in spans if s["who"] == "round"} == {"1", "2", "3"}
    assert {s["who"] for s in spans} == {"plan", "round", "review", "write", "check"}
    calls = [s for s in spans if s["kind"] == "model"]
    assert {s["said"] for s in calls} >= {"A Plan", "A Extraction", "A Review", "A report"}
    assert all((s["input"], s["output"], s["ended"]) == (30, 5, "stop") for s in calls)
    assert QUESTION in calls[0]["asked"][1]["text"]
    by_id = {s["id"]: s for s in spans}
    for span in spans:
        assert span["end"] >= span["start"]
        if span["kind"] != "step":  # it belongs to a step of the same researcher
            step = by_id[span["parent"]]
            assert step["kind"] == "step" and step["lane"] == span["lane"]
            assert step["start"] <= span["start"] and span["end"] <= step["end"] + 0.01
    searches = [s for s in spans if s["kind"] == "search"]
    pages = [s for s in spans if s["name"] == "read_page"]
    assert searches and pages
    assert searches[0]["asked"][0]["text"] in {s["asked"][0]["text"] for s in searches}
    assert "example.com" in searches[0]["said"] and pages[0]["said"].endswith("characters")


async def test_what_goes_wrong_is_recorded_with_its_reason(deps):
    async def closed(_):
        raise FetchError("The site answered with error 403")

    deps.fetch = closed
    pages = [s for s in await recorded(deps, quick=True) if s["name"] == "read_page"]
    assert pages and all("error 403" in s["error"] for s in pages)


async def test_a_pause_for_the_user_is_no_error(deps):
    spans = await recorded(deps, auto_approve=False)
    assert [s["name"] for s in spans if s["kind"] == "step"] == ["plan"]
    assert not any(s.get("error") for s in spans)


async def test_keys_never_get_into_the_recording(deps):
    deps.settings.tavily_api_key = "tvly-secret"
    assert "tvly-secret" not in json.dumps(await recorded(deps, quick=True))


def test_the_page_gets_the_time_line_and_then_the_words(deps, open_client):
    deps.llm = Speaking()
    with open_client() as client:
        run = client.post("/api/runs", json={"question": QUESTION, "auto_approve": True}).json()[
            "id"
        ]
        follow(client, run, "done")
        spans = client.get(f"/api/runs/{run}/trace").json()
        assert not any({"asked", "said", "thought"} & s.keys() for s in spans)
        assert [s["start"] for s in spans] == sorted(s["start"] for s in spans)
        assert next(s for s in spans if s["kind"] == "search")["brief"]
        call = next(s for s in spans if s["kind"] == "model")
        words = client.get(f"/api/runs/{run}/trace/{call['id']}").json()
        assert words["said"] == "A Plan" and QUESTION in words["asked"][1]["text"]
        assert client.get(f"/api/runs/{run}/trace/nothing").status_code == 404
        client.delete(f"/api/runs/{run}")
    assert Traces(deps.settings.data_dir / "traces.db").of_run(run) == []


# ---------- OpenTelemetry ----------


def attributes(span):
    return {a["key"]: next(iter(a["value"].values())) for a in span["attributes"]}


async def test_a_run_becomes_a_trace_by_the_conventions(deps):
    deps.llm = Speaking()
    spans = await recorded(deps, quick=True)
    run = {"id": "0af7651916cd43dd8448eb211c80319c", "question": QUESTION}
    body = otlp(run, spans)
    [scope] = body["resourceSpans"][0]["scopeSpans"]
    root, *rest = scope["spans"]
    assert root["name"] == "invoke_workflow deep research team" and "parentSpanId" not in root
    assert attributes(root)["gen_ai.agent.invocation.root"] is True
    ids = {s["spanId"] for s in scope["spans"]}
    assert len(ids) == len(scope["spans"]) and all(len(i) == 16 for i in ids)
    assert {s["traceId"] for s in scope["spans"]} == {run["id"]}
    assert all(s["parentSpanId"] in ids for s in rest)
    assert all(isinstance(s["startTimeUnixNano"], str) for s in scope["spans"])
    call = next(s for s in rest if s["name"].startswith("chat "))
    assert call["kind"] == 3 and attributes(call)["gen_ai.usage.input_tokens"] == "30"
    tool = next(s for s in rest if s["name"] == "execute_tool web_search")
    assert tool["kind"] == 1 and attributes(tool)["gen_ai.agent.name"] == "researcher"
    # What was asked and answered stays here, unless somebody allows it to leave.
    assert QUESTION not in json.dumps(body) and PAGE[:40] not in json.dumps(body)
    assert QUESTION in json.dumps(otlp(run, spans, contents=True))


@pytest.fixture
def collector(monkeypatch):
    """A collector that answers with these states, one after the other."""
    asked, states = [], [200]

    def answer(request):
        asked.append(request)
        return httpx.Response(states.pop(0) if len(states) > 1 else states[0])

    real = httpx.AsyncClient
    transport = httpx.MockTransport(answer)
    monkeypatch.setattr(trace.httpx, "AsyncClient", lambda **_: real(transport=transport))
    monkeypatch.setattr(trace.asyncio, "sleep", lambda _: nothing())
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector.example:4318/")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "Authorization=Bearer abc=,x-team=1")
    return asked, states


async def nothing():
    pass


RUN = {"id": "0af7651916cd43dd8448eb211c80319c", "question": QUESTION}
STEP = {"id": "a" * 32, "kind": "step", "name": "plan", "who": "plan", "lane": "", "parent": ""}
STEP |= {"start": 1.0, "end": 2.5}


async def test_a_collector_gets_the_trace_with_the_usual_variables(collector):
    asked, states = collector
    states[:] = [503, 200]
    assert await trace.export(RUN, [STEP])
    assert len(asked) == 2  # it was asked again after a moment
    assert str(asked[0].url) == "http://collector.example:4318/v1/traces"
    assert asked[0].headers["authorization"] == "Bearer abc=" and asked[0].headers["x-team"] == "1"
    assert asked[0].headers["content-type"] == "application/json"


async def test_a_collector_that_refuses_costs_nobody_a_report(collector, monkeypatch):
    asked, states = collector
    states[:] = [400]
    assert not await trace.export(RUN, [STEP])
    assert len(asked) == 1  # it would refuse the same thing again
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT")
    assert not await trace.export(RUN, [STEP]) and len(asked) == 1
