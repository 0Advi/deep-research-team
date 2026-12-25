"""A finished run as one Markdown file, for downloads and for other programs."""

from .choices import LEFT_OUT
from .disagreements import ruling
from .sources import notes


def source_line(source: dict) -> str:
    link = "" if source["url"].startswith("doc:") else f" <{source['url']}>"
    about = notes(source)
    return f"{source['n']}. {source['title']}{link}" + (f" ({'; '.join(about)})" if about else "")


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
    lines += [source_line(s) for s in report["sources"]]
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
    if report.get("warnings"):
        lines += ["", "## Warnings", *(f"- {w}" for w in report["warnings"])]
    answers = [e for e in events if e["type"] == "answer"]
    if answers:
        lines += ["", "## Follow-up questions"]
        for a in answers:
            lines += ["", f"### {a['question']}", "", a["text"]]
            lines += [f"\nDouble-check: {d['reason']}" for d in a["doubts"]]
    return "\n".join(lines) + "\n"
