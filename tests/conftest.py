import asyncio

import pytest
from fastapi.testclient import TestClient

from research_team.agenda import Awake
from research_team.auth import COOKIE, Auth
from research_team.config import Settings
from research_team.library import Library
from research_team.llm import DemoLLM
from research_team.researcher import Deps
from research_team.server import create_app

PAGE = (
    "Heat pumps cut heating bills in most cold climates when they replace electric heating. "
    "A field study of 77 homes measured savings of 24 percent over one winter season."
)


def reviewed(out=(), reason="", assessment="Fine.", gaps=()):
    """What a reviewer says that leaves out these findings and asks these questions."""
    return {
        "findings": [{"finding_id": i, "reason": reason, "verdict": "leave_out"} for i in out],
        "assessment": assessment,
        "gaps": [{"question": question, "why": "Missing"} for question in gaps],
    }


@pytest.fixture(autouse=True)
def asleep(monkeypatch):
    """Tests don't keep the computer awake."""
    monkeypatch.setattr(Awake, "possible", False)


@pytest.fixture
def deps(tmp_path):
    """The real graph and tools, with a rule-based model and a fake internet."""
    settings = Settings(_env_file=None, llm_provider="demo", data_dir=tmp_path)
    deps = Deps(settings, DemoLLM(), Library(tmp_path / "library.db"))
    deps.active = deps.peak = 0

    async def search(query, _key):
        deps.active += 1
        deps.peak = max(deps.peak, deps.active)
        await asyncio.sleep(0.02)
        deps.active -= 1
        slug = "-".join(query.lower().split())[:60]
        return [{"url": f"https://example.com/{slug}", "title": query, "text": "A snippet."}]

    async def fetch(url):
        return f"{PAGE} This page is about heat pumps and was found at the address {url} today."

    async def no_copy(_):
        return None

    deps.search, deps.fetch = search, fetch
    deps.open_copy = deps.archived_copy = deps.look_up = no_copy
    return deps


@pytest.fixture
def open_client(deps):
    """Starts a server on the same files each time. The browser is signed in."""
    auth = Auth(deps.settings.data_dir)
    auth.set_password("a password for tests")
    cookies = {COOKIE: auth.open_session()}
    return lambda: TestClient(
        create_app(deps.settings, deps), base_url="http://localhost", cookies=cookies
    )
