import asyncio

import pytest

from research_team.config import Settings
from research_team.library import Library
from research_team.llm import DemoLLM
from research_team.researcher import Deps

PAGE = (
    "Heat pumps cut heating bills in most cold climates when they replace electric heating. "
    "A field study of 77 homes measured savings of 24 percent over one winter season."
)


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

    deps.search, deps.fetch = search, fetch
    return deps
