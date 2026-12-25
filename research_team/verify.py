"""Checks done in plain code, so a model cannot talk its way past them."""

import re
from difflib import SequenceMatcher

CITATION = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")
MATCH_THRESHOLD = 0.85


def words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def quote_in_text(quote: str, text: str) -> bool:
    """True if the quote appears in the text, allowing for small copying slips.

    Compares words only, so punctuation and spacing don't matter. The fuzzy path needs one
    window of the text, about as long as the quote, to share 85% of its words in order.
    Numbers must match exactly: a changed figure is the slip that matters most.
    """
    q, t = words(quote), words(text)
    if len(q) < 4:
        return False
    if f" {' '.join(q)} " in f" {' '.join(t)} ":
        return True
    q_set, size = set(q), len(q)
    numbers = {w for w in q if any(c.isdigit() for c in w)}
    for start in range(max(1, len(t) - size + 1)):
        window = t[start : start + size]
        if len(q_set.intersection(window)) < MATCH_THRESHOLD * len(q_set):
            continue
        if not numbers.issubset(window):
            continue
        blocks = SequenceMatcher(None, q, window, autojunk=False).get_matching_blocks()
        if sum(b.size for b in blocks) >= MATCH_THRESHOLD * size:
            return True
    return False


def tidy_findings(findings: list[dict], limit: int) -> list[dict]:
    """Drop findings that repeat a quote from the same source, then keep the first few."""
    kept: list[dict] = []
    for f in findings:
        quote = f" {' '.join(words(f['quote']))} "
        seen = [f" {' '.join(words(k['quote']))} " for k in kept if k["source"] == f["source"]]
        if not any(quote in other or other in quote for other in seen):
            kept.append(f)
    return kept[:limit]


def usable(findings: list[dict], rejected: dict[str, str]) -> list[dict]:
    return [f for f in findings if f["verified"] and f["id"] not in rejected]


def number_sources(findings: list[dict]) -> list[dict]:
    """Give each distinct source a number, in order of first use."""
    sources: dict[str, dict] = {}
    for f in findings:
        source = sources.setdefault(
            f["url"], {"n": len(sources) + 1, "url": f["url"], "title": f["title"], "evidence": []}
        )
        source["evidence"].append({"claim": f["claim"], "quote": f["quote"]})
    return list(sources.values())


def cited_numbers(text: str) -> set[int]:
    return {int(n) for group in CITATION.findall(text) for n in group.split(",")}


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
                text = re.sub(r"\s+([.,;:!?])", r"\1", CITATION.sub("", sentence)).strip()
                statements.append({"text": text, "cited": sorted(cited)})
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
    missing = numbers(statement["text"]) - numbers(quotes) - numbers(allowed)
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
    uncited = [
        p
        for p in re.split(r"\n\s*\n", body)
        if len(p) > 200 and not p.lstrip().startswith("#") and not CITATION.search(p)
    ]
    if uncited:
        noun = "paragraph has" if len(uncited) == 1 else "paragraphs have"
        problems.append(f"{len(uncited)} {noun} no citation")
    return problems


def strip_unknown_citations(draft: str, source_count: int) -> str:
    def fix(match: re.Match) -> str:
        keep = [n for n in re.findall(r"\d+", match[1]) if 1 <= int(n) <= source_count]
        return f"[{', '.join(keep)}]" if keep else ""

    return CITATION.sub(fix, draft)
