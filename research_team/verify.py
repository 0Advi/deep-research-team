"""Checks done in plain code, so a model cannot talk its way past them."""

import re
from collections.abc import Callable
from difflib import SequenceMatcher

CITATION = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")
# "Source 3" or "sources 3, 4 and 5" in a sentence. "Source 3, 24 percent" names only the first.
NAMED = re.compile(r"\bsource \d+|\bsources \d+(?:(?:, \d+)*,? (?:and|or) \d+)?", re.I)
MAX_SKIPPED = 0.15  # share of a quote's length that may be left out of the source's wording
NEGATIONS = {"not", "no", "never", "without", "nor", "none", "neither", "hardly", "rarely"}
# Chinese and Japanese put no spaces between words, so each character counts as one.
UNSPACED = "\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff"
WORD = re.compile(rf"[{UNSPACED}]|[^\W{UNSPACED}]+")
PIECE = re.compile(rf"[{UNSPACED}]|[^\s{UNSPACED}]+")  # a word with what is stuck to it
LEFT_OUT_HERE = "[Part of this page was left out here]"  # in what a researcher sees of a long page
AROUND = 260  # characters shown on each side of a quote
# Where the words of a sentence come from: how many sources may be behind it, how many of its words
# another one has to explain, or half as many with a figure, and which share all of them together
MOST_BEHIND, EXPLAINS, KNOWN = 3, 4, 0.4
WHOLE = 0.85  # share of a quoted sentence that a statement needs, to be a copy of it
# Words that change what a sentence says. A copy that lacks one of them is none.
DECISIVE = NEGATIONS | set(
    "may might could can only some up if unless except about almost nearly less more fewer least "
    "most often sometimes usually claims claimed claim projected expected estimated mice "
    "rats".split()
)
# What ends with a full stop without ending a sentence. "No." counts only in front of a number.
SHORT_FORM = re.compile(
    r"(?:^|[\s(])(?:(?:[A-Z]\.)*[A-Z]|e\.g|i\.e|etc|vs|approx|ca|cf|al|pp?|sec|vol|art|fig|dr|mrs?|ms|"
    r"prof|st|inc|ltd|co|corp|dept|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec|no)\.$",
    re.I,
)
# What may stand between two parts of a sentence that each say something of their own
JOINS = re.compile(r"[\s,;:.–—-]*(?:(?:and|but|while|whereas|with)\s+)?", re.I)
# A part that begins like this says how it hangs together with the one before. That is a claim, too.
DEPENDS = re.compile(
    r"(?:because|since|so|therefore|thus|hence|which|who|that|due|as|leading|causing|making|"
    r"meaning|if|unless|when|than|to|of|or|nor|not|except|only)\b",
    re.I,
)
SHORTEST_PART = 5  # words
COMMON = set(
    "the and for that this these those with their they them was were are had has have been from "
    "but who which its our your his her than then there here over into also such very".split()
)
CLOSE, LONGEST_QUOTE = (
    0.4,
    300,
)  # share of the words, and characters, of a quote to put in its place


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


def follows(q: list[str], t: list[str], start: int, spare: int) -> int | None:
    """Where q ends in t, if its words appear there in order from `start`, skipping at most `spare`
    words of t."""
    at = start
    for word in q:
        while at < len(t) and not same_word(word, t[at]):
            if spare == 0 or t[at] in NEGATIONS:
                return None
            spare, at = spare - 1, at + 1
        if at == len(t):
            return None
        at += 1
    return at


def found_at(q: list[str], t: list[str]) -> tuple[int, int] | None:
    """The first and the last place, counted in words, of what quote_in_text accepts."""
    size, spare = len(q), int(len(q) * MAX_SKIPPED)
    for n in range(len(t) - size + 1):
        if t[n : n + size] == q:
            return n, n + size
    for n, word in enumerate(t):
        if same_word(q[0], word) and (end := follows(q, t, n, spare)):
            return n, end
    return None


def quote_in_text(quote: str, text: str) -> bool:
    """True if the text really says this, allowing for small copying slips.

    Compares words only, so punctuation and spacing don't matter. A quote may leave out a few of
    the source's words, but never a "not", and it may not add or swap words: one changed word can
    turn a sentence around.
    """
    q, t = words(quote), words(text)
    return len(q) >= 4 and found_at(q, t) is not None


