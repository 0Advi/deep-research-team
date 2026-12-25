"""Checks done in plain code, so a model cannot talk its way past them."""

import re
from difflib import SequenceMatcher

CITATION = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")
# "Source 3" or "sources 3, 4 and 5" in a sentence. "Source 3, 24 percent" names only the first.
NAMED = re.compile(r"\bsource \d+|\bsources \d+(?:(?:, \d+)*,? (?:and|or) \d+)?", re.I)
MAX_SKIPPED = 0.15  # share of a quote's length that may be left out of the source's wording
NEGATIONS = {"not", "no", "never", "without", "nor", "none", "neither", "hardly", "rarely"}
# Chinese and Japanese put no spaces between words, so each character counts as one.
UNSPACED = "\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff"
WORD = re.compile(rf"[{UNSPACED}]|[^\W{UNSPACED}]+")


def words(text: str) -> list[str]:
    text = text.lower().replace("’", "'").replace("cannot", "can not")
    return WORD.findall(re.sub(r"n't\b", " not", text))


def same_word(a: str, b: str) -> bool:
    """True for equal words and for small typos in long ones, never for numbers."""
    if a == b:
        return True
    if len(a) < 6 or a[0] != b[0] or any(c.isdigit() for c in a + b):
        return False
    return SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.8


def follows(q: list[str], t: list[str], start: int, spare: int) -> bool:
    """True if q's words appear in t in order from `start`, skipping at most `spare` words of t."""
    at = start
    for word in q:
        while at < len(t) and not same_word(word, t[at]):
            if spare == 0 or t[at] in NEGATIONS:
                return False
            spare, at = spare - 1, at + 1
        if at == len(t):
            return False
        at += 1
    return True


def quote_in_text(quote: str, text: str) -> bool:
    """True if the text really says this, allowing for small copying slips.

    Compares words only, so punctuation and spacing don't matter. A quote may leave out a few of
    the source's words, but never a "not", and it may not add or swap words: one changed word can
    turn a sentence around.
    """
    q, t = words(quote), words(text)
    if len(q) < 4:
        return False
    if f" {' '.join(q)} " in f" {' '.join(t)} ":
        return True
    spare = int(len(q) * MAX_SKIPPED)
    return any(same_word(q[0], w) and follows(q, t, n, spare) for n, w in enumerate(t))


def tidy_findings(findings: list[dict], limit: int) -> list[dict]:
    """Drop findings that repeat a quote from the same source, then keep the first few. A small
    model may give several quotes one and the same claim. Then each quote speaks for itself."""
    kept: list[dict] = []
    for f in findings:
        quote = f" {' '.join(words(f['quote']))} "
        seen = [f" {' '.join(words(k['quote']))} " for k in kept if k["source"] == f["source"]]
        if not any(quote in other or other in quote for other in seen):
            kept.append(f)
    claims = [f["claim"] for f in kept]
    return [f | {"claim": f["quote"]} if claims.count(f["claim"]) > 1 else f for f in kept[:limit]]


def number_sources(findings: list[dict]) -> list[dict]:
    """Give each distinct source a number, in order of first use."""
    sources: dict[str, dict] = {}
    for f in findings:
        source = sources.setdefault(
            f["url"],
            {
                "n": len(sources) + 1,
                "url": f["url"],
                "title": f["title"],
                "date": f.get("date", ""),  # runs saved by an older version lack it
                "evidence": [],
            },
        )
        source["evidence"].append(
            {
                "id": f["id"],
                "claim": f["claim"],
                "quote": f["quote"],
                "preview": f.get("preview", False),
            }
        )
    return list(sources.values())


def cited_numbers(text: str) -> set[int]:
    return {int(n) for group in CITATION.findall(text) for n in group.split(",")}


def without_citations(text: str) -> str:
    return re.sub(r"\s+([.,;:!?])", r"\1", CITATION.sub("", text)).strip()


def cited_statements(draft: str) -> list[dict]:
    """Split a report into sentences and list items, and return those that cite something."""
    statements = []
    for line in draft.splitlines():
        line = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", line).strip()
        if line.startswith("#"):
            continue
        # A citation may follow the full stop, so only split before the next sentence's capital.
        for sentence in re.split(r"(?<=[.!?\]])\s+(?=[A-Z\"“(*])", line):
            if cited := cited_numbers(sentence):
                statements.append({"text": without_citations(sentence), "cited": sorted(cited)})
    return statements


def numbers(text: str) -> set[str]:
    found = re.findall(r"\d+(?:[.,]\d+)*", text)
    return {re.sub(r"\.0+$", "", n.replace(",", "")) for n in found}


def unsupported_numbers(statement: dict, sources: list[dict], allowed: str = "") -> str | None:
    """A reason if a figure in the statement is missing from every quote it cites."""
    cited = [s for s in sources if s["n"] in statement["cited"]]
    if not cited:
        return None  # citation_problems reports citations that point nowhere
    quotes = " ".join(e["quote"] for s in cited for e in s["evidence"])
    known = {str(s["n"]) for s in sources}
    stated = NAMED.sub(lambda m: "" if numbers(m[0]) <= known else m[0], statement["text"])
    missing = numbers(stated) - numbers(quotes) - numbers(allowed)
    if not missing:
        return None
    listed = ", ".join(sorted(missing))
    return f"The cited quotes do not contain this figure: {listed}"


def citation_problems(draft: str, source_count: int) -> list[str]:
    problems = []
    cited = cited_numbers(draft)
    unknown = sorted(n for n in cited if not 1 <= n <= source_count)
    if unknown:
        problems.append(f"These citations point to no source: {unknown}")
    if not cited - set(unknown):
        problems.append("The report cites no sources")
    body = re.split(r"(?mi)^#+\s*open questions.*$", draft)[0]
    body = re.sub(r"(?m)^#+\s.*$", "\n", body)  # a paragraph may directly follow its heading
    for paragraph in re.split(r"\n\s*\n", body):
        if len(paragraph) > 200 and not CITATION.search(paragraph):
            start = " ".join(paragraph.split()[:6])[:60]
            problems.append(f'The paragraph that starts with "{start}" has no citation')
    return problems


def unused_pins(draft: str, sources: list[dict], pinned: list[str]) -> list[str]:
    """Problems for the sources that the user insisted on and the draft doesn't cite."""
    cited = cited_numbers(draft)
    return [
        f"Source {s['n']} was pinned but is not cited"
        for s in sources
        if s["n"] not in cited and any(e.get("id") in pinned for e in s["evidence"])
    ]


def strip_unknown_citations(draft: str, source_count: int) -> str:
    def fix(match: re.Match) -> str:
        keep = [n for n in re.findall(r"\d+", match[2]) if 1 <= int(n) <= source_count]
        return f"{match[1]}[{', '.join(keep)}]" if keep else ""

    return re.sub(r"([ \t]*)" + CITATION.pattern, fix, draft)
