"""A finished run as one Markdown file, for downloads and for other programs."""


def report_markdown(question: str, events: list[dict]) -> str | None:
    """None if the run has no report yet."""
    reports = [e for e in events if e["type"] == "report"]
    if not reports:
        return None
    report = reports[-1]
    lines = [f"# {question}", "", report["report"], "", "## Sources"]
    lines += [
        f"{s['n']}. {s['title']}" + ("" if s["url"].startswith("doc:") else f" <{s['url']}>")
        for s in report["sources"]
    ]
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
