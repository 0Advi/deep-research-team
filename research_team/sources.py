"""What kind of source each page is, and whether two sources are really two.

Five sites can repeat one press release, and then five citations are worth one. Plain code judges
this, so it needs no model and no page can talk its way past it.
"""

import re
import zlib
from hashlib import blake2b
from urllib.parse import urlsplit

from .verify import words

PHRASE, MOST_WORDS = 8, 20_000  # words in a phrase, and words looked at in one text
PLACES = 2**15  # bits in a fingerprint
# Share of the shorter text that the other one has to contain. On real pages, copies of a press
# release shared over 70%, a preview included, and other articles on the same news under 40%.
COPIED, FEWEST = 0.5, 8  # with fewer phrases than this, a text is too short to judge

PAPERS = (
    "academic.oup.com",
    "arxiv.org",
    "biorxiv.org",
    "cell.com",
    "dl.acm.org",
    "doi.org",
    "europepmc.org",
    "frontiersin.org",
    "ieeexplore.ieee.org",
    "jamanetwork.com",
    "journals.plos.org",
    "jstor.org",
    "link.springer.com",
    "mdpi.com",
    "medrxiv.org",
    "nejm.org",
    "onlinelibrary.wiley.com",
    "pmc.ncbi.nlm.nih.gov",
    "pnas.org",
    "pubmed.ncbi.nlm.nih.gov",
    "sciencedirect.com",
    "ssrn.com",
    "tandfonline.com",
    "thelancet.com",
)
# A DOI in the address, or a paper in Nature, which has its news under "articles" too.
PAPER = re.compile(r"\b10\.\d{4,9}/|\bnature\.com/articles/s\d")
PUBLIC_BODIES = ("europa.eu", "gc.ca", "iea.org", "imf.org", "oecd.org", "un.org", "worldbank.org")
OPEN_TO_ALL = (
    "blogspot.com",
    "facebook.com",
    "linkedin.com",
    "medium.com",
    "quora.com",
    "reddit.com",
    "stackexchange.com",
    "stackoverflow.com",
    "substack.com",
    "tumblr.com",
    "wikipedia.org",
    "wordpress.com",
    "x.com",
    "youtube.com",
)
# Sites that pass on anybody's press releases, and the folders where other sites keep theirs.
RELEASES = re.compile(r"(news|press|business)-?wire|\b(press|news|media)-?releases?\b|\bprweb\.com")
KINDS = {
    "document": "uploaded document",
    "paper": "research paper",
    "official": "government or public body",
    "university": "university",
    "press_release": "press release",
    "community": "site where anyone can post",
    "website": "",  # nothing can be told from the address
}


def host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").removeprefix("www.")
    except ValueError:
        return ""


def within(name: str, sites: tuple[str, ...]) -> bool:
    return any(name == site or name.endswith(f".{site}") for site in sites)


def kind(url: str) -> str:
    """One of KINDS, as far as the address tells."""
    if url.startswith("doc://"):
        return "document"
    name = host(url)
    if within(name, PAPERS) or PAPER.search(url):
        return "paper"
    if within(name, PUBLIC_BODIES) or re.search(
        r"(^|\.)(gov|mil|govt|gouv|gob|gub)(\.[a-z]{2})?$|\.int$|\.go\.[a-z]{2}$|(^|\.)gc\.ca$",
        name,
    ):
        return "official"
    if re.search(r"\.edu$|\.(edu|ac)\.[a-z]{2}$", name):
        return "university"
    if within(name, OPEN_TO_ALL):
        return "community"
    if RELEASES.search(url):
        return "press_release"
    return "website"