def around(quote: str, text: str) -> tuple[str, str]:
    """What stands right before and after a quote in its source, so that a reader sees it in its
    place. Both are empty if the quote is not in there."""
    pieces = [(m, word) for m in PIECE.finditer(text) for word in words(m[0])]
    q = words(quote)
    found = found_at(q, [word for _, word in pieces]) if q else None
    if not found:
        return "", ""
    first, last = pieces[found[0]][0], pieces[found[1] - 1][0]
    start = first.start() + re.search(r"\w", first[0]).start()
    end = last.end() - len(re.search(r"[^\w%°]*$", last[0])[0])
    before = " ".join(text[:start].rpartition(LEFT_OUT_HERE)[2].split())
    before = re.sub(r"^Published: \d{4}-\d\d-\d\d ?", "", before)
    after = " ".join(text[end:].partition(LEFT_OUT_HERE)[0].split())
    if re.search(r"[^\w\s]$", quote.strip()):  # it brings its own full stop
        after = re.sub(r"^[^\w\s]+\s*", "", after)
    if len(before) > AROUND:
        near = before[-AROUND:]
        sentence = re.search(r"[.!?]\s+(?=\S.{40})", near)
        before = near[sentence.end() :] if sentence else f"… {near.partition(' ')[2]}"
    if len(after) > AROUND:
        near = after[:AROUND]
        ends = [m.end() for m in re.finditer(r"[.!?](?=\s)", near) if m.end() > 40]
        after = near[: ends[-1]] if ends else f"{near.rpartition(' ')[0]} …"
    return before, after


SAYS_NO = re.compile(
    r"\b(?:no|not|never|neither|nor|none|nobody|nothing|without|cannot|unproven|unsupported|"
    r"unlikely)\b|n['\u2019]t\b",
    re.I,
)


def at_odds(claim: str, quote: str) -> bool:
    """Whether only one of the two says no. A small model may write down what a source refutes as if
    the source had said it."""
    return bool(SAYS_NO.search(claim)) != bool(SAYS_NO.search(quote))


def quoted_sentences(quote: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+(?=[A-Z\"“(])", " ".join(quote.split())) if s]


def is_copy(statement: str, quote: str) -> bool:
    """Whether a statement is a sentence of this quote, word for word but for small slips. Then it
    needs nobody to say that the quote supports it."""
    said = words(statement)
    for sentence in quoted_sentences(quote):
        full = words(sentence)
        if len(full) < 5 or not WHOLE * len(full) <= len(said) <= len(full):
            continue
        if not (set(full) - set(said)) & DECISIVE and quote_in_text(statement, sentence):
            return True
    return False


def content(text: str) -> set[str]:
    """The words of a sentence that tell what it is about, whether it has one or several."""
    told = (w for w in words(text) if w.isdigit() or (len(w) > 2 and w not in COMMON))
    return {w.removesuffix("s") for w in told}


def quote_instead(statement: str, quotes: list[str], draft: str) -> str | None:
    """The sentence of these quotes that comes closest to a doubted statement, as a quote that can
    stand in its place. It is true to the source by its nature, and needs no model. None if none is
    close, or if the draft says it already. An answer that begins with yes or no can't be quoted."""
    if re.match(r"(?:yes|no|it depends)\b", statement, re.I):
        return None
    said, best, closest = content(statement), "", 0.0
    for sentence in (s for quote in quotes for s in quoted_sentences(quote)):
        theirs = content(sentence)
        if len(theirs) < 4 or len(sentence) > LONGEST_QUOTE:
            continue
        share = len(said & theirs) / max(1, min(len(said), len(theirs)))
        if share > closest:
            best, closest = sentence, share
    rest = content(draft.replace(statement, ""))
    if closest < CLOSE or len(content(best) & rest) > 0.9 * len(content(best)):
        return None
    return f"“{best.strip(' ."“”')}”"


def tidy_findings(findings: list[dict], limit: int) -> list[dict]:
    """Drop findings that repeat a quote from the same source, then keep the first few. If several
    quotes have one and the same claim, or a claim may say the opposite of its quote, the quote
    speaks for itself."""
    kept: list[dict] = []
    for f in findings:
        quote = f" {' '.join(words(f['quote']))} "
        seen = [f" {' '.join(words(k['quote']))} " for k in kept if k["source"] == f["source"]]
        if not any(quote in other or other in quote for other in seen):
            kept.append(f)
    claims = [f["claim"] for f in kept]
    return [
        f | {"claim": f["quote"]}
        if claims.count(f["claim"]) > 1 or at_odds(f["claim"], f["quote"])
        else f
        for f in kept[:limit]
    ]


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
                "link": f.get("link", ""),
                "copy": f.get("copy", ""),
                "authors": f.get("authors", ""),
                "study": f.get("study", ""),
                "read_at": f.get("read_at", ""),
                "orders": f.get("orders", 0),
                "evidence": [],
            },
        )
        source["evidence"].append(
            {
                "id": f["id"],
                "claim": f["claim"],
                "quote": f["quote"],
                "preview": f.get("preview", False),
                "before": f.get("before", ""),
                "after": f.get("after", ""),
            }
        )
    return list(sources.values())


