"""The report as a file, writing it before everyone is back, and checking its quotes again."""

import asyncio

from test_api import follow, until

from research_team import runs
from research_team.choices import LEFT_OUT
from research_team.report import bibtex, report_markdown, report_page, report_sources
from research_team.web import FetchError

QUESTION = "Do heat pumps save money?"
EVIL = "<script>alert(1)</script>"
SOURCE = {
    "n": 1,
    "url": "https://example.org/a?x=1&y=2",
    "title": f"Costs {EVIL}",
    "date": "2025-03-04",
    "kind": "website",
    "evidence": [{"quote": f"It saves 24% {EVIL}", "before": "We saw:", "after": "On average."}],
}


def events(**more):
    text = f"## Short answer\n\nIt saves 24% [1, 7]. {EVIL} [x](javascript:alert(1)) ![i](http://t/i.png)"
    return [{"type": "report", "report": text, "sources": [SOURCE], "at": 1766700000.0} | more]


def test_the_web_page_shows_quotes_and_runs_nothing():
    page = report_page(f"Pumps? {EVIL}", events(warnings=["Only one source"]))
    assert "<script" not in page and 'javascript:alert(1)"' not in page and "<img" not in page
    assert "default-src 'none'" in page
    # A citation opens the quotes of its source, and one without a source is left out.
    assert page.count('popovertarget="quotes-1"') == 1 and "quotes-7" not in page
    assert "<mark>It saves 24%" in page and "We saw:" in page and "On average." in page
    assert 'href="https://example.org/a?x=1&amp;y=2"' in page and "Only one source." in page
    assert report_page(QUESTION, []) is None


def test_the_web_page_tells_what_a_reader_should_know():
    sides = [{"n": 1, "claim": "It saves <b>a quarter</b>"}, {"n": 2, "claim": "It saves nothing"}]
    dispute = {
        "about": "savings",
        "verdict": "unclear",
        "reason": "Both are small.",
        "sides": sides,
    }
    [report] = events(
        report="It *often* saves 24% [1].",
        doubts=[{"statement": "It often saves 24%", "reason": "Only one source"}],
        disagreements=[dispute],
        sources=[SOURCE | {"copy": "https://web.archive.org/web/20250601000000/x"}],
    )
    finding = {"id": "1-2", "claim": "Dealers promise more", "title": "Shop"}
    found = {"type": "findings", "findings": [finding]}
    chosen = {"type": "evidence_chosen", "rejected": {"1-2": LEFT_OUT}}
    page = report_page(QUESTION, [found, chosen, report])
    # What the writer stresses is no warning, and a number stands right behind its statement.
    assert "It <em>often</em> saves 24%<button" in page
    assert "<span class=warning>Only one source</span>" in page
    assert "<b>savings</b>: " in page and "It saves &lt;b&gt;a quarter&lt;/b&gt;" in page
    assert "example.org, published 2025-03-04, <a href=" in page and "read in a copy</a>" in page
    assert "<li>Dealers promise more (Shop)</li>" in page


def test_saved_files_tell_the_same_as_the_page():
    other = SOURCE | {"n": 2, "url": "https://b.example", "title": "B", "same_as": 1, "why": "text"}
    asked = {
        "type": "answer",
        "question": "And at night?",
        "about": "It saves <24%>",
        "text": "It is quiet [3], says one [1].",
        "doubts": [],
        "sources": [
            SOURCE | {"n": 3, "title": "Night", "evidence": [{"quote": "It is quiet."}]},
            SOURCE | {"evidence": [*SOURCE["evidence"], {"quote": "Says one."}]},
        ],
    }
    [report] = events(
        sources=[SOURCE, other],
        balance={"yes": [1], "no": [], "open": [2]},
        corrected=[{"before": "All save.", "after": "Most save.", "reason": "Not all"}],
    )
    text, page = (make(QUESTION, [report, asked]) for make in (report_markdown, report_page))
    assert "Yes: 1. Leaves it open: 2." in text and "2 sources count as 1" in text
    assert "- Most save. (before: All save.)" in text and "> It saves <24%>" in text
    assert "\n3. Night <https://example.org/a?x=1&y=2>" in text
    assert "Yes: 1. Leaves it open: 2." in page and "<s>All save.</s> Most save." in page
    assert "<p class=about>It saves &lt;24%&gt;</p>" in page
    assert page.count("It is quiet.</mark>") == 2  # in the list, and behind the citation
    assert "Says one.</mark>" in page and page.count('popovertarget="quotes-3"') == 1
    assert len(report["sources"][0]["evidence"]) == 1  # the event itself stays as it is


