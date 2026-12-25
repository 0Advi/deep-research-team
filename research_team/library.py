"""The user's own documents, in SQLite.

Search matches words (BM25). With an embedding model it also matches meaning, and the two
rankings are merged. If that model can't be reached, matching words still works.
"""

import hashlib
import io
import logging
import math
import re
import sqlite3
import uuid
from contextlib import closing
from pathlib import Path
from typing import Protocol

import sqlite_vec
from pypdf import PdfReader

from .errors import ModelSetupError

log = logging.getLogger(__name__)
CANDIDATES, EMBED_BATCH = 12, 32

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


def size(text: str) -> int:
    """Length in bytes. A model has room for far fewer characters of Hindi than of English."""
    return len(text.encode())


def relevant_parts(text: str, question: str, limit: int) -> str:
    """Shorten a long page to its opening and the parts that share most with the question. `limit`
    is in bytes."""
    if size(text) <= limit:
        return text
    blocks, block = [], ""
    for line in text.splitlines():
        block += line + "\n"
        if len(block) >= 400:
            blocks.append(block)
            block = ""
    longest = min(1500, limit * len(text) // size(text) // 3)  # in characters
    blocks = [b[i : i + longest] for b in [*blocks, block] for i in range(0, len(b), longest)]
    found = [set(terms(b)) for b in blocks]
    # A word that is on every part of the page says little about where the answer is.
    weight = {
        w: math.log(1 + len(blocks) / (1 + sum(w in f for f in found))) for w in terms(question)
    }
    order = sorted(range(len(blocks)), key=lambda n: -sum(weight.get(w, 0) for w in found[n]))
    gap = "[Part of this page was left out here]\n"
    keep, used = set(), 0
    for n in [0, *order]:
        needed = size(blocks[n] + gap)
        if n not in keep and used + needed <= limit:
            keep.add(n)
            used += needed
    out, last = "", -1
    for n in sorted(keep):
        out += ("" if n == last + 1 else gap) + blocks[n]
        last = n
    return out


class Embedder(Protocol):
    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...
    def embed_query(self, text: str) -> list[float]: ...


def build_embedder(name: str) -> Embedder | None:
    """The embedding model that is written like this, such as "ollama:all-minilm"."""
    if not name:
        return None
    provider, _, model = name.partition(":")
    if provider == "ollama" and model:
        from langchain_ollama import OllamaEmbeddings

        return OllamaEmbeddings(model=model)
    if provider == "openai" and model:
        from langchain_openai import OpenAIEmbeddings

        return OpenAIEmbeddings(model=model)
    raise ModelSetupError("An embedding model is written like ollama:NAME or openai:NAME.")


def merge_rankings(*rankings: list[int]) -> list[int]:
    """Reciprocal rank fusion: being high in either list counts, being in both counts double."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for place, item in enumerate(ranking):
            scores[item] = scores.get(item, 0) + 1 / (60 + place)
    return sorted(scores, key=lambda item: -scores[item])


class Library:
    def __init__(self, path: Path, embedder: Embedder | None = None):
        self.path = path
        self.use(embedder)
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
            db.execute(
                "create table if not exists vectors"
                "(chunk integer, model text, vector blob, primary key (chunk, model))"
            )

    def use(self, embedder: Embedder | None) -> None:
        """Search by meaning with this model from now on, or not at all."""
        self.embedder = embedder
        # Vectors from different models can't be compared, so each is stored with its model.
        self.model = str(getattr(embedder, "model", type(embedder).__name__))

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        if self.embedder:
            db.enable_load_extension(True)
            sqlite_vec.load(db)
            db.enable_load_extension(False)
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
        self._add_vectors()
        return {"id": doc_id, "name": name, "parts": len(chunks)}

    def _add_vectors(self) -> bool:
        """Embed every passage that has no vector yet, including ones added before the embedding
        model was chosen. False if meaning can't be searched right now."""
        if not self.embedder:
            return False
        with closing(self._connect()) as db:
            rows = db.execute(
                "select rowid as n, text from chunks where rowid not in "
                "(select chunk from vectors where model = ?)",
                (self.model,),
            ).fetchall()
            try:
                for i in range(0, len(rows), EMBED_BATCH):
                    batch = rows[i : i + EMBED_BATCH]
                    vectors = self.embedder.embed_documents([r["text"] for r in batch])
                    with db:
                        db.executemany(
                            # A passage deleted in the meantime must not leave a vector behind.
                            "insert or replace into vectors select ?1, ?2, ?3 "
                            "where exists (select 1 from chunks where rowid = ?1)",
                            [
                                (r["n"], self.model, sqlite_vec.serialize_float32(v))
                                for r, v in zip(batch, vectors, strict=True)
                            ],
                        )
            except Exception:
                log.warning("The embedding model failed, so only words are matched", exc_info=True)
                return False
        return True

    def _by_meaning(self, query: str) -> list[int]:
        if not self._add_vectors():
            return []
        try:
            vector = sqlite_vec.serialize_float32(self.embedder.embed_query(query))
        except Exception:
            log.warning("The embedding model failed, so only words are matched", exc_info=True)
            return []
        with closing(self._connect()) as db:
            rows = db.execute(
                "select chunk from vectors where model = ? "
                "order by vec_distance_cosine(vector, ?) limit ?",
                (self.model, vector, CANDIDATES),
            )
            return [r["chunk"] for r in rows]

    def _by_words(self, query: str) -> list[int]:
        match = " OR ".join(f'"{t}"' for t in terms(query))
        if not match:
            return []
        with closing(self._connect()) as db:
            rows = db.execute(
                "select rowid as n from chunks where chunks match ? order by bm25(chunks) limit ?",
                (match, CANDIDATES),
            )
            return [r["n"] for r in rows]

    def all(self) -> list[dict]:
        with closing(self._connect()) as db:
            return [dict(r) for r in db.execute("select id, name, parts from docs order by name")]

    def delete(self, doc_id: str) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                "delete from vectors where chunk in (select rowid from chunks where doc_id = ?)",
                (doc_id,),
            )
            db.execute("delete from chunks where doc_id = ?", (doc_id,))
            db.execute("delete from docs where id = ?", (doc_id,))

    def search(self, query: str, limit: int = 4) -> list[dict]:
        best = merge_rankings(self._by_words(query), self._by_meaning(query))[:limit]
        marks = ",".join("?" * len(best))
        with closing(self._connect()) as db:
            rows = {
                r["n"]: r
                for r in db.execute(
                    "select chunks.rowid as n, text, label, name, doc_id from chunks "
                    f"join docs on docs.id = doc_id where chunks.rowid in ({marks})",
                    best,
                )
            }
        return [
            {
                "url": f"doc://{r['doc_id']}/{n}",
                "title": f"{r['name']}, {r['label']}",
                "text": r["text"],
            }
            for n in best
            if (r := rows.get(n))
        ]
