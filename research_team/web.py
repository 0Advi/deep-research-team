"""Web search and a page reader that refuses to reach private networks.

Models choose which URLs to open, and web pages can try to steer models. So every hop is
resolved here, checked, and then connected to by that same IP address: the name cannot be
re-resolved to something private between the check and the request.
"""

import asyncio
import html
import ipaddress
import re
import socket
import textwrap

import httpx
import trafilatura
from ddgs import DDGS
from ddgs.engines.yahoo import Yahoo
from ddgs.exceptions import DDGSException

from .library import pdf_pages

MAX_BYTES, MAX_REDIRECTS, SEARCH_ATTEMPTS = 5_000_000, 5, 3
USER_AGENT = "Mozilla/5.0 (compatible; research-reader/1.0)"
LINK = re.compile(r"https?://[^\s<>\"']+")
PUBLISHED = re.compile(r"Published: (\d{4}-\d\d-\d\d)\n")

# On Yahoo's page, some results contain all the results after them. `ddgs` takes every text inside
# a result, so without the [1] a quote from one site would be credited to another.
Yahoo.elements_xpath = Yahoo.elements_xpath | {
    "title": "(.//div[contains(@class, 'Title')]//h3)[1]//text()",
    "body": "(.//div[contains(@class, 'Text')])[1]//text()",
}


class FetchError(Exception):
    """A page or search that could not be used. The message is shown to the model."""


async def public_address(host: str, port: int) -> str:
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as e:
        raise FetchError(f"Could not find the site {host}") from e
    addresses = [ipaddress.ip_address(info[4][0].split("%")[0]) for info in infos]
    if not addresses or not all(a.is_global and not a.is_multicast for a in addresses):
        raise FetchError("That address is not on the public internet")
    return str(min(addresses, key=lambda a: a.version))  # prefer IPv4


async def _get(client: httpx.AsyncClient, url: httpx.URL) -> tuple[httpx.Response, bytes]:
    if url.scheme not in ("http", "https") or not url.host:
        raise FetchError("Only http and https pages can be read")
    port = url.port or (443 if url.scheme == "https" else 80)
    address = await public_address(url.host, port)
    request = client.build_request(
        "GET",
        url.copy_with(host=address),
        headers={"Host": url.netloc.decode().rsplit("@", 1)[-1], "User-Agent": USER_AGENT},
        extensions={"sni_hostname": url.raw_host.decode()},
    )
    response = await client.send(request, stream=True)
    try:
        body = b""
        if not response.is_redirect:
            async for part in response.aiter_bytes():
                body += part
                if len(body) > MAX_BYTES:
                    raise FetchError("The page is too large to read")
        return response, body
    finally:
        await response.aclose()


def page_date(body: bytes) -> str:
    """The day a page says it was first published, or nothing."""
    strict = {"original_date": True, "extensive_search": False}  # better no date than a guess
    try:
        return trafilatura.extract_metadata(body, date_config=strict).date or ""
    except Exception:  # a page is worth reading without its date
        return ""


def published(text: str) -> str:
    """The date that `fetch_page` put above a page's text, or nothing."""
    found = PUBLISHED.match(text)
    return found[1] if found else ""


async def fetch_page(link: str) -> str:
    """Return the readable text of a public web page or PDF, below its date if it gives one."""
    try:
        url = httpx.URL(link)
        async with asyncio.timeout(30), httpx.AsyncClient(timeout=15, trust_env=False) as client:
            for _ in range(MAX_REDIRECTS):
                response, body = await _get(client, url)
                if not response.is_redirect:
                    break
                url = url.join(response.headers["location"])
            else:
                raise FetchError("The page redirected too many times")
    except (httpx.HTTPError, httpx.InvalidURL, TimeoutError) as e:
        raise FetchError(f"Could not open the page ({type(e).__name__})") from e
    if response.status_code >= 400:
        raise FetchError(f"The site answered with error {response.status_code}")

    kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
    if kind == "application/pdf" or body.startswith(b"%PDF"):
        try:
            text = "\n\n".join(await asyncio.to_thread(pdf_pages, body))
        except Exception as e:
            raise FetchError("The PDF could not be read") from e
    elif kind in ("text/html", "application/xhtml+xml", ""):
        text = await asyncio.to_thread(trafilatura.extract, body, include_comments=False)
        if text and (day := await asyncio.to_thread(page_date, body)):
            text = f"Published: {day}\n{text}"  # so that the model can judge its age as well
    elif kind.startswith("text/") or kind == "application/json":
        text = body.decode(response.encoding or "utf-8", "replace")
    else:
        raise FetchError(f"Cannot read this type of file ({kind})")
    if not text or not text.strip():
        raise FetchError("The page has no readable text. It may need JavaScript or a login")
    return text


def paper(item: dict) -> dict:
    """One Crossref record as a search result. Abstracts arrive as XML."""
    abstract = html.unescape(re.sub(r"<[^>]+>", " ", item["abstract"]))
    year = (item.get("issued", {}).get("date-parts") or [[None]])[0][0]
    details = ", ".join(str(d) for d in [*item.get("container-title", [])[:1], year] if d)
    title = textwrap.shorten(html.unescape(item["title"][0]), 110)
    return {
        "url": f"https://doi.org/{item['DOI']}",
        "title": f"{title} ({details})" if details else title,
        "text": re.sub(r"\s+", " ", abstract).strip()[:2500],
        "date": str(year or ""),
        "authors": authors(item.get("author", [])),
    }


def authors(people: list[dict]) -> str:
    """Names as reference managers want them: "Meyer, Anna and Kim, Bo"."""
    names = [", ".join(filter(None, (p.get("family"), p.get("given")))) for p in people]
    return " and ".join(name for name in names if name)


async def search_papers(query: str, limit: int = 5) -> list[dict]:
    """Return [{url, title, text, date}] of journal articles, with abstracts, from Crossref."""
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
    return [paper(i) for i in items if i.get("title") and i.get("abstract")]


async def search_web(query: str, tavily_key: str | None = None, limit: int = 6) -> list[dict]:
    """Return [{url, title, text}] for a query, using Tavily if a key is set."""
    if tavily_key:
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.post(
                    "https://api.tavily.com/search",
                    headers={"Authorization": f"Bearer {tavily_key}"},
                    json={"query": query, "max_results": limit},
                )
                response.raise_for_status()
        except httpx.HTTPError as e:
            raise FetchError(f"Tavily search failed ({type(e).__name__})") from e
        return [
            {"url": r["url"], "title": r["title"], "text": r["content"]}
            for r in response.json()["results"]
        ]
    # The free engines often answer "no results" to a query that works a moment later.
    for attempt in range(SEARCH_ATTEMPTS):
        try:
            async with asyncio.timeout(30):
                rows = await asyncio.to_thread(DDGS(timeout=10).text, query, max_results=limit)
            break
        except (DDGSException, TimeoutError) as e:
            if attempt == SEARCH_ATTEMPTS - 1:
                raise FetchError("The search returned nothing. Try different words") from e
            await asyncio.sleep(attempt + 1)
    return [
        {"url": r["href"], "title": textwrap.shorten(r["title"], 110), "text": r["body"]}
        for r in rows
        if r["href"]
    ]
