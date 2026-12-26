"""What the indexes know about papers, free copies of them, and pages that only an archive has."""

import pytest
from test_api import follow

from research_team import papers, web
from research_team.papers import (
    kind_of_study,
    look_up,
    open_copy,
    paper_id,
    search_papers,
    weighed,
)
from research_team.web import FetchError, archived_copy, article_text

LONG = "Heat pumps cut heating bills in most cold climates, this study of 77 homes finds. " * 80
WORK = {
    "id": "https://openalex.org/W1",
    "doi": "https://doi.org/10.1016/x",
    "title": "Heat pumps in cold places: a systematic review",
    "publication_year": 2023,
    "cited_by_count": 134,
    "primary_location": {"source": {"display_name": "Energy Policy", "is_core": True}},
    "abstract_inverted_index": {"Pumps": [0], "save": [1], "money": [2, 4], "and": [3]},
    "authorships": [{"author": {"display_name": "Anna Meyer"}}, {"author": None}],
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
    answers, pages, opened, asked = {}, {}, [], []

    async def ask(address, **params):
        asked.append((address, params))
        return next((a for start, a in answers.items() if address.startswith(start)), {})

    async def fetch(address):
        opened.append(address)
        if address not in pages:
            raise FetchError("The site answered with error 403")
        return pages[address]

    monkeypatch.setattr(web, "ask", ask)
    monkeypatch.setattr(papers, "ask", ask)
    monkeypatch.setattr(papers, "fetch_page", fetch)
    monkeypatch.setattr(web, "fetch_page", fetch)
    ask.asked = asked
    return answers, pages, opened, asked


async def test_a_paper_is_read_from_the_first_free_copy_that_is_whole(internet):
    _, pages, opened, _ = internet
    paper = weighed(WORK)
    europe = "https://www.ebi.ac.uk/europepmc/webservices/rest/PMC1817752/fullTextXML"
    pages["https://repo.example/a.pdf"] = "Only the abstract."
    pages["https://uni.example/a"] = LONG
    assert await open_copy(paper) == (LONG, "https://uni.example/a")
    assert opened == [europe, "https://repo.example/a.pdf", "https://uni.example/a"]
    pages[europe] = LONG
    assert (await open_copy(paper))[1] == "https://europepmc.org/article/PMC/PMC1817752"
    assert (
        await open_copy(weighed(WORK | {"ids": {}, "locations": [], "best_oa_location": None}))
        is None
    )


@pytest.mark.parametrize(
    ("url", "name"),
    [
        ("https://doi.org/10.1016/j.enpol.2023.113500", "doi:10.1016/j.enpol.2023.113500"),
        (
            "https://www.tandfonline.com/doi/full/10.1080/1949.2022/abstract?x=1",
            "doi:10.1080/1949.2022",
        ),
        (
            "https://link.springer.com/article/10.1007/s10869-024-09970-7.pdf",
            "doi:10.1007/s10869-024-09970-7",
        ),
        ("https://www.nature.com/articles/s41562-025-02259-6", "doi:10.1038/s41562-025-02259-6"),
        ("https://pubmed.ncbi.nlm.nih.gov/37593770/", "pmid:37593770"),
        ("https://pmc.ncbi.nlm.nih.gov/articles/PMC12661913/", "pmcid:12661913"),
        ("https://www.nature.com/articles/d41586-news", ""),
        ("https://example.com/10.5/prices", ""),
    ],
)
def test_a_paper_is_recognized_by_its_address(url, name):
    assert paper_id(url) == name


def test_a_review_of_many_studies_counts_more_than_a_paper_that_nobody_knows():
    review = weighed(WORK)
    assert (review.study, review.worth) == ("review of studies, cited 134 times", 1.5)
    assert review.abstract == "Pumps save money and money"
    unknown = {"title": "Do pumps save money? A randomized trial", "cited_by_count": 1}
    trial = weighed(unknown)
    assert trial.study == "trial in a little-known journal, cited 1 time"
    assert trial.worth == pytest.approx(0.7 * 1.25)
    assert weighed(unknown | {"indexed_in": ["crossref", "pubmed"]}).worth == 1.25
    assert weighed(WORK | {"is_retracted": True}).worth == 0
    # The title counts before the abstract, which may only mention other studies.
    assert kind_of_study("Pumps in mice", "Unlike a meta-analysis, we ...")[0].startswith("lab")
    assert kind_of_study("Pumps", "We surveyed 40 participants.")[0] == "study"
    assert kind_of_study("Pumps", "They are fine.") == ("research paper", 1.0)


async def test_an_abstract_may_come_from_a_second_index(internet):
    answers, *_, asked = internet
    url = "https://pubmed.ncbi.nlm.nih.gov/37593770/"
    assert await look_up("https://example.com/a") is None and not asked  # it is no paper
    assert await look_up(url) is None  # nobody knows it
    record = {"title": "Glasses: a Cochrane review", "abstractText": "<h4>Results</h4>No benefit."}
    answers["https://www.ebi.ac.uk/"] = {"resultList": {"result": [record]}}
    paper = await look_up(url)
    assert (paper.study, paper.abstract) == ("review of studies", "Results No benefit.")
    index = "https://api.openalex.org/works/pmid:37593770"
    answers[index] = WORK | {"abstract_inverted_index": None}
    paper = await look_up(url)
    assert paper.study.endswith("cited 134 times") and paper.abstract == "Results No benefit."
    answers[index] = WORK
    assert (await look_up(url)).abstract == "Pumps save money and money"


async def test_papers_are_searched_where_they_are_known_best(internet, monkeypatch):
    answers, *_, asked = internet
    answers["https://api.openalex.org/works"] = {"results": [WORK, WORK | {"title": None}]}
    [found] = await search_papers("heat pumps")
    assert found == {
        "url": "https://doi.org/10.1016/x",
        "title": "Heat pumps in cold places: a systematic review (Energy Policy, 2023)",
        "text": "Pumps save money and money",
        "date": "2023",
        "authors": "Anna Meyer",
        "study": "review of studies, cited 134 times",
        "worth": 1.5,
    }
    assert "is_retracted:false" in asked[0][1]["filter"]

    async def crossref(query, limit):
        return [query, limit]

    monkeypatch.setattr(papers, "search_crossref", crossref)
    answers.clear()  # it has had enough requests for today
    assert await search_papers("heat pumps") == ["heat pumps", 6]


async def test_of_a_closed_paper_at_least_the_abstract_is_read(deps):
    from research_team.researcher import read_in_full

    url = "https://journals.example/doi/10.1016/x"
    state = {
        "overall_question": "Do heat pumps save money?",
        "task": {"id": "1", "question": "Do heat pumps save money?"},
        "evidence": {url: {"title": "Pumps", "text": "A line.", "preview": True}},
    }

    async def closed(_):
        raise FetchError("The site answered with error 403")

    async def known(_):
        return weighed(WORK)

    async def nobody(_):
        return None

    deps.fetch, deps.look_up, deps.open_copy = closed, known, nobody
    item = await read_in_full(url, state, deps)
    assert item["text"] == "Pumps save money and money" and item["worth"] == 1.5
    assert item["preview"] and item["shut"]  # it is still not the paper itself
    deps.look_up = nobody
    with pytest.raises(FetchError):
        await read_in_full(url, state, deps)


async def test_an_archive_helps_only_if_it_has_the_page(internet):
    answers, pages, *_ = internet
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
    fetch, study = deps.fetch, "https://doi.org/10.1016/x"

    async def search(query, _key):
        text = "Heat pumps save money, a study finds."
        return [
            {"url": study, "title": "Do heat pumps save money? A study", "text": text},
            {"url": "https://gone.example/a", "title": "Heat pumps save money", "text": text},
        ]

    async def closed(url):
        raise FetchError("The site answered with error 403")

    async def free(paper):
        return await fetch(paper.title), "https://uni.example/a"

    async def known(url):
        return weighed(WORK)

    async def archived(url):
        return await fetch(url), f"https://web.archive.org/web/20260503101112/{url}"

    deps.search, deps.fetch = search, closed
    deps.open_copy, deps.archived_copy, deps.look_up = free, archived, known
    with open_client() as client:
        body = {"question": "Do heat pumps save money?", "depth": "quick"}
        run = client.post("/api/runs", json=body).json()
        events = follow(client, run["id"], "done")
        report = next(e for e in events if e["type"] == "report")
        copies = {s["url"]: s["copy"] for s in report["sources"]}
        assert copies == {
            study: "https://uni.example/a",
            "https://gone.example/a": "https://web.archive.org/web/20260503101112/https://gone.example/a",
        }
        assert not any(e["preview"] for s in report["sources"] for e in s["evidence"])
