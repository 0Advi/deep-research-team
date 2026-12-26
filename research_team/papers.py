"""Papers, looked up in free indexes: what kind of study one is, how much it counts, and its text,
or at least its abstract if the journal is closed.

One request to OpenAlex (https://openalex.org) brings all of that for most papers. Europe PMC and
Crossref step in where it knows nothing, or has had enough requests for a day.
"""

import html
import re
import textwrap
from dataclasses import dataclass, field

import httpx

from .web import FetchError, ask, fetch_page

DOI = re.compile(r"https?://(?:dx\.)?doi\.org/(10\.\S+)")
SHORTEST_PAPER = 4_000  # characters. Less than that is most likely only the abstract
LONGEST_ABSTRACT = 7_500
HARDLY_CITED = 10  # times. Below that, a paper from a journal that no index knows counts less
OPENALEX = "https://api.openalex.org/works"
EUROPE = "https://www.ebi.ac.uk/europepmc/webservices/rest"
FIELDS = (
    "id,ids,doi,title,publication_year,cited_by_count,is_retracted,indexed_in,primary_location,"
    "best_oa_location,locations,abstract_inverted_index,authorships"
)
# What kind of study it is, by the words in its title, or else in its abstract, and how much that
# counts. A review of many trials says more than one trial, and that more than an opinion.
KINDS = (
    (
        "review of studies",
        1.5,
        r"\b(?:systematic review|meta-?analys[ie]s|umbrella review|cochrane)\b",
    ),
    ("trial", 1.25, r"\brandomi[sz]ed\b|\bcontrolled trial\b|\bdouble-(?:masked|blind)"),
    ("laboratory or animal study", 0.7, r"\bin vitro\b|\b(?:mice|rats|murine|animal model)\b"),
    (
        "study",
        1.1,
        r"\b(?:cohort|longitudinal|cross-sectional|participants|respondents|survey(?:ed)? of|"
        r"difference-in-differences?|we (?:analy[sz]e|estimate|find|measure))\b|\bn ?= ?\d",
    ),
    (
        "overview",
        0.9,
        r"\b(?:narrative review|overview|this (?:article|paper) (?:reviews|discusses)|commentary|"
        r"editorial|opinion)\b",
    ),
)


@dataclass(frozen=True)
class Paper:
    title: str
    study: str  # what kind of study it is, in words for the reader
    worth: float  # how much it counts, next to 1 for any other page
    abstract: str = ""
    copies: dict[str, str] = field(default_factory=dict)  # what to load -> what to show


def paper_id(url: str) -> str:
    """What an index calls the paper at this address, such as "doi:10.1038/s41562-025", or nothing.
    Journals put it into their addresses in many ways."""
    if known := re.search(r"\b10\.\d{4,9}/[^\s?#&]+", url):
        end = r"(?:/(?:full|abstract|pdf|epdf|html|meta|fulltext))+$|\.(?:full|pdf|html)$|[/.]+$"
        return f"doi:{re.sub(end, '', known[0], flags=re.I)}"
    if known := re.search(r"nature\.com/articles/(s\d+[\w-]+)", url):
        return f"doi:10.1038/{known[1]}"
    if known := re.search(r"pubmed\.ncbi\.nlm\.nih\.gov/(\d+)", url):
        return f"pmid:{known[1]}"
    if known := re.search(r"/articles/PMC(\d+)", url):
        return f"pmcid:{known[1]}"
    return ""


def abstract_of(work: dict) -> str:
    """OpenAlex keeps an abstract as a list of its words with their places."""
    places = (work.get("abstract_inverted_index") or {}).items()
    words = sorted((place, word) for word, found in places for place in found)
    return html.unescape(" ".join(word for _, word in words))[:LONGEST_ABSTRACT]


def kind_of_study(title: str, abstract: str) -> tuple[str, float]:
    for text in (title, abstract[:2500]):
        for name, worth, words in KINDS:
            if re.search(words, text, re.I):
                return name, worth
    return "research paper", 1.0


def weighed(work: dict) -> Paper:
    """What a record of OpenAlex tells about a paper."""
    title, abstract = html.unescape(work.get("title") or ""), abstract_of(work)
    name, worth = kind_of_study(title, abstract)
    journal = (work.get("primary_location") or {}).get("source") or {}
    known = journal.get("is_core") or journal.get("is_in_doaj")
    known = known or "pubmed" in (work.get("indexed_in") or [])
    cited = work.get("cited_by_count") or 0
    if not known and cited < HARDLY_CITED:
        name, worth = f"{name} in a little-known journal", 0.7 * worth
    if cited:
        name += f", cited {cited} {'time' if cited == 1 else 'times'}"
    if work.get("is_retracted"):
        name, worth = "retracted paper", 0.0
    copies = {}
    if number := re.search(r"\d+$", (work.get("ids") or {}).get("pmcid") or ""):
        shown = f"https://europepmc.org/article/PMC/PMC{number[0]}"
        copies[f"{EUROPE}/PMC{number[0]}/fullTextXML"] = shown
    places = [work.get("best_oa_location"), *(work.get("locations") or [])]
    free = [place for place in places if place and place.get("is_oa")]
    for key in ("pdf_url", "landing_page_url"):
        for place in free:
            if (link := place.get(key)) and not DOI.match(link):
                copies.setdefault(link, link)
    return Paper(title, name, worth, abstract, copies)


