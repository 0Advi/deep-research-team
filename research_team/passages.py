"""Finds, in plain code, the sentences of many pages that could answer a question.

A small model on a laptop reads about 200 tokens a second and writes 17. Searching whole pages for
quotes and copying them took it a minute for each researcher, and it copied some of them wrong. So
it only gets the best sentences to judge (legwork.py), and its quotes are always real.
"""

import math
import re
import sqlite3
from collections import Counter
from collections.abc import Container, Mapping
from contextlib import closing
from dataclasses import dataclass

from .guard import MARK
from .library import terms
from .questions import asks_for_a_number
from .verify import LEFT_OUT_HERE

SHORTEST, LONGEST = 40, 500  # characters of a sentence that can stand as a quote
SAME = 0.8  # share of the shorter one's words that two sentences share if they say the same
TOGETHER = 250  # characters of a short sentence with the next one, which often says what follows
HINT, BORROWED = 0.3, 0.3  # what a search engine's own quote counts, next to the question's words
MOST_BORROWED = 12  # words that several results share
# What ends with a full stop without ending a sentence. "No." counts only in front of a number.
SHORT_FORM = re.compile(
    r"(?:^|[\s(])(?:(?:[A-Z]\.)*[A-Z]|e\.g|i\.e|etc|vs|approx|ca|cf|al|pp?|sec|vol|art|fig|dr|mrs?|ms|"
    r"prof|st|inc|ltd|co|corp|dept|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec|no)\.$",
    re.I,
)
END = re.compile(r"(?<=[.!?])[\"”’')\]]*\s+(?=[A-Z0-9\"“‘'(\[₹$€£])|(?<=[。！？])")
# A sentence that starts like this says little without the one before it.
LEANS = re.compile(
    r"[\"“(]?(?:it|its|this|that|these|those|they|their|he|she|his|her|such|both|however|but|also|"
    r"instead|therefore|thus|moreover|there|then|so|and|or|yet|still|meanwhile|similarly|"
    r"in (?:this|that|these|those|such|contrast|addition)|the (?:latter|former|same)|"
    r"for (?:example|instance))\b",
    re.I,
)
# And one that starts like this may take back what the one before it says.
TURNS = re.compile(
    r"(?:but|however|yet|in fact|in reality|unfortunately|"
    r"(?:that|this|it)(?:['’]s| is) (?:not|wrong))\b",
    re.I,
)
# What sites say about themselves, unless the question is about that
JUNK = re.compile(
    r"\b(?:cookies?|subscribe|newsletter|sign (?:up|in)|log in|all rights reserved|click here|"
    r"read more|accessed (?:on )?\d|privacy policy|terms of use|share this|affiliate|"
    r"advertisement|download full text|et seq)\b|©|\.{4}|https?://|^Published: \d",
    re.I,
)


@dataclass(frozen=True)
class Passage:
    source: str  # the key of the page it is from
    text: str
    place: int  # where it stands there, counted in sentences
    score: float


def paragraphs(text: str) -> list[str]:
    """The lines of a text. Those that only end because a line of a PDF was full are joined."""
    joined: list[str] = []
    for line in text.replace(LEFT_OUT_HERE, "\n\n").replace(MARK, "\n\n").splitlines():
        line, last = " ".join(line.split()), joined[-1] if joined else ""
        if line[:1].islower() and len(last) >= 30 and not re.search(r"[.!?:;]$", last):
            joined[-1] = f"{last} {line}"
        else:
            joined.append(line)
    return [cells(line) for line in joined if line]


def cells(line: str) -> str:
    """A row of a table as a list, because its bars say nothing."""
    if line.count("|") < 2:
        return line
    return ", ".join(filter(None, (cell.strip(" -:*") for cell in line.split("|"))))


def sentences(paragraph: str) -> list[str]:
    found, start = [], 0
    for end in END.finditer(paragraph):
        piece = paragraph[start : end.end()].strip()
        no_number = re.search(r"\bno\.$", piece, re.I) and not paragraph[end.end()].isdigit()
        if not piece or (SHORT_FORM.search(piece) and not no_number):
            continue
        found.append(piece)
        start = end.end()
    return [*found, *filter(None, [paragraph[start:].strip()])]


def matches(texts: list[str], question: str) -> dict[int, float]:
    """How well each text fits a question: its place in the list -> its score (BM25)."""
    wanted = " OR ".join(f'"{term}"' for term in dict.fromkeys(terms(question)))
    if not wanted:
        return {}
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("create virtual table t using fts5(text, tokenize='porter unicode61')")
        db.executemany("insert into t (rowid, text) values (?, ?)", enumerate(texts))
        return dict(db.execute("select rowid, -bm25(t) from t where t match ?", (wanted,)))


