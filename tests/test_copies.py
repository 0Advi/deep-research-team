"""Papers that somebody keeps a free copy of, and pages that only an archive still has."""

import pytest
from test_api import follow

from research_team import web
from research_team.web import FetchError, archived_copy, article_text, open_copy

LONG = "Heat pumps cut heating bills in most cold climates, this study of 77 homes finds. " * 80
WORK = {
    "ids": {"pmcid": "https://www.ncbi.nlm.nih.gov/pmc/articles/1817752"},
    "best_oa_location": {"is_oa": True, "pdf_url": "https://repo.example/a.pdf"},
    "locations": [
        {"is_oa": False, "pdf_url": "https://shop.example/a.pdf"},
        {"is_oa": True, "pdf_url": None, "landing_page_url": "https://doi.org/10.1/x"},
        {"is_oa": True, "pdf_url": None, "landing_page_url": "https://uni.example/a"},
    ],
}


@pytest.fixture
def internet(monkeypatch):
    """Public services that answer from a dict, and pages from another one."""
    answers, pages, opened = {}, {}, []

    async def ask(address, **_params):
        return next((a for start, a in answers.items() if address.startswith(start)), {})

    async def fetch(address):
        opened.append(address)
        if address not in pages:
            raise FetchError("The site answered with error 403")
        return pages[address]

    monkeypatch.setattr(web, "_ask", ask)
    monkeypatch.setattr(web, "fetch_page", fetch)
    return answers, pages, opened


async def test_a_paper_is_read_from_the_first_free_copy_that_is_whole(internet):
    answers, pages, opened = internet
    answers["https://api.openalex.org/works/doi:10.1/x"] = WORK
    europe = "https://www.ebi.ac.uk/europepmc/webservices/rest/PMC1817752/fullTextXML"
    pages["https://repo.example/a.pdf"] = "Only the abstract."
    pages["https://uni.example/a"] = LONG
    assert await open_copy("10.1/x") == (LONG, "https://uni.example/a")
    assert opened == [europe, "https://repo.example/a.pdf", "https://uni.example/a"]
    pages[europe] = LONG
    assert (await open_copy("10.1/x"))[1] == "https://europepmc.org/article/PMC/PMC1817752"
    assert await open_copy("10.1/other") is None  # not known there, or no answer


async def test_an_archive_helps_only_if_it_has_the_page(internet):
    answers, pages, _ = internet
    link = "https://gone.example/a"
    assert await archived_copy(link) is None
    found = {"status": "200", "timestamp": "20260503101112"}
    answers["https://archive.org/wayback/available"] = {"archived_snapshots": {"closest": found}}
    assert await archived_copy(link) is None  # it says so, but does not deliver
    pages["https://web.archive.org/web/20260503101112id_/https://gone.example/a"] = LONG
    assert await archived_copy(link) == (LONG, f"https://web.archive.org/web/20260503101112/{link}")


def test_articles_in_xml_become_plain_text():
    xml = b"""<?xml version="1.0"?><!DOCTYPE article [<!ENTITY e SYSTEM "file:///etc/passwd">]>
    <article><front><title>Skip</title></front><body><sec><title>Results</title>
    <p>Savings were <italic>24</italic>
    percent.&e;</p></sec></body></article>"""
    text = article_text(xml)
    assert text.startswith("Results\nSavings were 24 percent.") and "root:" not in text
    with pytest.raises(FetchError):
        article_text(b"not xml")


def test_a_report_tells_which_copy_it_was_written_from(open_client, deps):
    fetch, papers = deps.fetch, "https://doi.org/10.1/x"

    async def search(query, _key):
        text = "Heat pumps save money, a study finds."
        return [
            {"url": papers, "title": "Do heat pumps save money? A study", "text": text},
            {"url": "https://gone.example/a", "title": "Heat pumps save money", "text": text},
        ]

    async def closed(url):
        raise FetchError("The site answered with error 403")

    async def free(doi):
        return await fetch(doi), "https://uni.example/a"

    async def archived(url):
        return await fetch(url), f"https://web.archive.org/web/20260503101112/{url}"

    deps.search, deps.fetch = search, closed
    deps.open_copy, deps.archived_copy = free, archived
    with open_client() as client:
        body = {"question": "Do heat pumps save money?", "depth": "quick"}
        run = client.post("/api/runs", json=body).json()
        events = follow(client, run["id"], "done")
        report = next(e for e in events if e["type"] == "report")
        copies = {s["url"]: s["copy"] for s in report["sources"]}
        assert copies == {
            papers: "https://uni.example/a",
            "https://gone.example/a": "https://web.archive.org/web/20260503101112/https://gone.example/a",
        }
        assert not any(e["preview"] for s in report["sources"] for e in s["evidence"])
