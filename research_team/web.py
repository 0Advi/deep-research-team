"""Web search and a page reader that refuses to reach private networks.

Models choose which URLs to open, and web pages can try to steer models. So every hop is
resolved here, checked, and then connected to by that same IP address: the name cannot be
re-resolved to something private between the check and the request.
"""

import asyncio
import ipaddress
import re
import socket
import textwrap
import time
from datetime import UTC, datetime, timedelta

import httpx
import trafilatura
from ddgs import DDGS
from ddgs.engines.yahoo import Yahoo
from ddgs.exceptions import DDGSException

from .guard import readable
from .library import pdf_pages, safe_xml

MAX_BYTES, MAX_REDIRECTS = 5_000_000, 5
# The free search engines turn programs away that ask too often. Yahoo answered when no other did,
# so it goes first. Each entry is whom to ask, and how many seconds to wait before that.
SEARCH_ATTEMPTS = (("yahoo", 0), ("auto", 0.5), ("yahoo", 3))
APART = 1.2  # seconds between the starts of two searches
MOST_RESULTS = 10
USER_AGENT = "Mozilla/5.0 (compatible; research-reader/1.0)"
LINK = re.compile(r"https?://[^\s<>\"']+")
AD = re.compile(r"bing\.com/aclick|duckduckgo\.com/y\.js|googleadservices\.|google\.[a-z.]+/aclk")
# In front of the text of a search result: "Jul 8, 2026 · " or "3 days ago · "
DATED = re.compile(r"(?:([A-Z][a-z]{2} \d{1,2}, \d{4})|(\d+) (hour|day|week)s? ago) [·—-]+ ")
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
        text = await asyncio.to_thread(readable, body)
        if text and (day := await asyncio.to_thread(page_date, body)):
            text = f"Published: {day}\n{text}"  # so that the model can judge its age as well
    elif kind in ("application/xml", "text/xml"):
        text = await asyncio.to_thread(article_text, body)
    elif kind.startswith("text/") or kind == "application/json":
        text = body.decode(response.encoding or "utf-8", "replace")
    else:
        raise FetchError(f"Cannot read this type of file ({kind})")
    if not text or not text.strip():
        raise FetchError("The page has no readable text. It may need JavaScript or a login")
    return text


def article_text(body: bytes) -> str:
    """The headings and paragraphs of a journal article in XML."""
    try:
        root = safe_xml(body)
    except ValueError as e:
        raise FetchError("The file could not be read") from e
    main = root.find(".//body")
    parts = (main if main is not None else root).iter("title", "p", "td")
    return "\n".join(" ".join("".join(part.itertext()).split()) for part in parts)


async def ask(address: str, **params) -> dict:
    """What a public service answers, or nothing."""
    headers = {"User-Agent": USER_AGENT}
    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=True) as client:
            reply = await client.get(address, params=params, headers=headers)
            reply.raise_for_status()
            answer = reply.json()
    except (httpx.HTTPError, ValueError):
        return {}
    return answer if isinstance(answer, dict) else {}


async def archived_copy(link: str) -> tuple[str, str] | None:
    """What the Internet Archive has kept of a page, and where."""
    answer = await ask("https://archive.org/wayback/available", url=link)
    found = (answer.get("archived_snapshots") or {}).get("closest") or {}
    if found.get("status") != "200":
        return None
    at = f"https://web.archive.org/web/{found['timestamp']}"
    try:
        return await fetch_page(
            f"{at}id_/{link}"
        ), f"{at}/{link}"  # id_: without its own bar on top
    except FetchError:
        return None


_free_from = 0.0  # when the next search may start


async def _in_turn() -> None:
    """Wait until enough time has gone by since the last search began."""
    global _free_from
    start = max(time.monotonic(), _free_from)
    _free_from = start + APART
    await asyncio.sleep(start - time.monotonic())


async def search_web(query: str, tavily_key: str | None = None) -> list[dict]:
    """Return [{url, title, text, date}] for a query, using Tavily if a key is set."""
    if tavily_key:
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.post(
                    "https://api.tavily.com/search",
                    headers={"Authorization": f"Bearer {tavily_key}"},
                    json={"query": query, "max_results": MOST_RESULTS},
                )
                response.raise_for_status()
        except httpx.HTTPError as e:
            raise FetchError(f"Tavily search failed ({type(e).__name__})") from e
        return [
            {"url": r["url"], "title": r["title"], "text": r["content"], "date": ""}
            for r in response.json()["results"]
        ]
    problem: Exception | None = None
    for engine, wait in SEARCH_ATTEMPTS:
        await asyncio.sleep(wait)
        await _in_turn()
        ask_ = DDGS(timeout=10).text
        try:
            async with asyncio.timeout(30):
                rows = await asyncio.to_thread(
                    ask_, query, max_results=MOST_RESULTS, backend=engine
                )
        except (DDGSException, TimeoutError) as e:
            problem = e
            continue
        # Some engines lead to their own redirects ("/go/v1/..."), which nobody else can open.
        real = [r for r in rows if LINK.match(r["href"] or "") and not AD.search(r["href"])]
        if real:
            return [found_on_web(r) for r in real]
    raise FetchError("The search returned nothing. Try different words") from problem


def found_on_web(row: dict) -> dict:
    """A search result. Some engines put its date in front of the text, and there it would get into
    quotes."""
    text, date = row["body"], ""
    if dated := DATED.match(text):
        text = text[dated.end() :]
        if dated[1]:
            date = datetime.strptime(dated[1], "%b %d, %Y").date().isoformat()
        else:
            ago = timedelta(**{f"{dated[3]}s": int(dated[2])})
            date = (datetime.now(UTC) - ago).date().isoformat()
    title = textwrap.shorten(row["title"], 110)
    return {"url": row["href"], "title": title, "text": text, "date": date}
