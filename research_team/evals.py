"""Scores whole runs, so you can compare models, prompts and settings.

    uv run python -m research_team.evals            # every question in evals.json
    uv run python -m research_team.evals --limit 1  # only the first

It uses the provider in .env and does real searches, so with a paid provider it costs money.
"""

import argparse
import asyncio
import json
import tempfile
import time
from datetime import datetime
from pathlib import Path

from langchain_core.callbacks import UsageMetadataCallbackHandler
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore

from .config import load_settings
from .errors import explain
from .graph import build_graph
from .library import Library
from .llm import build_llm, build_research_llm
from .researcher import Deps
from .sources import independent
from .verify import cited_statements

QUESTIONS = Path(__file__).parent.parent / "evals.json"


def score(state: dict, expected: list[list[str]]) -> dict:
    """Measures that need no second model. `expected` lists topics, each with accepted words."""
    findings, report = state["findings"], state["report"].lower()
    statements, doubts = cited_statements(state["report"]), state.get("doubts", [])
    hits = sum(any(word.lower() in report for word in topic) for topic in expected)
    share = lambda part, whole: round(part / whole, 2) if whole else 0.0  # noqa: E731
    return {
        "topics": share(hits, len(expected)),
        "quotes_real": share(sum(f["verified"] for f in findings), len(findings)),
        "read_in_full": share(sum(not f["preview"] for f in findings), len(findings)),
        "statements_ok": share(max(0, len(statements) - len(doubts)), len(statements)),
        "statements": len(statements),
        "sources": len(state["sources"]),
        "independent": independent(state["sources"]),
        "rewrites": state["revisions"],
        "warnings": len(state["warnings"]),
    }


async def run_one(graph, deps: Deps, case: dict, number: int) -> dict:
    usage, started = UsageMetadataCallbackHandler(), time.monotonic()
    row = {"question": case["question"]}
    try:
        state = await graph.ainvoke(
            {"run_id": str(number), "question": case["question"], "auto_approve": True},
            {
                "configurable": {"thread_id": str(number)},
                "callbacks": [usage],
                "max_concurrency": deps.settings.concurrency,
                "recursion_limit": 60,
            },
            context=deps,
        )
        if "report" not in state:  # paused because a researcher failed
            raise RuntimeError(next(e for e in state["failures"].values() if e))
        row |= score(state, case["expect"]) | {"report": state["report"]}
    except Exception as error:
        row["error"] = explain(error)
    row["seconds"] = round(time.monotonic() - started)
    row["tokens"] = sum(u["total_tokens"] for u in usage.usage_metadata.values())
    return row


async def main() -> None:
    parser = argparse.ArgumentParser(description="Score the research team on a set of questions.")
    parser.add_argument("--limit", type=int, help="only run this many questions")
    cases = json.loads(QUESTIONS.read_text())[: parser.parse_args().limit]
    settings, rows = load_settings(), []
    label = f"{settings.llm_provider}: {settings.model}"
    print(f"{label}, {len(cases)} questions")
    with tempfile.TemporaryDirectory() as folder:  # your documents and memory stay out of it
        library = Library(Path(folder) / "library.db")
        deps = Deps(settings, build_llm(settings), library, build_research_llm(settings))
        for number, case in enumerate(cases):  # one at a time, so timings are comparable
            graph = build_graph(InMemorySaver(), InMemoryStore())
            row = await run_one(graph, deps, case, number)
            rows.append(row)
            print(f"\n{row['question']}")
            hidden = ("question", "report")
            print("  " + ", ".join(f"{k} {v}" for k, v in row.items() if k not in hidden))
    out = settings.data_dir / "evals" / f"{datetime.now():%Y-%m-%d-%H%M%S}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"model": label, "results": rows}, indent=2))
    print(f"\nSaved with the reports to {out}")


if __name__ == "__main__":
    asyncio.run(main())
