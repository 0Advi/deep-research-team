"""Pages that the team has read, and what searches brought, kept on this computer.

So a follow-up question can be answered from whole pages and not only from the quotes of a report,
the reader can look at a quote in its page, and new research on the same subject does not ask the
web for everything again. Only pages of the public web are kept, and they go when no run needs them.
"""

import json
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .library import terms

FEWEST, SHARE = 3, 0.6  # words of a question that a page needs to be about it, and their share
MOST_WORDS = 400_000  # characters kept of one page


def ago(**time: float) -> str:
    return (datetime.now(UTC) - timedelta(**time)).isoformat()


class Shelf:
    def __init__(self, path: Path):
        self.path = path
        with closing(self._connect()) as db, db:
            db.executescript(
                """create table if not exists pages (url text primary key, title text, text text,
                     about text, read_at text);
                   create table if not exists used (run_id text, url text,
                     primary key (run_id, url));
                   create table if not exists searches (place text, words text, results text,
                     at text, primary key (place, words));
                   create virtual table if not exists texts using fts5
                     (text, url unindexed, tokenize='porter unicode61');"""
            )

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("pragma journal_mode = wal")
        db.execute("pragma synchronous = normal")
        return db

    @staticmethod
    def _page(row: sqlite3.Row) -> dict:
        return {"title": row["title"], "text": row["text"], "read_at": row["read_at"]} | json.loads(
            row["about"]
        )

    def put(self, url: str, title: str, text: str, **about) -> None:
        """Keep a page, or a newer reading of it. `about` is whatever else is known about it."""
        text = text[:MOST_WORDS]
        with closing(self._connect()) as db, db:
            now = datetime.now(UTC).isoformat()
            row = (url, title, text, json.dumps(about), now)
            db.execute("insert or replace into pages values (?, ?, ?, ?, ?)", row)
            db.execute("delete from texts where url = ?", (url,))
            db.execute("insert into texts values (?, ?)", (text, url))

    def page(self, url: str, days: float) -> dict | None:
        """A page, unless it was read longer ago than that."""
        with closing(self._connect()) as db:
            row = db.execute(
                "select * from pages where url = ? and read_at > ?", (url, ago(days=days))
            ).fetchone()
        return self._page(row) if row else None

    def about(self, question: str, days: float, most: int = 3) -> dict[str, dict]:
        """Pages on the subject of a question, the best first."""
        wanted = list(dict.fromkeys(terms(question)))
        if len(wanted) < FEWEST:
            return {}
        with closing(self._connect()) as db:
            rows = db.execute(
                "select pages.* from texts join pages using (url) where texts match ? "
                "and read_at > ? order by bm25(texts) limit 12",
                (" OR ".join(f'"{word}"' for word in wanted), ago(days=days)),
            ).fetchall()
        found = {}
        for row in rows:
            has = set(terms(f"{row['title']} {row['text']}"))
            shared = sum(any(word[:6] == other[:6] for other in has) for word in wanted)
            if shared >= max(FEWEST, SHARE * len(wanted)):
                found[row["url"]] = self._page(row)
        return dict(list(found.items())[:most])

    # ---------- Which run has used what ----------

    def use(self, run_id: str, urls: Iterable[str]) -> None:
        with closing(self._connect()) as db, db:
            db.executemany("insert or ignore into used values (?, ?)", [(run_id, u) for u in urls])

    def of_run(self, run_id: str) -> dict[str, dict]:
        with closing(self._connect()) as db:
            rows = db.execute(
                "select pages.* from used join pages using (url) where run_id = ?", (run_id,)
            )
            return {row["url"]: self._page(row) for row in rows}

    def share(self, run_id: str, other: str) -> None:
        """What one run has read counts for the other as well."""
        with closing(self._connect()) as db, db:
            db.execute(
                "insert or ignore into used select ?, url from used where run_id = ?",
                (other, run_id),
            )

    def forget(self, run_id: str) -> None:
        """Let go of what only this run has used."""
        with closing(self._connect()) as db, db:
            db.execute("delete from used where run_id = ?", (run_id,))
            self._tidy(db)

    def _tidy(self, db: sqlite3.Connection) -> None:
        """Throw out what no run uses. A run at work says so at its end, so new pages stay a day."""
        old = "url not in (select url from used) and read_at < ?"
        gone = [r["url"] for r in db.execute(f"select url from pages where {old}", (ago(days=1),))]
        db.executemany("delete from pages where url = ?", [(url,) for url in gone])
        db.executemany("delete from texts where url = ?", [(url,) for url in gone])

    # ---------- What searches brought ----------

    def results(self, place: str, words: str, hours: float) -> list[dict] | None:
        with closing(self._connect()) as db:
            row = db.execute(
                "select results from searches where place = ? and words = ? and at > ?",
                (place, words.lower(), ago(hours=hours)),
            ).fetchone()
        return json.loads(row["results"]) if row else None

    def keep(self, place: str, words: str, results: list[dict]) -> None:
        with closing(self._connect()) as db, db:
            db.execute("delete from searches where at < ?", (ago(days=2),))
            row = (place, words.lower(), json.dumps(results), datetime.now(UTC).isoformat())
            db.execute("insert or replace into searches values (?, ?, ?, ?)", row)

    # ---------- For the settings ----------

    def size(self) -> dict[str, int]:
        with closing(self._connect()) as db:
            pages, characters = db.execute(
                "select count(*), coalesce(sum(length(text)), 0) from pages"
            ).fetchone()
        return {"pages": pages, "characters": characters}

    def empty(self) -> None:
        with closing(self._connect()) as db, db:
            for table in ("pages", "used", "searches", "texts"):
                db.execute(f"delete from {table}")
