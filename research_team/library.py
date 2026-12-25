"""The user's own documents, searchable with SQLite full-text search (BM25 ranking).

BM25 needs no embedding model, so it behaves the same with every LLM provider.
"""

import hashlib
import io
import math
import re
import sqlite3
import uuid
from contextlib import closing
from pathlib import Path

from pypdf import PdfReader

CHUNK_WORDS, OVERLAP_WORDS = 220, 40
STOPWORDS = set(
    "a an and are as at be by can do does for from has have how in is it its of on or that the "
    "their this to was were what when where which who why will with".split()
)


def terms(text: str) -> list[str]:
    return [w for w in re.findall(r"\w+", text.lower()) if w not in STOPWORDS and len(w) > 1]


def pdf_pages(data: bytes) -> list[str]:
    return [page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages]


def split_words(text: str) -> list[str]:
    tokens = text.split()
    if tokens and len(text) / len(tokens) > 30:  # a language written without spaces
        return [text[i : i + 600] for i in range(0, len(text), 500)]
    step = CHUNK_WORDS - OVERLAP_WORDS
    last = max(1, len(tokens) - OVERLAP_WORDS)
    return [" ".join(tokens[i : i + CHUNK_WORDS]) for i in range(0, last, step)] if tokens else []


def relevant_parts(text: str, question: str, limit: int) -> str:
    """Shorten a long page to its opening and the parts that share most with the question."""
    if len(text) <= limit:
        return text
    blocks, block = [], ""
    for line in text.splitlines():
        block += line + "\n"
        if len(block) >= 400:
            blocks.append(block)
            block = ""
    blocks = [b[i : i + 1500] for b in [*blocks, block] for i in range(0, len(b), 1500)]
    found = [set(terms(b)) for b in blocks]
    # A word that is on every part of the page says little about where the answer is.
    weight = {
        w: math.log(1 + len(blocks) / (1 + sum(w in f for f in found))) for w in terms(question)
    }
    order = sorted(range(len(blocks)), key=lambda n: -sum(weight.get(w, 0) for w in found[n]))
    keep, used = set(), 0
    for n in [0, *order]:
        if n not in keep and used + len(blocks[n]) <= limit:
            keep.add(n)
            used += len(blocks[n])
    out, last = "", -1
    for n in sorted(keep):
        out += ("" if n == last + 1 else "[Part of this page was left out here]\n") + blocks[n]
        last = n
    return out


class Library:
    def __init__(self, path: Path):
        self.path = path
        with closing(self._connect()) as db, db:
            db.execute(
                "create table if not exists docs (id text primary key, name text, parts int)"
            )
            db.execute(
                "create virtual table if not exists chunks using fts5"
                "(text, label unindexed, doc_id unindexed, tokenize='porter unicode61')"
            )
            if "digest" not in {r["name"] for r in db.execute("pragma table_info(docs)")}:
                db.execute("alter table docs add column digest text")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def add(self, name: str, data: bytes) -> dict:
        """Index a PDF or text file. Raises ValueError if it holds no readable text."""
        digest = hashlib.sha256(data).hexdigest()
        with closing(self._connect()) as db:
            same = db.execute(
                "select id, name, parts from docs where digest = ?", (digest,)
            ).fetchone()
        if same:
            return dict(same)
        if name.lower().endswith(".pdf"):
            try:
                pages = pdf_pages(data)
            except Exception as e:
                raise ValueError("This PDF could not be read. It may be damaged or locked.") from e
            chunks = [(c, f"page {i}") for i, p in enumerate(pages, 1) for c in split_words(p)]
        else:
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError as e:
                raise ValueError("This file is not a PDF or UTF-8 text.") from e
            chunks = [(c, f"part {i}") for i, c in enumerate(split_words(text), 1)]
        if not chunks:
            raise ValueError("No text found. Scanned PDFs need text recognition (OCR) first.")
        doc_id = uuid.uuid4().hex[:12]
        with closing(self._connect()) as db, db:
            db.execute("insert into docs values (?, ?, ?, ?)", (doc_id, name, len(chunks), digest))
            db.executemany(
                "insert into chunks values (?, ?, ?)", [(c, label, doc_id) for c, label in chunks]
            )
        return {"id": doc_id, "name": name, "parts": len(chunks)}

    def all(self) -> list[dict]:
        with closing(self._connect()) as db:
            return [dict(r) for r in db.execute("select id, name, parts from docs order by name")]

    def delete(self, doc_id: str) -> None:
        with closing(self._connect()) as db, db:
            db.execute("delete from chunks where doc_id = ?", (doc_id,))
            db.execute("delete from docs where id = ?", (doc_id,))

    def search(self, query: str, limit: int = 4) -> list[dict]:
        match = " OR ".join(f'"{t}"' for t in terms(query))
        if not match:
            return []
        with closing(self._connect()) as db:
            rows = db.execute(
                "select chunks.rowid as n, text, label, name, doc_id from chunks "
                "join docs on docs.id = doc_id where chunks match ? order by bm25(chunks) limit ?",
                (match, limit),
            ).fetchall()
        return [
            {
                "url": f"doc://{r['doc_id']}/{r['n']}",
                "title": f"{r['name']}, {r['label']}",
                "text": r["text"],
            }
            for r in rows
        ]
