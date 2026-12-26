"""A finished run as a file: Markdown for other programs, a web page that shows its quotes, and the
sources for a reference manager."""

import re
from collections.abc import Iterable
from datetime import datetime
from html import escape
from pathlib import Path
from string import Template

from markdown_it import MarkdownIt

from .choices import LEFT_OUT
from .disagreements import ruling
from .sources import host, independent, notes


def source_line(source: dict) -> str:
    link = "" if source["url"].startswith("doc:") else f" <{source['url']}>"
    about = notes(source)
    return f"{source['n']}. {source['title']}{link}" + (f" ({'; '.join(about)})" if about else "")


def rests_on(report: dict) -> list[str]:
    """What the page tells right below the short answer: how the sources are divided, if yes or no
    answers the question, and how many of them stand on their own."""
    sources, sides, told = report["sources"], report.get("balance"), []
    if sides:
        names = {"yes": "Yes", "no": "No", "open": "Leaves it open"}
        found = [
            f"{names[side]}: {', '.join(map(str, sides[side]))}" for side in names if sides[side]
        ]
        told.append(
            f"What the sources say, by their numbers, as the model sorted them. {'. '.join(found)}"
        )
    if (alone := independent(sources)) < len(sources):
        told.append(
            f"{len(sources)} sources count as {alone}, because some have the same text or publisher"
        )
    return told


def left_out(events: list[dict]) -> list[dict]:
    """The findings that the user chose to leave out. Whoever reads the file should know."""
    chosen = [e for e in events if e["type"] == "evidence_chosen"]
    reasons = chosen[-1]["rejected"] if chosen else {}
    found = {f["id"]: f for e in events if e["type"] == "findings" for f in e["findings"]}
    return [f for i, f in found.items() if reasons.get(i) == LEFT_OUT]


def report_markdown(question: str, events: list[dict]) -> str | None:
    """None if the run has no report yet."""
    reports = [e for e in events if e["type"] == "report"]
    if not reports:
        return None
    report = reports[-1]
    lines = [f"# {question}", "", report["report"], "", "## Sources"]
    lines += [source_line(s) for s in all_sources(report, events)]
    lines += [f"\n{line}." for line in rests_on(report)]
    if dropped := left_out(events):
        lines += ["", "## Evidence left out by hand"]
        # Several researchers may have found the same thing.
        lines += dict.fromkeys(f"- {f['claim']} ({f['title']})" for f in dropped)
    if report.get("disagreements"):
        lines += ["", "## Disagreements between sources"]
    for d in report.get("disagreements", []):
        lines.append(f"- **{d['about']}**: {ruling(d)}")
        lines += [f"  - Source {side['n']}: {side['claim']}" for side in d["sides"]]
    if report.get("doubts"):
        lines += ["", "## Statements to double-check"]
        lines += [f"- {d['statement']} ({d['reason']})" for d in report["doubts"]]
    if report.get("corrected"):
        lines += ["", "## Put right after the fact check"]
        lines += [f"- {c['after']} (before: {c['before']})" for c in report["corrected"]]
    if report.get("warnings"):
        lines += ["", "## Warnings", *(f"- {w}" for w in report["warnings"])]
    answers = [e for e in events if e["type"] == "answer"]
    if answers:
        lines += ["", "## Follow-up questions"]
        for a in answers:
            passage = [f"> {a['about']}", ""] if a.get("about") else []
            lines += ["", f"### {a['question']}", "", *passage, a["text"]]
            lines += [f"\nDouble-check: {d['reason']}" for d in a["doubts"]]
    return "\n".join(lines) + "\n"


def all_sources(report: dict, events: list[dict]) -> list[dict]:
    """The sources of a report, with the pages and the quotes that answers about it have added."""
    sources = {s["n"]: s | {"evidence": [*s["evidence"]]} for s in report["sources"]}
    for event in events:
        for source in event.get("sources", []) if event["type"] == "answer" else []:
            mine = sources.setdefault(source["n"], source | {"evidence": []})
            known = {e["quote"] for e in mine["evidence"]}
            mine["evidence"] += [e for e in source["evidence"] if e["quote"] not in known]
    return list(sources.values())


def last(events: list[dict], kind: str) -> dict | None:
    return next((e for e in reversed(events) if e["type"] == kind), None)


# ---------- One web page that shows its quotes, without the app ----------

# Models and web pages wrote these texts. HTML in them stays text, and nothing is loaded.
MARKDOWN = MarkdownIt("commonmark", {"html": False}).enable("table").disable("image")
CITED = re.compile(r"\s?\[(\d+(?:\s*,\s*\d+)*)\]")
PAGE = Template((Path(__file__).parent / "report.html").read_text())


