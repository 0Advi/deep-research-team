"""Pages that are kept, finding words in everything that the team has written, and answers that use
whole pages."""

import pytest
from test_api import follow
from test_legwork import PAID_MORE, REVIEW, SAVED, Judge

from research_team import shelf as shelves
from research_team.finder import search
from research_team.library import excerpt
from research_team.researcher import find, read_in_full
from research_team.shelf import Shelf

QUESTION = "Do heat pumps save money in cold climates?"
NOISE = "In a quiet street the noise of the fan stays below 40 decibels at night, the tests found."


@pytest.fixture
def shelf(tmp_path):
    return Shelf(tmp_path / "shelf.db")


def test_a_page_is_kept_until_it_is_old_or_no_run_needs_it(shelf, monkeypatch):
    shelf.put("https://a.example", "Pumps", f"{SAVED} {REVIEW}", date="2025-03-04", worth=1.5)
    shelf.put("https://b.example", "Cooking", "How to cook rice for a large family in one pot.")
    page = shelf.page("https://a.example", days=1)
    assert (page["title"], page["date"], page["worth"]) == ("Pumps", "2025-03-04", 1.5)
    assert shelf.page("https://a.example", days=0) is None  # it has to be newer than that
    assert list(shelf.about(QUESTION, days=1)) == ["https://a.example"]
    assert shelf.about("Do they?", days=1) == {}  # too few words to go by

    shelf.use("run", ["https://a.example"])
    shelf.share("run", "version")
    assert list(shelf.of_run("version")) == ["https://a.example"]
    monkeypatch.setattr(shelves, "ago", lambda **_: "9999")  # a day later
    shelf.forget("run")
    assert shelf.size()["pages"] == 1  # the other version still needs it, and nobody the rice
    shelf.forget("version")
    assert shelf.size() == {"pages": 0, "characters": 0} and not shelf.about(QUESTION, days=1)


async def test_the_web_is_not_asked_twice(deps, shelf, monkeypatch):
    from research_team import researcher

    monkeypatch.setattr(researcher, "progress", lambda *_: None)
    deps.shelf, asked, search_, fetch = shelf, [], deps.search, deps.fetch

    async def count_search(query, key):
        asked.append(query)
        return await search_(query, key)

    async def count_fetch(url):
        asked.append(url)
        return await fetch(url)

    deps.search, deps.fetch = count_search, count_fetch
    state = {"overall_question": QUESTION, "task": {"id": "1", "question": QUESTION}}
    [result] = await find("web_search", "heat pumps", state, deps)
    assert [result] == await find("web_search", "Heat pumps", state, deps)
    url, known = result["url"], {"title": "T", "text": "A line.", "preview": True}
    state["evidence"] = {url: known}
    first = await read_in_full(url, state, deps)
    again = await read_in_full(url, state, deps)
    assert asked == ["heat pumps", url]
    assert again["text"] == first["text"] and again["read_at"] and "read_at" not in first
    # Whoever wants to know what has changed gets nothing from the shelf.
    deps.fresh = True
    await find("web_search", "heat pumps", state, deps)
    await read_in_full(url, state, deps)
    assert asked == ["heat pumps", url] * 2


def test_words_are_found_in_all_that_was_written():
    source = {"n": 2, "title": "A field study", "evidence": [{"quote": SAVED}]}
    report = "## Short answer\n\nMost homes save [2].\n\n## Cold snaps\n\nPumps are **quiet** [2]."
    events = [
        {"type": "report", "report": report.replace("\n", "\n"), "sources": [source]},
        {"type": "answer", "question": "And at night?", "text": "They are quiet at night [2]."},
    ]
    runs = [
        ({"id": str(n), "question": QUESTION, "created": f"2026-12-0{n}"}, events) for n in (2, 1)
    ]
    hits = search(runs, "quiet")
    assert [(h["run"], h["kind"], h["part"]) for h in hits] == [
        ("2", "report", "h1"),
        ("2", "answer", "answer-0"),
        ("1", "report", "h1"),
        ("1", "answer", "answer-0"),
    ]
    assert hits[0]["title"] == "Cold snaps" and hits[0]["text"] == "Pumps are quiet."
    # The same quote in two reports is one hit. Words may stand in the question or the heading, too.
    [hit] = search(runs, "24 percent climates")
    assert (hit["kind"], hit["part"], hit["reports"]) == ("quote", "source-2", 2)
    assert search(runs, "zebra") == search(runs, " ") == search(runs, "climates") == []
    long = excerpt("word " * 100 + "the needle is here " + "word " * 100, ["needle"])
    assert "needle" in long and long.startswith("… ") and long.endswith(" …") and len(long) < 180


