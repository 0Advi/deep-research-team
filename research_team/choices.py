"""What the user decides: where the team may look, and which evidence the report may use.

A quote has to be real. Then the reviewer gives an opinion, and the user has the last word: leave it
out, allow it, or insist on it.
"""

import re
from typing import Literal

from pydantic import BaseModel, Field

from .sources import host

Choice = Literal["use", "drop", "pin"]
LEFT_OUT = "You left this out"


def site(text: str) -> str:
    """The name of a web site, from what somebody typed or pasted. Raises ValueError."""
    text = text.strip().lower()
    name = host(text if "://" in text else f"https://{text}")
    if not re.fullmatch(r"([\w-]+\.)+[\w-]{2,}", name):
        raise ValueError(f"\u201c{text[:60]}\u201d is not the name of a web site, such as who.int.")
    return name


class Look(BaseModel):
    """Where the researchers may look."""

    web: bool = True
    papers: bool = True
    documents: bool = True
    only: list[str] = Field(default=[], max_length=5)  # the only web sites that count
    never: list[str] = Field(default=[], max_length=50)

    def chosen(self) -> dict:
        """What is different from looking everywhere. Raises ValueError if nothing is left."""
        if not (self.web or self.papers or self.documents):
            raise ValueError("Choose at least one place where the team may look.")
        sites = {
            field: list(dict.fromkeys(map(site, getattr(self, field))))
            for field in ("only", "never")
        }
        return self.model_copy(update=sites).model_dump(exclude_defaults=True)


def usable(findings: list[dict], rejected: dict[str, str | None]) -> list[dict]:
    """The findings that the report may use.

    If the reviewer set aside every one of them, they all count again, except what the user left
    out: a report that says how weak its evidence is helps more than none.
    """
    real = [f for f in findings if f["verified"]]
    kept = [f for f in real if rejected.get(f["id"]) is None]
    return kept or [f for f in real if rejected[f["id"]] != LEFT_OUT]


def sources_to_avoid(findings: list[dict], rejected: dict, before: list[str]) -> list[str]:
    """Addresses of sources that the user left out completely. No researcher may bring them back.

    `before` is the last result: it may name sources whose findings are no longer in the list.
    """
    kept = {f["url"] for f in findings if f["verified"] and not rejected.get(f["id"])}
    left_out = {f["url"] for f in findings if rejected.get(f["id"]) == LEFT_OUT}
    return sorted(left_out - kept | set(before) - {f["url"] for f in findings})


def leaves_out(findings: list[dict], before: dict, after: dict) -> bool:
    """True if the user left out evidence that could be used `before`."""
    return any(after.get(f["id"]) == LEFT_OUT for f in usable(findings, before))


def apply_choices(
    findings: list[dict], rejected: dict, pinned: list[str], choices: dict[str, Choice]
) -> dict:
    """Return the new `rejected` and `pinned` for these findings.

    `choices` names findings by id, or all findings of a source by its URL. Raises ValueError, with
    a message for the user, if it names something that the report can't use.
    """
    real = [f for f in findings if f["verified"]]
    unknown = choices.keys() - {f["id"] for f in real} - {f["url"] for f in real}
    if unknown:
        raise ValueError(f"This run has no such evidence: {', '.join(sorted(unknown))}")
    pins, reasons = [], {}
    for f in real:
        why, pin = rejected.get(f["id"]), f["id"] in pinned
        match choices.get(f["id"]) or choices.get(f["url"]):
            case "drop":
                why, pin = LEFT_OUT, False  # even if the reviewer had set it aside before
            case "use":
                why, pin = None, False
            case "pin":
                why, pin = None, True
        if pin:
            pins.append(f["id"])
        if why or f["id"] in rejected:
            reasons[f["id"]] = why
    return {"rejected": reasons, "pinned": pins}