def cited_numbers(text: str) -> set[int]:
    return {int(n) for group in CITATION.findall(text) for n in group.split(",")}


def ranges_spelled_out(text: str) -> str:
    """The same text with [2, 3, 4] for [2-4], as some models write it."""

    def each(match: re.Match) -> str:
        first, last = int(match[1]), int(match[2])
        if not 0 < last - first < 10:
            return match[0]
        return f"[{', '.join(map(str, range(first, last + 1)))}]"

    return re.sub(r"\[(\d{1,2})\s*[-–—]\s*(\d{1,2})\]", each, text)


def without_citations(text: str) -> str:
    text = re.sub(rf"(?i)\b(sources?) {CITATION.pattern}", r"\1 \2", text)  # "Source [1] says"
    return re.sub(r"\s+([.,;:!?])", r"\1", CITATION.sub("", text)).strip()


def statements(line: str) -> list[str]:
    """The sentences of a line of a report. The page cuts them in the same way (markdown.js)."""
    parts: list[str] = []
    # A citation may follow the full stop, so only split before the next one's capital.
    for part in re.split(r"(?<=[.!?\]])\s+(?=[A-Z\"“(*])", line.strip()):
        last = parts[-1] if parts else ""
        if SHORT_FORM.search(last) and not last.lower().endswith("no."):  # "Juliet B. Schor"
            parts[-1] = f"{last} {part}"
        else:
            parts.append(part)
    return parts


def by_sentence(draft: str, change: Callable[[str], str]) -> str:
    """The draft with each sentence and list item as `change` returns it. Headings stay. A line of
    which nothing is left is gone."""
    lines = []
    for line in draft.splitlines():
        mark, text = re.match(r"(\s*(?:(?:[-*+]|\d+[.)])\s+)?)(.*)", line).groups()
        if text and not text.startswith("#"):
            text = " ".join(filter(None, map(change, statements(text))))
            if not text:
                continue
        lines.append(mark + text)
    return "\n".join(lines)


def parts_of(sentence: str) -> list[dict]:
    """The parts of a sentence that each say something of their own and cite a source for it, as in
    "Sales rose by 3 percent in May [1], and prices fell [2]". Empty if it is one claim."""
    parts, start = [], 0
    for match in CITATION.finditer(sentence):
        text = sentence[start : match.start()]
        text = text[JOINS.match(text).end() :].strip()
        if DEPENDS.match(text) or len(words(text)) < SHORTEST_PART:
            return []
        parts.append({"text": text, "cited": sorted(cited_numbers(match[0]))})
        start = match.end()
    return parts if len(parts) > 1 and not words(sentence[start:]) else []


def cited_statements(draft: str) -> list[dict]:
    """Split a report into sentences and list items, and return those that cite something."""
    found = []

    def note(sentence: str) -> str:
        if cited := cited_numbers(sentence):
            statement = {"text": without_citations(sentence), "cited": sorted(cited)}
            found.append(statement | ({"parts": parts} if (parts := parts_of(sentence)) else {}))
        return sentence

    by_sentence(draft, note)
    return found


def replace_statement(draft: str, statement: str, new: str) -> str:
    """The draft with `new` in place of a statement that cites something, with its citations."""

    def change(sentence: str) -> str:
        if without_citations(sentence) != statement or not (cited := cited_numbers(sentence)):
            return sentence
        text, end = re.fullmatch(r"(.*?)([.!?]?)", new.strip(), re.S).groups()
        return f"{text} [{', '.join(map(str, sorted(cited)))}]{end or '.'}" if text else ""

    return by_sentence(draft, change)


def origins(sentence: str, quotes: list[tuple[int, str]]) -> list[int]:
    """The sources whose quotes the figures and words of a sentence come from, if that is plain. A
    sentence of a short answer often sums up several of them. `quotes` has them by their source."""
    said = content(sentence)
    left, figures, found = set(said), numbers(sentence), []
    theirs = [(n, content(quote), numbers(quote)) for n, quote in quotes]
    while len(found) < MOST_BEHIND:
        rest = [item for item in theirs if item[0] not in found]
        if not rest:
            break
        n, has, counted = max(
            rest, key=lambda item: (len(figures & item[2]), len(left & item[1]), -item[0])
        )
        if len(left & has) < (EXPLAINS if not figures & counted else EXPLAINS / 2):
            break
        found.append(n)
        left, figures = left - has, figures - counted
    return sorted(found) if len(said - left) >= KNOWN * len(said) else []


