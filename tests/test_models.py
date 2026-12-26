import json
import os
import stat
import time
from dataclasses import replace
from types import SimpleNamespace

import httpx
import ollama
import pytest
from openai import BadRequestError

from research_team import models as models_module
from research_team.config import Settings
from research_team.errors import ModelSetupError
from research_team.llm import ChatLLM, DemoLLM, Model, Spoken, build_llm, salvage
from research_team.models import CATALOG, Models, checked_address, fit, full_name
from research_team.schemas import Ruling
from research_team.trial import PAGES, try_out

GB = 10**9
SIZES = {"qwen3:4b": 2.5 * GB, "llama3.2:3b": 2 * GB, "gemma3:4b": 3.3 * GB, "minilm:latest": 5e7}
ABLE = {
    "qwen3:4b": ["completion", "tools", "thinking"],
    "llama3.2:3b": ["completion", "tools"],
    "gemma3:4b": ["completion", "vision"],
    "minilm:latest": ["embedding"],
}


class FakeOllama:
    """Ollama's API as far as the app uses it, without a server."""

    def __init__(self):
        self.models, self.asked = ["qwen3:4b", "gemma3:4b", "minilm:latest"], []
        self.running, self.odd, self.version = True, False, "0.20.2"

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = json.loads(request.content) if request.content else {}
        self.asked.append((path, body))
        if not self.running:
            raise httpx.ConnectError("refused")
        if path == "/api/version":
            return httpx.Response(200, json={"version": self.version})
        if path == "/api/tags":
            listed = [{"model": m, "name": m, "size": int(SIZES[m])} for m in self.models]
            return httpx.Response(200, json={"models": listed})
        name = body["model"]
        if path == "/api/show" and name in self.models:
            if name == "gemma3:4b" and self.odd:
                return httpx.Response(500, json={"error": "damaged"})
            return httpx.Response(200, json={"capabilities": ABLE[name], "model_info": {}})
        if path == "/api/delete" and name in self.models:
            self.models.remove(name)
            return httpx.Response(200, json={"status": "success"})
        if path == "/api/pull" and name in SIZES:
            self.models.append(name)
            half = {"status": "pulling", "digest": "a", "total": 100, "completed": 50}
            steps = [{"status": "manifest"}, half, half | {"completed": 100}, {"status": "success"}]
            return httpx.Response(200, text="\n".join(map(json.dumps, steps)))
        return httpx.Response(404, json={"error": f"model '{name}' does not exist"})


@pytest.fixture
def server(monkeypatch):
    fake = FakeOllama()
    monkeypatch.setattr(
        Models,
        "client",
        lambda self, seconds=5: ollama.AsyncClient(transport=httpx.MockTransport(fake)),
    )
    monkeypatch.setattr(models_module, "memory", lambda: 8 * 2**30)
    return fake