def fingerprint(text: str) -> bytes:
    """A packed bitmap in which each phrase of the text sets the bit that its hash picks.

    It takes about a kilobyte, so a run can keep one for every page when it can't keep the pages.
    """
    w, bits = words(text)[:MOST_WORDS], 0
    for i in range(len(w) - PHRASE + 1):
        phrase = " ".join(w[i : i + PHRASE]).encode()
        bits |= 1 << int.from_bytes(blake2b(phrase, digest_size=4).digest()) % PLACES
    return zlib.compress(bits.to_bytes(PLACES // 8))


def same_text(a: bytes, b: bytes) -> bool:
    """True if at least half of the shorter text also stands, word for word, in the other one."""
    one, other = (int.from_bytes(zlib.decompress(p)) if p else 0 for p in (a, b))
    fewer, more = sorted((one.bit_count(), other.bit_count()))
    if fewer < FEWEST:
        return False
    chance = more / PLACES  # share of the bits that would match even if no phrase did
    return (one & other).bit_count() / fewer - chance >= COPIED * (1 - chance)


def same_document(a: str, b: str) -> bool:
    return a.startswith("doc://") and a.split("/")[:3] == b.split("/")[:3]


def same_publisher(a: str, b: str) -> bool:
    one, other = host(a), host(b)
    if "paper" in (kind(a), kind(b)) or within(one, OPEN_TO_ALL) or RELEASES.search(one):
        return False  # many different people publish at these addresses
    return bool(one and other) and (within(one, (other,)) or within(other, (one,)))


def describe(sources: list[dict], prints: dict[str, bytes]) -> list[dict]:
    """Add each source's kind, and the number of an earlier source it is not independent of."""
    described: list[dict] = []
    for source in sources:
        url, linked = source["url"], {}
        for earlier in described:
            for why, same in (
                ("text", same_text(prints.get(url, b""), prints.get(earlier["url"], b""))),
                ("document", same_document(url, earlier["url"])),
                ("publisher", same_publisher(url, earlier["url"])),
            ):
                if same and why not in linked:  # point at the first of a chain of copies
                    linked[why] = earlier["same_as"] if earlier["why"] == why else earlier["n"]
        why = next((w for w in ("text", "document", "publisher") if w in linked), "")
        described.append(source | {"kind": kind(url), "same_as": linked.get(why), "why": why})
    return described


def original(source: dict) -> int:
    """The number of the first source that carries this source's text."""
    return source["same_as"] if source.get("why") == "text" else source["n"]


def independent(sources: list[dict]) -> int:
    return sum(s.get("same_as") is None for s in sources)


def balance(sources: list[dict], stances: dict[str, str]) -> dict[str, list[int]] | None:
    """The numbers of the sources that say yes to the question, that say no, and that say both or
    leave it open. None if fewer than two take a side."""
    sides: dict[str, list[int]] = {"yes": [], "no": [], "open": []}
    for source in sources:
        said = {stances.get(e["id"]) for e in source["evidence"]} & {"yes", "no"}
        sides[said.pop() if len(said) == 1 else "open"].append(source["n"])
    return sides if len(sides["yes"]) + len(sides["no"]) > 1 else None


def notes(source: dict, names: dict[int, str] | None = None) -> list[str]:
    """What to tell a reader about a source, in a few words each. `names` replaces the numbers."""
    same_as = source.get("same_as")
    other = (names or {}).get(same_as, f"source {same_as}")
    found = [
        source.get("study") or KINDS[source.get("kind", "website")],
        f"published {source['date']}" if source.get("date") else "",
        f"same {source['why']} as {other}" if same_as else "",
        "tried to give orders to AI" if source.get("orders") else "",
    ]
    return [note for note in found if note]


def only_copies(statement: dict, sources: list[dict]) -> str | None:
    """A reason if a statement cites several sources that all carry one text."""
    cited = [s for s in sources if s["n"] in statement["cited"]]
    if len(cited) < 2 or len({original(s) for s in cited}) > 1:
        return None
    numbers = [str(s["n"]) for s in cited]
    listed = f"{', '.join(numbers[:-1])} and {numbers[-1]}"
    return f"Sources {listed} carry the same text, so they count as one source"
