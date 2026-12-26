"""The demonstration: what is recorded of real research, and the page that plays it back."""

import json
import re

import pytest
from conftest import PAGE
from test_graph import QUESTION

from research_team.showcase import record as recorder
from research_team.showcase.build import build
from research_team.showcase.record import record, slug


@pytest.fixture
async def recorded(deps, tmp_path):
    """A recording of a quick look with the rule-based model, and the folder that it is in."""
    folder = tmp_path / "recordings"
    asks = ("How many homes were measured?",)
    chosen = {"depth": "quick", "deps": deps}
    path = await record(deps.settings, QUESTION, "", asks, folder, **chosen)
    return folder, json.loads(path.read_text())


async def test_a_recording_has_all_that_the_page_hears(recorded):
    _, kept = recorded
    assert kept["run"]["id"] == slug(QUESTION) == "do-heat-pumps-save-money-in-cold-climates"
    assert kept["run"]["status"] == "done" and kept["run"]["brief"]["sources"]
    kinds = [event["type"] for event in kept["events"]]
    assert "draft" in kinds and "checked" in kinds  # these come live, and the log leaves them out
    assert kinds[-2:] == ["answer", "usage"]
    times = [event["at"] for event in kept["events"]]
    assert times == sorted(times)
    assert {s["name"] for s in kept["trace"]} >= {"write", "fact_check", "web_search", "read_page"}
    assert set(kept["words"]) <= {s["id"] for s in kept["trace"]}
    assert kept["files"]["report.md"].startswith(f"# {QUESTION}")
    assert not any(p["address"] or p["ready"] for p in kept["models"]["providers"])


def test_long_texts_of_others_are_not_passed_on():
    words = {"asked": [{"role": "human", "text": "x" * 9000}], "said": "Fine."}
    short = recorder.shortened(words)
    assert len(short["asked"][0]["text"]) < 2600 and short["said"] == "Fine."
    assert len(words["asked"][0]["text"]) == 9000


async def test_the_site_works_at_any_address_and_without_a_server(recorded, tmp_path):
    folder, kept = recorded
    out = tmp_path / "site"
    assert build(out, "https://code.example", folder) == 1
    html = (out / "index.html").read_text()
    assert not re.search(r"""(?:src|href)="/(?!/)""", html) and "manifest" not in html
    assert "https://code.example" in html and "Content-Security-Policy" in html
    for link in re.findall(r"""(?:src|href)="(static/[^"?]+)""", html):
        assert (out / link).exists(), link
    # Every module finds those that it needs, and none asks a server.
    for module in out.glob("static/**/*.js"):
        text = module.read_text()
        for name in re.findall(r"""from "(\.[^"]+)\"""", text):
            assert (module.parent / name).resolve().exists(), f"{module.name} needs {name}"
        assert "/api/" not in text and "new EventSource" not in text, module.name
    assert 'rel="modulepreload" href="static/run/view.js"' in html
    assert QUESTION in (out / "static" / "edition.js").read_text()
    index = json.loads((out / "recorded" / "index.json").read_text())
    assert [run["question"] for run in index["runs"]] == [QUESTION]
    place = out / "recorded" / kept["run"]["id"]
    assert {p.name for p in place.iterdir()} == {
        *("run.json", "words.json", "report.md", "report.html", "report.bib")
    }
    assert PAGE[:60] in (place / "run.json").read_text()  # the quote is there, with its source


async def test_a_folder_with_something_else_stays_as_it_is(recorded, tmp_path):
    folder, _ = recorded
    mine = tmp_path / "mine"
    mine.mkdir()
    (mine / "thesis.txt").write_text("Years of work")
    with pytest.raises(FileExistsError):
        build(mine, "https://code.example", folder)
    assert (mine / "thesis.txt").exists()
    with pytest.raises(FileNotFoundError):
        build(tmp_path / "site", "https://code.example", tmp_path / "nothing")