def test_reports_answers_pages_and_documents_can_be_searched_and_read(open_client, deps, shelf):
    deps.shelf = shelf
    with open_client() as client:
        run = client.post("/api/runs", json={"question": QUESTION, "auto_approve": True}).json()
        events = follow(client, run["id"], "done")
        sources = next(e for e in events if e["type"] == "report")["sources"]
        client.post("/api/documents", files={"file": ("audit.txt", b"We lose heat at the attic.")})
        found = client.post("/api/search", json={"words": "found address"}).json()
        assert {hit["run"] for hit in found["runs"]} == {run["id"]} and found["documents"] == []
        [document] = client.post("/api/search", json={"words": "attic"}).json()["documents"]
        assert document["name"] == "audit.txt" and "attic" in document["text"]
        [document] = client.post("/api/search", json={"words": "aud"}).json()["documents"]
        assert document["text"] == ""  # its name has the word

        pages = f"/api/runs/{run['id']}/pages"
        assert client.get(pages).json() == [source["n"] for source in sources]
        page = client.get(f"{pages}/{sources[0]['n']}").json()
        assert sources[0]["evidence"][0]["quote"] in page["text"] and page["read_at"]
        assert client.get(f"{pages}/99").status_code == 404
        [listed] = client.get("/api/runs").json()
        assert listed["brief"]["sources"] == len(sources) and listed["brief"]["short"]
        assert client.get("/api/settings").json()["shelf"]["pages"] > 0
        assert client.delete("/api/shelf").status_code == 204
        assert client.get(f"{pages}/{sources[0]['n']}").status_code == 404
        assert client.get(pages).json() == []


def test_an_answer_uses_what_the_report_left_out(open_client, deps, shelf):
    deps.llm, deps.shelf, asked = Judge({"": 0.9}), shelf, []
    text = f"{SAVED}\n{PAID_MORE}\n{NOISE}".replace("\n", "\n")

    async def search_(query, _key):
        return [{"url": "https://study.example/a", "title": "A study", "text": "A snippet."}]

    async def fetch(url):
        return text

    async def write(system, user, data):
        asked.append(user)
        yield "Below 40 decibels at night [1]." if "Follow-up" in user else "Bills fell [1]."

    deps.search, deps.fetch, deps.llm.write = search_, fetch, write
    deps.settings.max_findings = 1
    with open_client() as client:
        body = {"question": "How much do heat pumps cut heating bills?", "auto_approve": True}
        run = client.post("/api/runs", json=body).json()
        events = follow(client, run["id"], "done")
        [source] = next(e for e in events if e["type"] == "report")["sources"]
        assert not any("decibels" in e["quote"] for e in source["evidence"])
        body = {"question": "How loud is the fan at night?", "about": "Bills  fell"}
        answer = client.post(f"/api/runs/{run['id']}/ask", json=body).json()
        assert "It is about this passage of the report:\nBills fell\n" in asked[-1]
        assert NOISE in asked[-1] and answer["about"] == "Bills fell" and answer["doubts"] == []
        [cited] = answer["sources"]
        assert cited["n"] == 1 and cited["evidence"][0]["quote"] == NOISE
        assert len(cited["evidence"]) > 1  # the quotes of the report are still there
