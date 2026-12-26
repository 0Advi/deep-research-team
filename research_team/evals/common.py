"""What the measurements share: a file that grows, a sample of a public test set, and honest limits
for a share of a small number."""

import asyncio
import json
import math
import re
from datetime import UTC, datetime
from pathlib import Path

import httpx
from langgraph.graph import END, START, StateGraph

from ..config import Settings
from ..graph import PASSES, fact_check
from ..library import Library
from ..models import Models
from ..researcher import Deps
from ..schemas import ResearchState

ROWS = "https://datasets-server.huggingface.co/rows"
PAGE, WAITS = 100, (0, 5, 15, 30, 60, 120)  # rows at a time, and seconds between two tries


class Results:
    """Rows of results in a file. It is written after every row, so nothing is lost by a stop."""

    def __init__(self, path: Path, about: dict):
        self.path = path
        kept = json.loads(path.read_text()) if path.exists() else {}
        self.about = kept.get("about", {}) | about
        self.rows: list[dict] = kept.get("rows", [])

    @property
    def public(self) -> Path:
        """Where rows of public datasets are kept."""
        return self.path.parent / "public"

    def has(self, **key) -> bool:
        return any(key.items() <= row.items() for row in self.rows)

    def add(self, row: dict) -> None:
        self.rows.append(row)
        self.save()

    def save(self) -> None:
        self.about["at"] = datetime.now(UTC).isoformat(timespec="seconds")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps({"about": self.about, "rows": self.rows}, indent=1, ensure_ascii=False)
        self.path.write_text(text + "\n")


def results(settings: Settings, name: str, models: Models, seed: int, anew: bool) -> Results:
    """The file for one measurement with one model, emptied if it is to start `anew`."""
    model = re.sub(r"\W+", "-", models.team)
    path = settings.data_dir / "evals" / f"{name}-{model}{f'-{seed}' if seed != 1 else ''}.json"
    if anew:
        path.unlink(missing_ok=True)
    return Results(path, {"model": models.team})


async def team(settings: Settings, models: Models, folder: Path) -> Deps:
    """The models with what they work with, but without your documents and earlier research."""
    return await models.equip(Deps(settings, None, Library(folder / "library.db")))


async def public_rows(kept: Path, dataset: str, split: str, page: int) -> list[dict]:
    """A hundred rows of a public dataset, as its page on Hugging Face shows them. They are kept in
    the folder `kept`, because that server doesn't like to be asked again and again."""
    file = kept / f"{dataset.replace('/', '-')}-{split}-{page}.json"
    if file.exists():
        return json.loads(file.read_text())
    name = dataset.partition("/")[2].replace("-", "_") if "simpleqa" in dataset else "default"
    where = {"dataset": dataset, "config": name, "split": split}
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        for wait in WAITS:
            await asyncio.sleep(wait)
            reply = await client.get(ROWS, params=where | {"offset": page * PAGE, "length": PAGE})
            if reply.status_code not in (429, 500, 502, 503):
                break
    reply.raise_for_status()
    rows = [{"row": r["row_idx"]} | r["row"] for r in reply.json()["rows"]]
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(rows))
    return rows


def interval(hits: int, of: int, z: float = 1.96) -> tuple[float, float]:
    """The range in which the true share lies with 95 percent certainty (Wilson). For a small number
    of tries it is wide, and whoever reads the share should know that."""
    if not of:
        return 0.0, 1.0
    share, square = hits / of, z * z
    middle = (share + square / (2 * of)) / (1 + square / of)
    spread = z * math.sqrt(share * (1 - share) / of + square / (4 * of * of)) / (1 + square / of)
    return max(0.0, middle - spread), min(1.0, middle + spread)


def told(hits: int, of: int) -> str:
    low, high = interval(hits, of)
    share = hits / of if of else 0
    return f"{hits} of {of} ({share:.0%}, most likely between {low:.0%} and {high:.0%})"


# ---------- The fact checker on its own ----------


def _checker():
    graph = StateGraph(ResearchState, context_schema=Deps)
    graph.add_node("fact_check", fact_check)
    graph.add_edge(START, "fact_check")
    graph.add_edge("fact_check", END)
    return graph.compile()


async def verdicts(deps: Deps, pairs: list[tuple[str, str]]) -> list[dict]:
    """What the team's fact checker makes of statements that each rest on one quote: whether they
    pass, what speaks against them, and how sure a small model was. It is the very step that every
    report goes through."""
    sources = [
        {"n": n, "url": f"https://source-{n}.example", "title": f"Source {n}", "evidence": [quote]}
        for n, (_, quote) in enumerate(pairs, 1)
    ]
    for source in sources:
        source["evidence"] = [{"id": f"1-{source['n']}", "quote": source["evidence"][0]}]
    draft = "\n".join(f"- {statement} [{n}]" for n, (statement, _) in enumerate(pairs, 1))
    sure: dict[int, float] = {}
    last: dict = {}
    state = {"question": "", "draft": draft, "sources": sources, "findings": []}
    async for mode, data in _checker().astream(
        state, context=deps, stream_mode=["custom", "updates"]
    ):
        if mode == "updates":
            last = data["fact_check"]
        elif data["type"] == "checked":
            sure[data["n"]] = data["sure"]
    if not last["fact_checked"]:
        raise RuntimeError("The model gave no usable reply for some statements.")
    doubts = {d["statement"]: d["reason"] for d in last["doubts"]}
    return [
        {"passed": sure[n] >= PASSES, "sure": sure[n]}
        | {"doubt": "" if sure[n] >= PASSES else doubts[statement]}
        for n, (statement, _) in enumerate(pairs)
    ]