def cite_quotes(draft: str, sources: list[dict]) -> str:
    """Add citations to the sentences that have none, if their words come from quotes. Small writers
    forget some, most of all in the short answer. Whether the quotes support such a sentence is up
    to the fact checker, and without a citation it would not even look at it."""
    quotes = [(s["n"], e["quote"]) for s in sources for e in s["evidence"]]
    body, heading, rest = re.split(r"(?mi)(^#+\s*open questions.*$)", f"{draft}\n", maxsplit=1) + (
        [] if re.search(r"(?mi)^#+\s*open questions", draft) else ["", ""]
    )

    def change(sentence: str) -> str:
        if len(content(sentence)) < 5 or CITATION.search(sentence):
            return sentence
        if not (found := origins(sentence, quotes)):
            return sentence
        text, end = re.fullmatch(r"(.*?)([.!?]?)", sentence, re.S).groups()
        return f"{text} [{', '.join(map(str, found))}]{end}"

    return f"{by_sentence(body, change)}\n{heading}{rest}".strip()


def without_end(draft: str) -> str:
    """The draft without its open questions."""
    return re.split(r"(?mi)^#+\s*open questions", draft)[0].rstrip()


# A figure, and not the end of a name such as COVID-19, Omega-3 or CO2
FIGURE = re.compile(r"(?<![\dA-Za-z])(?<![A-Za-z]-)\d+(?:[.,]\d+)*|(?<=\b(?:mid|pre)-)\d+", re.I)


def numbers(text: str) -> set[str]:
    return {re.sub(r"\.0+$", "", n.replace(",", "")) for n in FIGURE.findall(text)}


# Words in front of a figure that stands for others: "more than 190" is true of 198.
MORE = r"(?:more|greater|higher|larger|longer|later) than|over|above|at least|after|exceed\w*"
LESS = r"(?:less|fewer|lower|smaller|shorter|earlier) than|under|below|before"
NEAR = r"about|around|nearly|almost|roughly|approximately|close to|some"
FITS = {
    MORE: lambda theirs, ours: theirs > ours,
    LESS: lambda theirs, ours: theirs < ours,
    NEAR: lambda theirs, ours: abs(theirs - ours) <= 0.1 * ours,
}


def as_number(figure: str) -> float:
    """A figure like 1430, 62.5 or, in a date or a version, 3.13.2, of which the start counts."""
    return float(re.match(r"\d+(?:\.\d+)?", figure)[0])


def is_year(figure: float) -> bool:
    return 1900 <= figure < 2100 and figure == int(figure)


def compared(text: str, quotes: str) -> set[str]:
    """The figures of a statement that only bound or round one that the quotes give. Whether it is
    the right one is a matter of meaning, and so for the model."""
    theirs, found = [as_number(n) for n in numbers(quotes)], set()
    for m in FIGURE.finditer(text):
        before = text[: m.start()].rstrip("$£€₹~ ")
        [figure] = numbers(m[0])
        ours = as_number(figure)
        alike = [their for their in theirs if is_year(their) == is_year(ours)]
        for phrase, fits in FITS.items():
            if re.search(rf"\b(?:{phrase})$", before, re.I):
                if any(fits(their, ours) for their in alike):
                    found.add(figure)
    return found


def unsupported_numbers(statement: dict, sources: list[dict], allowed: str = "") -> str | None:
    """A reason if a figure in the statement is missing from every quote it cites."""
    cited = [s for s in sources if s["n"] in statement["cited"]]
    if not cited:
        return None  # citation_problems reports citations that point nowhere
    quotes = " ".join(e["quote"] for s in cited for e in s["evidence"])
    quotes += "".join(f" {s.get('date', '').replace('-', ' ')}" for s in cited)  # "a study of 2025"
    known = {str(s["n"]) for s in sources}
    stated = NAMED.sub(lambda m: "" if numbers(m[0]) <= known else m[0], statement["text"])
    missing = numbers(stated) - numbers(quotes) - numbers(allowed) - compared(stated, quotes)
    if not missing:
        return None
    *others, last = sorted(missing, key=as_number)
    if not others:
        return f"The cited quotes do not contain this figure: {last}"
    return f"The cited quotes do not contain these figures: {', '.join(others)} and {last}"


NO_SOURCES = "The report cites no sources"


def citation_problems(draft: str, source_count: int) -> list[str]:
    problems = []
    cited = cited_numbers(draft)
    unknown = sorted(n for n in cited if not 1 <= n <= source_count)
    if unknown:
        problems.append(f"These citations point to no source: {unknown}")
    if not cited - set(unknown):
        problems.append(NO_SOURCES)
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
