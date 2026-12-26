"""Following a question: what changed between two reports on it, and keeping a Mac awake for that.

A model words every report differently, so two texts can't be compared. Their sources can, and so
can what a page says now with what was quoted from it before.
"""

import os
import re
import shutil
import subprocess
import sys

from .passages import paragraphs, sentences
from .verify import content, numbers, quote_in_text, quoted_sentences, without_citations, words

ALIKE = 0.6  # share of the words that two sentences have, if one of them is the other one renewed
SHORTEST, MOST_REWORDED = 5, 6  # words of a sentence that is looked for, and sentences to tell of


def address(source: dict) -> str:
    link = (source.get("link") or source["url"]).lower()
    return re.sub(r"^https?://(www\.)?", "", link).rstrip("/")


def short_answer(report: str) -> str:
    """The first paragraph, without its citations. A small model puts no empty line between the
    heading and the text."""
    text = re.sub(r"(?m)^#+\s.*$", "\n", report)
    first = next((p for p in re.split(r"\n\s*\n", text) if p.strip()), "")
    return " ".join(without_citations(first).split())


def says_now(sentence: str, text: str) -> str | None:
    """What a page says today in place of a sentence that was quoted from it: one with other
    figures, or nothing at all. None if it still says so. Other words alone are no news."""
    if quote_in_text(sentence, text):
        return None
    wanted, best, closest = content(sentence), "", 0.0
    for other in (s for paragraph in paragraphs(text) for s in sentences(paragraph)):
        theirs = content(other)
        share = len(wanted & theirs) / max(1, len(wanted), len(theirs))
        if share > closest:
            best, closest = other, share
    if closest < ALIKE:
        return ""
    return None if numbers(best) == numbers(sentence) else best


def reworded(old: dict, pages: dict[str, dict]) -> list[dict]:
    """The quotes of a report that their pages say differently by now, or not any more. `pages` are
    those that were read again since, by their addresses."""
    found = []
    for source in old["sources"]:
        if not (page := pages.get(source["url"])):
            continue
        about = {key: source.get(key, "") for key in ("url", "link", "title")}
        quotes = [e["quote"] for e in source["evidence"] if not e.get("preview")]
        said = dict.fromkeys(s for quote in quotes for s in quoted_sentences(quote))
        for sentence in said:
            if len(words(sentence)) < SHORTEST:
                continue
            if (now := says_now(sentence, page["text"])) is not None:
                found.append(about | {"before": sentence, "after": now})
    # Other figures say more than a sentence that is gone.
    return sorted(found, key=lambda item: not item["after"])[:MOST_REWORDED]


def changes(old: dict, new: dict, pages: dict[str, dict] | None = None) -> dict:
    """What is different in the second of two reports on the same question."""
    then, now = ({address(s): s for s in report["sources"]} for report in (old, new))
    brief = lambda s: {key: s.get(key, "") for key in ("url", "link", "title", "date")}  # noqa: E731
    return {
        "new": [brief(s) | {"n": s["n"]} for a, s in now.items() if a not in then],
        "gone": [brief(s) for a, s in then.items() if a not in now],
        "same": len(then.keys() & now.keys()),
        "answer": short_answer(old["report"]),
        "reworded": reworded(old, pages or {}),
    }


class Awake:
    """Keeps a Mac from falling asleep on its own while the team works. The screen may still go
    dark, and closing the lid still puts it to sleep."""

    possible = sys.platform == "darwin" and shutil.which("caffeinate") is not None

    def __init__(self, wanted: bool = True):
        self.wanted, self.busy = wanted, False
        self.process: subprocess.Popen | None = None

    def update(self, busy: bool | None = None, wanted: bool | None = None) -> None:
        self.busy = self.busy if busy is None else busy
        self.wanted = self.wanted if wanted is None else wanted
        needed = self.possible and self.wanted and self.busy
        if needed and not self.process:
            # It ends together with this program, however that ends.
            command = ["caffeinate", "-i", "-w", str(os.getpid())]
            self.process = subprocess.Popen(command, stdout=subprocess.DEVNULL)
        if not needed and self.process:
            self.process.terminate()
            self.process.wait()
            self.process = None