@pytest.fixture
def client(open_client, server, monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    with open_client() as client:
        yield client


def answers(monkeypatch, reply):
    """Every request to a provider gets this reply. Returns the requests."""
    seen = []

    def answer(request):
        seen.append(request)
        return reply(request) if callable(reply) else reply

    make = lambda self: httpx.AsyncClient(transport=httpx.MockTransport(answer))  # noqa: E731
    monkeypatch.setattr(Models, "http", make)
    return seen


def test_the_page_learns_what_there_is_and_what_fits(client):
    shown = client.get("/api/models").json()
    assert (shown["team"], shown["researchers"], shown["times"]) == ("demo:rules", "", {})
    qwen, gemma, minilm = shown["local"]["models"]
    assert qwen["usable"] and qwen["fit"] == "good"
    assert not gemma["usable"] and gemma["fit"] == "tight"  # it can't use the search tools
    assert minilm["embeds"] and not minilm["usable"]
    assert "qwen3:4b" not in {m["name"] for m in shown["suggested"]}
    claude = next(p for p in shown["providers"] if p["id"] == "anthropic")
    assert not claude["ready"] and claude["key_page"].startswith("https://")


def test_one_damaged_model_does_not_hide_the_others(client, server):
    server.odd = True
    able = {m["name"]: m["usable"] for m in client.get("/api/models").json()["local"]["models"]}
    assert able == {"qwen3:4b": True, "gemma3:4b": False, "minilm:latest": False}


def test_without_ollama_the_page_still_works(client, server, monkeypatch):
    server.running = False
    monkeypatch.setattr(models_module, "start_command", lambda: [])
    assert client.get("/api/models").json()["local"] == {
        "running": False,
        "installed": False,
        "models": [],
    }
    reply = client.post("/api/models/ollama")
    assert reply.status_code == 422 and "ollama.com" in reply.json()["detail"]


def test_a_chosen_model_stays_chosen_and_new_runs_use_it(client, open_client, monkeypatch):
    chosen = {"team": "ollama:qwen3:4b", "researchers": "ollama:llama3.2:3b"}
    assert client.put("/api/models", json=chosen).status_code == 204
    monkeypatch.setattr(client.app.state.manager, "_launch", lambda *_: None)
    run = client.post("/api/runs", json={"question": "Do heat pumps save money?"}).json()
    assert run["model"] == "ollama: qwen3:4b"
    manager = client.app.state.manager
    assert manager.events[run["id"]][0]["researchers"] == "ollama:llama3.2:3b"
    # A model that is chosen for one question is for the whole team.
    body = {"question": "Do heat pumps save money?", "model": "demo:rules"}
    run = client.post("/api/runs", json=body).json()
    assert run["model"] == "demo: rules" and not manager.events[run["id"]]
    with open_client() as again:
        assert again.get("/api/models").json()["team"] == "ollama:qwen3:4b"


def test_only_models_that_can_be_used_can_be_chosen(client):
    for team, says in (("nobody:x", "does not know"), ("anthropic:claude", "not set up")):
        reply = client.put("/api/models", json={"team": team})
        assert reply.status_code == 422 and says in reply.json()["detail"]
        body = {"question": "Do heat pumps save money?", "model": team}
        assert client.post("/api/runs", json=body).status_code == 422
    assert client.get("/api/runs").json() == []


async def test_a_run_works_with_its_own_models(deps, server):
    server.models.append("llama3.2:3b")
    team = Models(deps.settings, {"demo:rules": deps.llm})
    assert (await team.equip(deps)).llm is deps.llm
    both = await team.equip(deps, "ollama:qwen3:4b", "ollama:llama3.2:3b")
    assert both.llm.free_model.reasoning is True  # it can think
    assert both.researcher.free_model.reasoning is None  # it can't, and would refuse to be asked
    assert (both.page_bytes, both.check_batch, both.parallel) == (15_000, 3, 1)
    assert both.researcher.judges and not deps.researcher.judges
    assert (deps.page_bytes, deps.check_batch, deps.parallel) == (15_000, 8, 4)
    assert both.search is deps.search  # the tools stay the same
    cloud = await team.llm("ollama:qwen3:4b")
    assert cloud is both.llm  # a model is built once


def test_a_stopped_run_can_go_on_with_another_model(client, deps):
    normal = deps.llm.decide

    async def fail(*_):
        raise RuntimeError("out of memory")

    deps.llm.decide = fail
    body = {"question": "Do heat pumps save money?", "auto_approve": True}
    run = client.post("/api/runs", json=body).json()
    status = lambda: client.get("/api/runs").json()[0]["status"]  # noqa: E731
    wait(lambda: status() == "failed")
    deps.llm.decide = normal
    client.app.state.models.built["demo:other"] = deps.llm
    url = f"/api/runs/{run['id']}/resume"
    assert client.post(url, json={"model": "nobody:x"}).status_code == 422
    assert client.post(url, json={"model": "demo:other"}).status_code == 202
    wait(lambda: status() == "done")
    assert client.get("/api/runs").json()[0]["model"] == "demo: other"
    events = client.app.state.manager.events[run["id"]]
    assert {"type": "model", "model": "demo: other"}.items() <= next(
        e.items() for e in events if e["type"] == "model"
    )


def wait(until, seconds=10):
    end = time.monotonic() + seconds
    while not until():
        assert time.monotonic() < end, "it took too long"
        time.sleep(0.02)


def test_downloading_and_removing_a_local_model(client, server):
    names = lambda: [m["name"] for m in client.get("/api/models").json()["local"]["models"]]  # noqa: E731
    assert client.post("/api/models/downloads", json={"name": "llama3.2:3b"}).status_code == 202
    wait(lambda: "llama3.2:3b" in names())
    assert client.get("/api/models").json()["downloads"] == []
    client.put("/api/models", json={"team": "ollama:llama3.2:3b"})
    gone = lambda name: client.delete("/api/models/local", params={"name": name})  # noqa: E731
    assert "Choose another one first" in gone("llama3.2:3b").json()["detail"]
    assert gone("gemma3:4b").status_code == 204 and "gemma3:4b" not in names()
    assert gone("gemma3:4b").status_code == 204  # it is gone already


@pytest.mark.parametrize("name", ["no such model", "../../etc/passwd; rm", "http://x.example/a"])
def test_a_download_needs_the_name_of_a_model(client, server, name):
    reply = client.post("/api/models/downloads", json={"name": name})
    assert reply.status_code == 422 and "/api/pull" not in {path for path, _ in server.asked}


def test_a_model_that_needs_a_newer_ollama_is_not_downloaded(client, server):
    name = "qwen3.5:4b-q4_K_M"  # with an older one, its replies would not fit the app's forms
    offer = lambda: next(  # noqa: E731
        m for m in client.get("/api/models").json()["suggested"] if m["name"] == name
    )
    assert offer()["outdated"] and offer()["needs"] == "0.31.2"
    reply = client.post("/api/models/downloads", json={"name": name})
    assert reply.status_code == 422 and "you have 0.20.2" in reply.json()["detail"]
    server.version = "0.40.25"
    assert not offer()["outdated"]
    assert client.post("/api/models/downloads", json={"name": name}).status_code == 202


def test_every_listed_model_and_provider_can_be_built(tmp_path):
    names = [m["name"] for m in CATALOG["local"]]
    assert "qwen3:4b" in names and len(set(names)) == len(names)
    models = Models(Settings(_env_file=None, data_dir=tmp_path))
    models.saved = {"keys": {p: "k" for p in models.providers}, "address": "http://localhost:1/v1"}
    listed = [f"ollama:{name}" for name in names]
    listed += [f"{p.id}:{name}" for p in models.providers.values() for name in p.models]
    for ref in [*listed, "own:any"]:
        model = models.find(ref)
        assert model.home == (model.provider in ("ollama", "own", "demo")), ref
        assert build_llm(model).parallel >= 1
    quick = build_llm(models.find("ollama:lfm3:1.7b")).model
    assert (quick.temperature, quick.top_k, quick.num_ctx) == (0.1, 50, 8192)
    qwen = ChatLLM(replace(models.find("ollama:qwen3.5:4b-q4_K_M"), thinks=True))
    assert qwen.free_model.reasoning is False  # it could think, but is better without


def test_a_provider_whose_list_is_public_has_its_key_checked(client, monkeypatch):
    able = ["tools", "structured_outputs"]
    listed = [
        {"id": "good", "supported_parameters": able},
        {"id": "bad", "supported_parameters": []},
    ]

    def reply(request):
        if request.url.path.endswith("/key"):
            right = request.headers.get("authorization") == "Bearer right"
            return httpx.Response(200 if right else 401, json={})
        return httpx.Response(200, json={"data": listed})

    answers(monkeypatch, reply)
    url = "/api/models/providers/openrouter"
    assert "did not accept" in client.put(url, json={"key": "wrong"}).json()["detail"]
    assert client.put(url, json={"key": "right"}).status_code == 204
    assert client.get(url).json() == ["good"]


def test_documents_stay_at_home_unless_the_owner_shares_them(client, deps, monkeypatch):
    models = client.app.state.models
    models.save(keys={"gemini": "k"})
    models.built["gemini:m"] = deps.llm
    monkeypatch.setattr(
        models,
        "may_see_documents",
        lambda *refs: Models.may_see_documents(
            SimpleNamespace(built={}, find=models.find, saved=models.saved), *refs
        ),
    )
    deps.library.add(
        "notes.txt", b"Heat pumps save money in most of the cold homes that we saw. " * 5
    )
    ask = lambda **more: client.post(  # noqa: E731
        "/api/runs", json={"question": "Do heat pumps save money?", "auto_approve": True} | more
    )
    only = {"look": {"web": False, "papers": False}}
    refused = ask(model="gemini:m", **only)
    assert refused.status_code == 422 and "not shared" in refused.json()["detail"]
    status = lambda run: next(  # noqa: E731
        r["status"] for r in client.get("/api/runs").json() if r["id"] == run["id"]
    )
    # At home they are used. After that, another model can't take over what quotes them.
    run = ask(**only).json()
    wait(lambda: status(run) == "done")
    client.put("/api/models", json={"team": "gemini:m"})
    answer = client.post(f"/api/runs/{run['id']}/ask", json={"question": "And in Norway?"})
    assert answer.status_code == 422 and "not shared" in answer.json()["detail"]
    again = client.post(f"/api/runs/{run['id']}/branch", json={}).json()
    wait(lambda: status(again) == "failed")
    assert client.put("/api/models/documents", json={"share": True}).status_code == 204
    assert client.post(f"/api/runs/{again['id']}/resume").status_code == 202
    wait(lambda: status(again) == "done")
    assert ask(model="gemini:m", **only).status_code == 201


def test_a_download_that_fails_says_why_until_it_is_dismissed(client):
    client.post("/api/models/downloads", json={"name": "ollama run nothing"})
    failed = lambda: client.get("/api/models").json()["downloads"]  # noqa: E731
    wait(lambda: failed() and failed()[0]["error"])
    assert failed()[0]["name"] == "nothing:latest" and "no model with this name" in str(failed())
    client.delete("/api/models/downloads", params={"name": "nothing:latest"})
    assert failed() == []


def test_a_key_is_checked_saved_for_the_owner_only_and_never_shown(client, monkeypatch, deps):
    listed = httpx.Response(200, json={"data": [{"id": "models/b-2"}, {"id": "a-1"}]})
    seen = answers(monkeypatch, listed)
    url = "/api/models/providers/openai"
    assert client.put(url, json={"key": " sk-test\n-123 "}).status_code == 204
    assert seen[0].headers["authorization"] == "Bearer sk-test-123"
    file = deps.settings.data_dir / "models.json"
    assert "sk-test-123" in file.read_text()
    assert stat.S_IMODE(os.stat(file).st_mode) == 0o600
    shown = client.get("/api/models").text
    assert "sk-test" not in shown and client.get(url).json() == ["a-1", "b-2"]
    assert client.post(f"{url}/models", json={"name": "a-1"}).status_code == 204
    client.put("/api/models", json={"team": "openai:a-1"})
    assert "Choose another model first" in client.delete(url).json()["detail"]
    client.put("/api/models", json={"team": "demo:rules"})
    assert client.delete(url).status_code == 204 and "sk-test" not in file.read_text()


def test_a_wrong_key_is_not_saved(client, monkeypatch, deps):
    answers(monkeypatch, httpx.Response(401, json={"error": "invalid x-api-key"}))
    reply = client.put("/api/models/providers/anthropic", json={"key": "sk-wrong"})
    assert reply.status_code == 422 and "did not accept" in reply.json()["detail"]
    assert "sk-wrong" not in reply.text and not (deps.settings.data_dir / "models.json").exists()


def test_a_server_of_ones_own(client, monkeypatch):
    seen = answers(monkeypatch, httpx.Response(200, json={"data": [{"id": "local-model"}]}))
    url = "/api/models/providers/own"
    assert client.put(url, json={"address": "localhost:1234/v1/"}).status_code == 204
    assert str(seen[0].url) == "http://localhost:1234/v1/models"
    own = next(p for p in client.get("/api/models").json()["providers"] if p["id"] == "own")
    assert own["ready"] and own["models"] == [{"id": "own:local-model", "name": "local-model"}]
    model = client.app.state.models.find("own:local-model")
    assert (model.address, model.small, model.parallel) == ("http://localhost:1234/v1", True, 1)


@pytest.mark.parametrize(
    ("address", "used"),
    [
        ("localhost:1234/v1", "http://localhost:1234/v1"),
        ("http://192.168.1.7:8080/v1/", "http://192.168.1.7:8080/v1"),
        ("https://models.example/v1", "https://models.example/v1"),
        ("http://models.example/v1", None),  # the key would cross the internet in the open
        ("http://8.8.8.8/v1", None),
        ("ftp://localhost/v1", None),
        ("", None),
    ],
)
def test_addresses(address, used):
    if used:
        assert checked_address(address) == used
        return
    with pytest.raises(ModelSetupError):
        checked_address(address)


def test_names_and_sizes():
    assert full_name("qwen3") == "qwen3:latest"
    assert full_name("hf.co/someone/model") == "hf.co/someone/model:latest"
    assert full_name("qwen3:4b") == "qwen3:4b"
    room = 8 * 2**30
    assert [fit(int(n * GB), room) for n in (2.5, 4.7, 9)] == ["good", "tight", "too big"]
    assert fit(GB, None) == ""  # unknown


class Copyist(DemoLLM):
    """Copies its quotes from the sources, or makes them up."""

    def __init__(self, *quotes):
        self.quotes = quotes

    def _extraction(self, data):
        rest = {"claim": "c", "source": "E1", "confidence": "high"}
        return {"findings": [rest | {"quote": quote} for quote in self.quotes]}


async def test_trying_out_a_model_shows_what_it_can_do():
    real = PAGES["E1"]["text"].splitlines()[1].split(". ")[0]
    shown = await try_out(Copyist(real, "Heat pumps always save half of the money"))
    assert shown["tools"] and shown["forms"] and shown["quotes"] == [1, 2] and shown["good"]
    assert not (await try_out(Copyist("Heat pumps always save half of the money")))["good"]


def test_a_trial_is_remembered(client):
    assert client.post("/api/models/trial", json={"name": "demo:rules"}).json()["tools"]
    assert "demo:rules" in client.get("/api/models").json()["trials"]
    missing = client.post("/api/models/trial", json={"name": "ollama:nothing"})
    assert missing.status_code == 502 and "does not have this model" in missing.json()["detail"]


async def test_a_provider_that_knows_no_schemas_is_asked_in_another_way():
    llm, tried = ChatLLM(Model("own", "m", address="http://localhost:1/v1")), []

    class Fussy:
        def with_structured_output(self, schema, method, **_):
            self.method = method
            return self

        async def ainvoke(self, messages):
            tried.append(self.method)
            if self.method != "json_mode":
                reply = httpx.Response(400, request=httpx.Request("POST", "http://localhost:1"))
                raise BadRequestError("response_format is not supported", response=reply, body=None)
            assert "JSON schema" in messages[0].content
            from langchain_core.messages import AIMessage

            text = '<think>Hmm {"a"</think>```json\n{"verdict": "both", "reason": "Yes."}\n```'
            return {"raw": AIMessage(text), "parsed": None}

    llm.model = llm.free_model = Fussy()
    for _ in range(2):
        assert (await llm.decide(Ruling, "s", "u", {}))["verdict"] == "both"
    assert tried == ["json_schema", "function_calling", "json_mode", "json_mode"]


def test_replies_with_more_around_them():
    assert salvage("no object", Ruling) is None and salvage('{"verdict": "no"}', Ruling) is None

    def shown(*pieces):
        spoken = Spoken()
        return "".join(spoken.add(piece) for piece in pieces)

    assert shown("<th", "ink>Hm", "m.</thi", "nk>\n\n## Short", " answer") == "## Short answer"
    assert shown("", "## Sh", "ort <think> answer") == "## Short <think> answer"
    assert shown("<b", "old claim") == "<bold claim"


def test_a_damaged_file_does_not_keep_the_app_from_starting(tmp_path):
    (tmp_path / "models.json").write_text('{"team": "ollama:x", "keys": {"openai": "sk')
    models = Models(Settings(_env_file=None, data_dir=tmp_path))
    assert models.team == "demo:rules"
    assert "sk" in (tmp_path / "models.damaged").read_text()


def test_each_claude_gets_only_what_it_understands():
    ask = lambda name: build_llm(Model("anthropic", name, key="k")).model  # noqa: E731
    opus, haiku, old = map(ask, ("claude-opus-5-6", "claude-haiku-5-5", "claude-haiku-4-5"))
    assert opus.model_kwargs == {"fallbacks": "default"} and opus.thinking["type"] == "adaptive"
    assert not haiku.model_kwargs and haiku.thinking["type"] == "adaptive"
    assert not old.model_kwargs and old.thinking is None


def test_a_key_stays_with_its_own_server(client, monkeypatch):
    seen = answers(monkeypatch, httpx.Response(200, json={"data": [{"id": "local-model"}]}))
    url, sent = "/api/models/providers/own", lambda: seen[-1].headers.get("authorization")
    first, second = "http://localhost:1234/v1", "http://localhost:5678/v1"
    assert client.put(url, json={"address": first, "key": "one"}).status_code == 204
    assert client.put(url, json={"address": first}).status_code == 204
    assert sent() == "Bearer one"  # nothing has changed, so nobody has to paste it again
    assert client.put(url, json={"address": second}).status_code == 204
    assert sent() is None and client.app.state.models.find("own:local-model").key == ""