def report_page(question: str, events: list[dict]) -> str | None:
    """The report as one HTML file. Each citation opens the quotes behind it."""
    report = last(events, "report")
    if not report:
        return None
    sources = all_sources(report, events)
    known = {s["n"] for s in sources}

    def cite(n: int) -> str:
        return f'<button type="button" class="cite" popovertarget="quotes-{n}">{n}</button>'

    def prose(text: str) -> str:
        def link(match: re.Match) -> str:
            return "".join(cite(n) for n in map(int, match[1].split(",")) if n in known)

        return CITED.sub(link, MARKDOWN.render(text))

    def listed(title: str, items: Iterable[str]) -> str:
        entries = "".join(f"<li>{item}</li>" for item in items)
        return entries and f"<h2>{title}</h2><ul>{entries}</ul>"

    def dispute(item: dict) -> str:
        sides = "".join(f"<li>{cite(s['n'])} {escape(s['claim'])}</li>" for s in item["sides"])
        return f"<b>{escape(item['about'])}</b>: {escape(ruling(item))}<ul>{sides}</ul>"

    def doubt(item: dict) -> str:
        reason = f"<span class=warning>{escape(item['reason'])}</span>"
        return f"{escape(item['statement'])} {reason}"

    def correction(item: dict) -> str:
        return f"<s>{escape(item['before'])}</s> {escape(item['after'])}"

    def answer(event: dict) -> str:
        about = f"<p class=about>{escape(event['about'])}</p>" if event.get("about") else ""
        return (
            f"<section><h3>{escape(event['question'])}</h3>{about}{prose(event['text'])}</section>"
        )

    answers = [answer(e) for e in events if e["type"] == "answer"]
    dropped = dict.fromkeys(escape(f"{f['claim']} ({f['title']})") for f in left_out(events))
    parts = {
        "title": escape(question),
        "warnings": "".join(
            f"<p class=warning>{escape(w)}.</p>" for w in report.get("warnings", [])
        ),
        "report": prose(report["report"])
        + "".join(f"<p class=about>{escape(line)}.</p>" for line in rests_on(report)),
        "disagreements": listed(
            "Disagreements between sources", map(dispute, report.get("disagreements", []))
        ),
        "doubts": listed("Statements to double-check", map(doubt, report.get("doubts", [])))
        + listed("Put right after the fact check", map(correction, report.get("corrected", []))),
        "answers": f"<h2>Follow-up questions</h2>{''.join(answers)}" if answers else "",
        "sources": "".join(f"<li id=source-{s['n']}>{source_block(s)}</li>" for s in sources),
        "left_out": listed("Evidence left out by hand", dropped),
        "popovers": "".join(
            f'<div popover id="quotes-{s["n"]}">{source_block(s)}</div>' for s in sources
        ),
    }
    return PAGE.substitute(parts)


def source_block(source: dict) -> str:
    """A source with its quotes, each in its place."""

    def link(address: str, text: str) -> str:
        if not address.startswith(("http://", "https://")):
            return text
        return f'<a href="{escape(address)}" rel="noopener noreferrer">{text}</a>'

    address, copy = source.get("link") or source["url"], source.get("copy") or ""
    title = link(address, escape(source["title"]))
    site = "" if address.startswith("doc:") else host(address)
    about = ", ".join(
        [
            *(escape(note) for note in [site, *notes(source)] if note),
            *([link(copy, "read in a copy")] if copy else []),
        ]
    )
    quotes = "".join(
        f"<blockquote>{escape(e.get('before', ''))} <mark>{escape(e['quote'])}</mark> "
        f"{escape(e.get('after', ''))}</blockquote>"
        for e in source["evidence"]
    )
    return f"<p><b>{source['n']}</b> {title}</p><p class=about>{about}</p>{quotes}"


# ---------- The sources for a reference manager ----------


def report_sources(question: str, events: list[dict]) -> str | None:
    """The sources in BibTeX, which Zotero, Mendeley, LaTeX and others read."""
    report = last(events, "report")
    if not report:
        return None
    seen = datetime.fromtimestamp(report["at"]).date().isoformat() if "at" in report else ""
    return "\n".join(bibtex(source, seen) for source in all_sources(report, events))


def bibtex(source: dict, seen: str) -> str:
    link, title = source.get("link") or source["url"], source["title"]
    date, site = source.get("date", ""), host(link) if link.startswith("http") else ""
    fields = {"author": source.get("authors", ""), "title": title, "year": date[:4]}
    if doi := re.match(r"https?://(?:dx\.)?doi\.org/(.+)", link):
        kind = "article"
        # web.paper puts the journal and the year behind the title.
        if known := re.fullmatch(r"(.+) \(([^()]+), (\d{4})\)", title):
            fields |= {"title": known[1], "journal": known[2], "year": known[3]}
        fields |= {"doi": doi[1], "url": link}
    elif site:
        kind = "online"
        fields |= {"date": date, "organization": site, "url": link, "urldate": seen}
    else:
        kind = "misc"
        fields |= {"note": "Own document"}
    first = re.split(r"[ ,]", fields["author"])[0] or site.split(".")[0] or "document"
    key = re.sub(r"\W", "", first.lower()) + fields["year"] + f"-{source['n']}"
    lines = [f"  {name} = {{{plain(value)}}}," for name, value in fields.items() if value]
    return "\n".join([f"@{kind}{{{key},", *lines, "}", ""])


def plain(value: str) -> str:
    """Text that can't end a field early. In an address, the other signs stay as they are."""
    value = " ".join(value.replace("{", "(").replace("}", ")").split())
    return value if value.startswith("http") else re.sub(r"([&%$#_])", r"\\\1", value)