def test_sources_for_a_reference_manager():
    web = report_sources(QUESTION, events())
    assert web.startswith("@online{example2025-1,") and "urldate = {2025-12-2" in web
    assert "url = {https://example.org/a?x=1&y=2}" in web
    paper = {
        "n": 2,
        "url": "https://doi.org/10.1/x_y",
        "title": "Heat {pumps} & cold (Energy Policy, 2023)",
        "date": "2023",
        "authors": "Meyer, Anna and Kim, Bo",
        "evidence": [],
    }
    entry = bibtex(paper, "")
    assert entry.splitlines()[0] == "@article{meyer2023-2,"
    assert "title = {Heat (pumps) \\& cold}" in entry and "journal = {Energy Policy}" in entry
    assert "doi = {10.1/x\\_y}" in entry
    mine = {"n": 3, "url": "doc://1/2", "title": "notes.pdf, page 3", "evidence": []}
    assert bibtex(mine, "").startswith("@misc{document-3,")


def test_all_kinds_of_files_can_be_downloaded(open_client):
    with open_client() as client:
        body = {"question": QUESTION, "auto_approve": True}
        run = client.post("/api/runs", json=body).json()
        url = f"/api/runs/{run['id']}/report"
        follow(client, run["id"], "done")
        for ending, kind in (("md", "markdown"), ("html", "html"), ("bib", "bibtex")):
            reply = client.get(f"{url}.{ending}")
            assert reply.status_code == 200 and kind in reply.headers["content-type"]
            assert reply.headers["content-disposition"].endswith(f"money%3F.{ending}") or (
                f"save%20money.{ending}" in reply.headers["content-disposition"]
            )
        assert client.get(f"{url}.exe").status_code == 422


def test_the_report_can_be_written_before_everyone_is_back(open_client, deps, monkeypatch):
    act, gates = deps.llm.act, [asyncio.Event(), asyncio.Event()]
    monkeypatch.setattr(runs, "RESEARCHERS", 1)  # one after another, so that the last one waits
    asked = []

    async def wait(messages, tools, data):
        if data["question"] not in asked:
            asked.append(data["question"])
            await gates[len(asked) - 1].wait()
        return await act(messages, tools, data)

    deps.llm.act = wait
    with open_client() as client:
        body = {"question": QUESTION, "auto_approve": True}
        run = client.post("/api/runs", json=body).json()
        url = f"/api/runs/{run['id']}/hurry"
        until(lambda: len(asked) == 1)
        assert "Nobody has come back" in client.post(url).json()["detail"]
        client.portal.call(gates[0].set)
        seen = client.app.state.manager.events[run["id"]]
        until(lambda: len(asked) == 2 and any(e["type"] == "findings" for e in seen))
        assert client.post(url).status_code == 202
        client.portal.call(gates[1].set)
        events = follow(client, run["id"], "done")
        notes = [e["note"] for e in events if e["type"] == "findings"]
        assert len(notes) == 3 and "you asked for the report" in notes[-1]
        assert len(asked) == 2  # the third one never began
        review = next(e for e in events if e["type"] == "review")
        assert any("asked for the report" in gap["why"] for gap in review["gaps"])
        assert client.post(url).status_code == 409


def test_quotes_can_be_checked_again(open_client, deps):
    fetch = deps.fetch
    with open_client() as client:
        body = {"question": QUESTION, "auto_approve": True}
        run = client.post("/api/runs", json=body).json()
        follow(client, run["id"], "done")
        url = f"/api/runs/{run['id']}/recheck"
        states = client.post(url).json()["sources"]
        assert states and set(states.values()) == {"same"}
        first = next(iter(states))

        async def changed(address):
            if address == first:
                raise FetchError("The site answered with error 404")
            return "This page is about something else entirely now."

        deps.fetch = changed
        states = client.post(url).json()["sources"]
        assert states.pop(first) == "closed" and set(states.values()) <= {"gone"}
        deps.fetch = fetch
        replay = follow(client, run["id"], "done")
        assert [e["type"] for e in replay].count("recheck") == 0  # they come after the end
        assert client.app.state.manager.events[run["id"]][-1]["type"] == "recheck"
