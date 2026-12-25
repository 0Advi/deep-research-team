"""A finished run as one Markdown file, for downloads and for other programs."""

from .sources import notes


def source_line(source: dict) -> str:
    link = "" if source["url"].startswith("doc:") else f" <{source['url']}>"
    about = notes(source)
    return f"{source['n']}. {source['title']}{link}" + (f" ({'; '.join(about)})" if about else "")


def report_markdown(question: str, events: list[dict]) -> str | None:
    """None if the run has no report yet."""
    reports = [e for e in events if e["type"] == "report"]
    if not reports:
        return None
    report = reports[-1]
    lines = [f"# {question}", "", report["report"], "", "## Sources"]
    lines += [source_line(s) for s in report["sources"]]
    if report.get("doubts"):
        lines += ["", "## Statements to double-check"]
        lines += [f"- {d['statement']} ({d['reason']})" for d in report["doubts"]]
    if report.get("warnings"):
        lines += ["", "## Warnings", *(f"- {w}" for w in report["warnings"])]
    answers = [e for e in events if e["type"] == "answer"]
    if answers:
        lines += ["", "## Follow-up questions"]
        for a in answers:
            lines += ["", f"### {a['question']}", "", a["text"]]
            lines += [f"\nDouble-check: {d['reason']}" for d in a["doubts"]]
    return "\n".join(lines) + "\n"
