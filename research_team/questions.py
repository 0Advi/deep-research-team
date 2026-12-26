"""What kind of question it is, by its words."""

import re
from datetime import UTC, datetime, timedelta

# One that sources can answer with yes or no. With "or" in it, it asks which of two.
YES_OR_NO = re.compile(
    r"(?!.*\bor\b)(?:do|does|did|is|are|was|were|can|could|should|will|would|has|have|had|may|"
    r"might)\b",
    re.I | re.S,
)
ABOUT_NOW = re.compile(
    r"\b(?:now|nowadays|today|current(?:ly)?|latest|newest|recent(?:ly)?|so far|still|"
    r"(?:this|last) (?:year|month|week))\b",
    re.I,
)
ASKS_FOR_A_NUMBER = re.compile(
    r"\bhow (?:much|many|long|often|fast|big|large|high|old|far)\b|"
    r"\b(?:percent|percentage|share|costs?|prices?|rates?|cheaper|average|number of)\b",
    re.I,
)
OLD = 400  # days
YEAR = re.compile(r"\b(?:19|20)\d\d(?:\s*[-–]\s*(?:19|20)?\d\d)?\b")


def yes_or_no(question: str) -> bool:
    return bool(YES_OR_NO.match(question.strip()))


def about_now(question: str) -> bool:
    """Whether an answer from last year may be wrong today."""
    return bool(ABOUT_NOW.search(question)) or str(datetime.now(UTC).year) in question


def out_of_date(dates: list[str]) -> str:
    """The year of the newest source, if that is too long ago for a question about now. A date is a
    day, a year or nothing."""
    now, newest = datetime.now(UTC), max(filter(None, dates), default="")
    if len(newest) == 4:
        old = int(newest) < now.year - 1
    else:
        old = newest and newest < (now - timedelta(days=OLD)).date().isoformat()
    return newest[:4] if old else ""


def asks_for_a_number(question: str) -> bool:
    return bool(ASKS_FOR_A_NUMBER.search(question))


def without_years(words: str, question: str) -> str:
    """Words to search with, without a year that nobody asked for. A model likes to add this one,
    and then it finds the pages that put a new year into an old title."""
    if YEAR.search(question) or about_now(question):
        return words
    return " ".join(YEAR.sub(" ", words).split())
