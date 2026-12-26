"""Real research, written down with everything that the page hears of it."""

import json
import re
import tempfile
import time
from pathlib import Path

from ..config import Settings
from ..models import Models
from ..report import report_markdown, report_page, report_sources
from ..researcher import Deps
from ..server import create_app

FOLDER = Path(__file__).parent.parent.parent / "showcase" / "recordings"
LONGEST = 2_500  # characters of one message to a model. More would be somebody's page
FILES = {"md": report_markdown, "html": report_page, "bib": report_sources}


def slug(question: str) -> str:
    return "-".join(re.findall(r"[a-z0-9]+", question.lower()))[:60].strip("-")


def cut(text: str) -> str:
    return (
        text if len(text) <= LONGEST else f"{text[:LONGEST]}\n… (the rest is not in this recording)"
    )


def shortened(words: dict) -> dict:
    """What a model got and gave, without long texts of others."""
    asked = [message | {"text": cut(message["text"])} for message in words.get("asked", [])]
    return words | {"asked": asked} | {k: cut(words[k]) for k in ("said", "thought") if k in words}


async def record(
    settings: Settings,
    question: str,
    model: str = "",
    asks: tuple[str, ...] = (),
    into: Path = FOLDER,
    deps: Deps | None = None,
    **chosen,
) -> Path:
    """Research a question with an empty memory, ask the report something, and keep all of it."""
    with tempfile.TemporaryDirectory() as folder:
        own = settings.model_copy(update={"data_dir": Path(folder)})
        app = create_app(own, deps)
        async with app.router.lifespan_context(app):
            manager = app.state.manager
            model = model or Models(settings).team
            run = await manager.create(question, auto_approve=True, model=model, **chosen)
            events: list[dict] = []

            def keep(event: dict) -> None:
                at = event.get("at") or round(time.time(), 2)  # the log has times of its own
                events.append(event | {"at": max(at, events[-1]["at"] if events else 0)})

            async for _, event in manager.follow(run["id"]):
                keep(event)
            if run["status"] != "done":
                raise RuntimeError(events[-1].get("error") or "The research did not finish.")
            for ask in asks:
                await manager.ask(run["id"], ask)
                for event in manager.events[run["id"]][-2:]:  # the answer, and what it took
                    keep(event)
            spans = await manager.trace(run["id"])
            words = {s["id"]: await manager.trace_words(run["id"], s["id"]) for s in spans}
            [entry] = manager.overview()
            stored = manager.events[run["id"]]
            files = {f"report.{ending}": make(question, stored) for ending, make in FILES.items()}
            overview = await manager.models.overview()
    name = slug(question)
    kept = {
        "run": entry | {"id": name, "place": None, "again": None},
        "events": events,
        "trace": spans,
        "words": {id_: shortened(w) for id_, w in words.items() if w and w.get("asked")},
        "files": files,
        "models": plain(overview),
    }
    path = into / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(kept, ensure_ascii=False, separators=(",", ":")) + "\n")
    return path


def plain(overview: dict) -> dict:
    """What the page needs to know about models, without anything about whose computer it was."""
    return overview | {
        "downloads": [],
        "trials": {},
        "providers": [p | {"address": "", "ready": False} for p in overview["providers"]],
    }