async def look_up(url: str) -> Paper | None:
    """What the indexes know about the paper at this address. None if it is no paper, or unknown."""
    if not (name := paper_id(url)):
        return None
    work = await ask(f"{OPENALEX}/{name}", select=FIELDS)
    paper = weighed(work) if work.get("title") else None
    if paper and paper.abstract:
        return paper
    kind, _, number = name.partition(":")
    query = {"doi": f'doi:"{number}"', "pmid": f"ext_id:{number} AND src:med"}.get(kind)
    if not query:
        return paper
    found = await ask(f"{EUROPE}/search", query=query, resultType="core", format="json")
    [record] = ((found.get("resultList") or {}).get("result") or [{}])[:1]
    abstract = plain(record.get("abstractText") or "")[:LONGEST_ABSTRACT]
    if not abstract:
        return paper
    if paper:
        return Paper(paper.title, paper.study, paper.worth, abstract, paper.copies)
    return Paper(record["title"], *kind_of_study(record["title"], abstract), abstract)


async def open_copy(paper: Paper) -> tuple[str, str] | None:
    """The full text of a paper and where it is, if somebody keeps a free copy of it."""
    for link, shown in list(paper.copies.items())[:3]:
        try:
            text = await fetch_page(link)
        except FetchError:
            continue
        if len(text) >= SHORTEST_PAPER:
            return text, shown
    return None


# ---------- Searching ----------


def plain(text: str) -> str:
    """Text without the marks of HTML or XML."""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text))).strip()


def titled(title: str, *details: str | int | None) -> str:
    """The title with journal and year behind it, as the page and `report.bibtex` expect them."""
    known = ", ".join(str(detail) for detail in details if detail)
    title = textwrap.shorten(plain(title), 110)
    return f"{title} ({known})" if known else title


async def search_papers(query: str, limit: int = 6) -> list[dict]:
    """Return [{url, title, text, date, ...}] of journal articles, with their abstracts."""
    only = "has_abstract:true,is_retracted:false"
    found = await ask(OPENALEX, search=query, filter=only, per_page=limit, select=FIELDS)
    if works := [work for work in found.get("results") or [] if work.get("title")]:
        return [from_openalex(work) for work in works]
    return await search_crossref(query, limit)


def from_openalex(work: dict) -> dict:
    paper, year = weighed(work), work.get("publication_year")
    place = work.get("primary_location") or {}
    names = [(person.get("author") or {}).get("display_name") for person in work["authorships"]]
    return {
        "url": work.get("doi") or place.get("landing_page_url") or work["id"],
        "title": titled(paper.title, (place.get("source") or {}).get("display_name"), year),
        "text": paper.abstract[:2500],
        "date": str(year or ""),
        "authors": " and ".join(filter(None, names)),
        "study": paper.study,
        "worth": paper.worth,
    }


async def search_crossref(query: str, limit: int) -> list[dict]:
    params = {
        "query.bibliographic": query,
        "rows": limit,
        "filter": "has-abstract:true,type:journal-article",
        "select": "DOI,title,abstract,issued,container-title,author",
    }
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.get("https://api.crossref.org/works", params=params)
            response.raise_for_status()
            items = response.json()["message"]["items"]
    except (httpx.HTTPError, ValueError, KeyError) as e:
        raise FetchError(f"The search for papers failed ({type(e).__name__})") from e
    return [from_crossref(i) for i in items if i.get("title") and i.get("abstract")]


def from_crossref(item: dict) -> dict:
    """One Crossref record as a search result. Abstracts arrive as XML."""
    abstract = plain(item["abstract"])
    year = (item.get("issued", {}).get("date-parts") or [[None]])[0][0]
    study, worth = kind_of_study(item["title"][0], abstract)
    return {
        "url": f"https://doi.org/{item['DOI']}",
        "title": titled(item["title"][0], *item.get("container-title", [])[:1], year),
        "text": abstract[:2500],
        "date": str(year or ""),
        "authors": authors(item.get("author", [])),
        "study": study,
        "worth": worth,
    }


def authors(people: list[dict]) -> str:
    """Names as reference managers want them: "Meyer, Anna and Kim, Bo"."""
    names = [", ".join(filter(None, (p.get("family"), p.get("given")))) for p in people]
    return " and ".join(name for name in names if name)
