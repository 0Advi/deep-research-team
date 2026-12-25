"""Makes the files an older version of the app leaves behind, for test_saved_runs.py.

Run it with that version's code, so that the files hold what it really wrote:

    git archive 231d44f research_team | tar -x -C /tmp/old
    PYTHONPATH=/tmp/old uv run python tests/make_saved_runs.py tests/saved_runs.zip

Each question ends with the point its run got to. The last run is cut off by a crash.
"""

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

PAGE = (
    "Heat pumps cut heating bills in most cold climates when they replace electric heating. "
    "A field study of 77 homes measured savings of 24 percent over one winter season."
)
FILES = ("runs.db", "checkpoints.db", "memory.db", "library.db")


def use_the_app(folder: Path) -> None:
    from fastapi.testclient import TestClient

    from research_team.auth import COOKIE, Auth
    from research_team.config import Settings
    from research_team.errors import ModelRefusedError
    from research_team.library import Library
    from research_team.llm import DemoLLM
    from research_team.researcher import Deps
    from research_team.server import create_app

    settings = Settings(_env_file=None, llm_provider="demo", data_dir=folder)
    deps = Deps(settings, DemoLLM(), Library(folder / "library.db"))
    act, write = deps.llm.act, deps.llm.write

    async def search(query, _key):
        if "limitations" in query and ("stopped" in query or "crashed" in query):
            await asyncio.sleep(3600)
        slug = "-".join(query.lower().split())[:60]
        return [{"url": f"https://example.com/{slug}", "title": query, "text": "A snippet."}]

    async def fetch(url):
        return f"{PAGE} This page is about heat pumps and was found at the address {url} today."

    async def failing_act(messages, tools, data):
        if "limitations" in data["question"] and "failed" in data["question"]:
            raise RuntimeError("out of credit")
        return await act(messages, tools, data)

    async def failing_write(system, user, data):
        if "unwritten" in user:
            raise ModelRefusedError("The model declined this request.")
        async for text in write(system, user, data):
            yield text

    deps.search, deps.fetch = search, fetch
    deps.llm.act, deps.llm.write = failing_act, failing_write
    deps.library.add("lease.txt", b"The office lease ends in March and costs 4000 euros a month.")
    cookies = {COOKIE: Auth(folder).open_session()}
    with TestClient(
        create_app(settings, deps), base_url="http://localhost", cookies=cookies
    ) as client:

        def start(stage: str, ready, auto: bool = True) -> str:
            question = f"Do heat pumps save money? {stage}"
            body = {"question": question, "auto_approve": auto}
            url = f"/api/runs/{client.post('/api/runs', json=body).json()['id']}"
            while not ready(url):
                time.sleep(0.05)
            return url

        def resting(url: str) -> bool:
            runs = {f"/api/runs/{r['id']}": r["status"] for r in client.get("/api/runs").json()}
            return runs[url] != "running"

        def two_are_back(url: str) -> bool:
            events = client.app.state.manager.events[url.rsplit("/", 1)[-1]]
            return sum(e["type"] == "findings" for e in events) == 2

        finished = start("finished", resting)
        client.post(f"{finished}/ask", json={"question": "Which bills did heat pumps cut?"})
        start("waiting", resting, auto=False)
        start("failed", resting)
        start("unwritten", resting)
        client.post(f"{start('stopped', two_are_back)}/stop")
        start("crashed", two_are_back)
        time.sleep(0.5)  # until what is finished has been saved
        os._exit(0)


def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        subprocess.run([sys.executable, __file__, "--use", folder], check=True)
        for name in FILES:
            db = sqlite3.connect(Path(folder) / name)
            db.execute("pragma wal_checkpoint(truncate)")  # a crash leaves its last writes aside
            db.close()
        db = sqlite3.connect(Path(folder) / "runs.db")
        print(json.dumps(db.execute("select question, status from runs").fetchall(), indent=1))
        db.close()
        with zipfile.ZipFile(sys.argv[1], "w", zipfile.ZIP_DEFLATED) as archive:
            for name in FILES:
                archive.write(Path(folder) / name, name)


if __name__ == "__main__":
    if sys.argv[1] == "--use":
        use_the_app(Path(sys.argv[2]))
    else:
        main()
