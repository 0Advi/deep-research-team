"""Following a question: what changed between two reports on it, and keeping a Mac awake for that.

A model words every report differently, so two texts can't be compared. Their sources can.
"""

import os
import re
import shutil
import subprocess
import sys

from .verify import without_citations


def address(source: dict) -> str:
    link = (source.get("link") or source["url"]).lower()
    return re.sub(r"^https?://(www\.)?", "", link).rstrip("/")


def short_answer(report: str) -> str:
    """The first paragraph, without its citations."""
    paragraphs = [p.strip() for p in report.split("\n\n")]
    first = next((p for p in paragraphs if p and not p.startswith("#")), "")
    return " ".join(without_citations(first).split())


def changes(old: dict, new: dict) -> dict:
    """What is different in the second of two reports on the same question."""
    then, now = ({address(s): s for s in report["sources"]} for report in (old, new))
    brief = lambda s: {key: s.get(key, "") for key in ("url", "link", "title", "date")}  # noqa: E731
    return {
        "new": [brief(s) | {"n": s["n"]} for a, s in now.items() if a not in then],
        "gone": [brief(s) for a, s in then.items() if a not in now],
        "same": len(then.keys() & now.keys()),
        "answer": short_answer(old["report"]),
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
