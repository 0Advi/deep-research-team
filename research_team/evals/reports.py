"""Scores whole reports, so you can compare models, prompts and settings.

It does real research on the questions in reports.json, so with a paid provider it costs money. The
same model checks its own statements, so read some of the reports too.
"""

import json
import time
from datetime import datetime
from pathlib import Path

from langchain_core.callbacks import UsageMetadataCallbackHandler
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore

from ..errors import explain
from ..graph import build_graph
from ..researcher import Deps
from ..runs import RESEARCHERS
from ..sources import independent
from ..verify import cited_statements

QUESTIONS = Path(__file__).parent / "reports.json"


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
                "max_concurrency": RESEARCHERS,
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


async def measure(deps: Deps, label: str, limit: int | None) -> None:
    rows = []
    for number, case in enumerate(json.loads(QUESTIONS.read_text())[:limit]):
        # One at a time, so that the times can be compared
        graph = build_graph(InMemorySaver(), InMemoryStore())
        row = await run_one(graph, deps, case, number)
        rows.append(row)
        print(f"\n{row['question']}")
        hidden = ("question", "report")
        print("  " + ", ".join(f"{k} {v}" for k, v in row.items() if k not in hidden))
    out = deps.settings.data_dir / "evals" / f"{datetime.now():%Y-%m-%d-%H%M%S}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"model": label, "results": rows}, indent=2))
    print(f"\nSaved with the reports to {out}")