def point_out(
    score: dict[int, float],
    rows: list[tuple[str, int, str, str]],
    question: str,
    hints: Mapping[str, str],
) -> None:
    """Add what the search engine quoted from each page (`hints`). It has read them with a better
    model than ours, so the sentences around its quote count more, and so do words that several
    results share and the question lacks."""
    top, texts = max(score.values()), [sentence for _, _, sentence, _ in rows]
    asked, shared = set(terms(question)), Counter()
    for hint in hints.values():
        shared.update(set(terms(hint)) - asked)
    spread = Counter(word for text in texts for word in set(terms(text)))
    value = {
        word: many * math.log(1 + len(texts) / (1 + spread[word]))
        for word, many in shared.items()
        if many > 1 and not word.isdigit()
    }
    borrowed = " ".join(sorted(value, key=lambda word: -value[word])[:MOST_BORROWED])
    for n, fits in matches(texts, borrowed).items():
        score[n] = score.get(n, 0) + BORROWED * fits
    places: dict[str, list[int]] = {}
    for n, (page, *_) in enumerate(rows):
        places.setdefault(page, []).append(n)
    for page, hint in hints.items():
        where = places.get(page, [])
        found = matches([texts[n] for n in where], hint[:400])
        best = max(found.values(), default=0)
        for k, fits in found.items():
            if best:
                score[where[k]] = score.get(where[k], 0) + HINT * top * (fits / best) ** 2


def best_passages(
    pages: Mapping[str, str],
    question: str,
    overall: str = "",
    most: int = 24,
    each: int = 6,
    worth: Mapping[str, float] | None = None,
    hints: Mapping[str, str] | None = None,
    known: Container[str] = (),
) -> list[Passage]:
    """The sentences that say most about a question, the best one first, at most `each` of one page.

    `overall` is the question that this one is a part of. `worth` tells how much what a page says
    counts, if it is not 1, and `hints` what a search engine quoted from it. Sentences that are
    `known` already are left out."""
    rows: list[tuple[str, int, str, str]] = []  # page, place, sentence, with the one it leans on
    for page, text in pages.items():
        place = 0
        for paragraph in paragraphs(text):
            said = ["", *sentences(paragraph), ""]
            for before, sentence, after in zip(said, said[1:], said[2:], strict=False):
                whole = sentence
                if before and LEANS.match(sentence) and len(before) + len(whole) < LONGEST:
                    whole = f"{before} {whole}"
                room = LONGEST if TURNS.match(after) else TOGETHER
                if after and len(whole) + len(after) < room:
                    whole = f"{whole} {after}"
                rows.append((page, place, sentence, whole))
                place += 1
            place += 1  # the next paragraph is no neighbour
    texts = [sentence for _, _, sentence, _ in rows]
    score = matches(texts, question)
    if overall and overall != question:
        for n, value in matches(texts, overall).items():
            score[n] = score.get(n, 0) + value / 2
    if hints and score:
        point_out(score, rows, question, hints)
    wants_number = asks_for_a_number(question)
    for n in score:
        text, whole = rows[n][2:]
        if wants_number and re.search(r"\d", text):
            score[n] *= 1.3
        if not re.search(r"[.!?。！？…\"”’')]$", text):
            score[n] *= 0.4  # most likely a heading, or a row of a table
        if whole.startswith(text) and LEANS.match(text):
            score[n] *= 0.4  # what it leans on is not there
        if text.endswith("?") or re.search(r"\w- \w", text):
            score[n] *= 0.15
        if (junk := JUNK.search(text)) and junk[0].lower() not in question.lower():
            score[n] = 0
    # Next to a sentence that fits, there is often another one.
    at = {(page, place): n for n, (page, place, *_) in enumerate(rows)}
    near = {
        n: value
        + sum(score.get(at.get((rows[n][0], rows[n][1] + step), -1), 0) for step in (-1, 1)) / 4
        for n, value in score.items()
    }
    # And on a page with much on the subject, each of them is worth more.
    of_page: dict[str, list[float]] = {}
    for n, value in near.items():
        of_page.setdefault(rows[n][0], []).append(value)
    much = {page: sum(sorted(values)[-5:]) for page, values in of_page.items()}
    top = max(much.values(), default=1) or 1
    final = {
        n: value * (0.5 + 0.5 * much[rows[n][0]] / top) * (worth or {}).get(rows[n][0], 1)
        for n, value in near.items()
    }

    kept: list[Passage] = []
    taken: Counter[str] = Counter()
    seen: list[set[str]] = []
    for n in sorted(final, key=lambda n: -final[n]):
        page, place, sentence, whole = rows[n]
        said = set(terms(sentence))
        short = len(whole) < SHORTEST or len(said) < 4
        if not final[n] or taken[page] >= each or short or len(sentence) > LONGEST:
            continue
        if whole in known or any(len(said & o) > SAME * min(len(said), len(o)) for o in seen):
            continue
        kept.append(Passage(page, whole, place, final[n]))
        taken[page] += 1
        seen.append(set(terms(whole)))
        if len(kept) == most:
            break
    return kept
