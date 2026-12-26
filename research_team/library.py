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
import zipfile
from contextlib import closing
from pathlib import Path
from typing import Protocol

import sqlite_vec
import trafilatura
from lxml import etree
from pypdf import PdfReader

from .errors import ModelSetupError
from .verify import LEFT_OUT_HERE

log = logging.getLogger(__name__)
CANDIDATES, EMBED_BATCH = 12, 32
MOST_XML = 50_000_000  # bytes of an unpacked Word file
WORD_XML = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

CHUNK_WORDS, OVERLAP_WORDS = 220, 40
STOPWORDS = set(
    "a an and are as at be by can do does for from has have how in is it its of on or that the "
    "their this to was were what when where which who why will with".split()
)


def terms(text: str) -> list[str]:
    return [w for w in re.findall(r"\w+", text.lower()) if w not in STOPWORDS and len(w) > 1]


def pdf_pages(data: bytes) -> list[str]:
    return [page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages]


def excerpt(text: str, words: list[str], around: int = 160) -> str:
    """The part of a text that has the first of these words, which are in small letters."""
    text = " ".join(text.split())
    at = min((i for w in words if (i := text.lower().find(w)) >= 0), default=0)
    start = 0 if at < around / 2 else text.rfind(" ", 0, at - around // 3) + 1
    end = start + around
    if end < len(text):
        end = text.rfind(" ", start, end)
    return ("… " if start else "") + text[start:end] + (" …" if end < len(text) else "")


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
    gap = f"{LEFT_OUT_HERE}\n"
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


def plain_text(name: str, data: bytes) -> str:
    """The text of a Word file, a saved web page or a text file."""
    kind = Path(name).suffix.lower()
    if kind == ".docx":
        try:
            return docx_text(data)
        except Exception as e:
            raise ValueError(
                "This Word file could not be read. It may be damaged or locked."
            ) from e
    if kind in (".html", ".htm"):
        return trafilatura.extract(data, include_comments=False) or ""
    if kind == ".doc":
        raise ValueError("This is an old Word file. Save it as .docx or PDF first.")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as e:
        raise ValueError("This is not a PDF, a Word file, a web page or a text file.") from e


def safe_xml(data: bytes):
    """Parse XML so that whoever wrote it can't make this program load anything else."""
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    try:
        return etree.fromstring(data, parser)
    except etree.XMLSyntaxError as e:
        raise ValueError("This is not XML") from e


def docx_text(data: bytes) -> str:
    """The paragraphs of a Word file, which is a ZIP archive of XML."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        main = archive.getinfo("word/document.xml")
        if main.file_size > MOST_XML:  # a small archive can unpack to more than there is memory
            raise ValueError("too large")
        xml = archive.read(main)
    root, paragraphs = safe_xml(xml), []
    for paragraph in root.iter(f"{WORD_XML}p"):
        parts = {f"{WORD_XML}t": None, f"{WORD_XML}tab": " ", f"{WORD_XML}br": "\n"}
        text = "".join(parts[n.tag] or n.text or "" for n in paragraph.iter(*parts))
        paragraphs.append(text)
    return "\n".join(paragraphs)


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
            known = {r["name"] for r in db.execute("pragma table_info(docs)")}
            for column in ("digest", "link"):  # `link`: where a page from the web is
                if column not in known:
                    db.execute(f"alter table docs add column {column} text")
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

    def add(self, name: str, data: bytes, link: str = "") -> dict:
        """Index a file, or the text of the web page at `link`. Raises ValueError if it holds no
        readable text."""
        digest = hashlib.sha256(data).hexdigest()
        with closing(self._connect()) as db:
            same = db.execute(
                "select id, name, parts, link from docs where digest = ?", (digest,)
            ).fetchone()
        if same:
            return dict(same)
        if name.lower().endswith(".pdf") and not link:
            try:
                pages = pdf_pages(data)
            except Exception as e:
                raise ValueError("This PDF could not be read. It may be damaged or locked.") from e
            chunks = [(c, f"page {i}") for i, p in enumerate(pages, 1) for c in split_words(p)]
        else:
            text = data.decode() if link else plain_text(name, data)
            chunks = [(c, f"part {i}") for i, c in enumerate(split_words(text), 1)]
        if not chunks:
            raise ValueError("No text found. Scanned PDFs need text recognition (OCR) first.")
        doc_id = uuid.uuid4().hex[:12]
        with closing(self._connect()) as db, db:
            db.execute(
                "insert into docs (id, name, parts, digest, link) values (?, ?, ?, ?, ?)",
                (doc_id, name, len(chunks), digest, link),
            )
            db.executemany(
                "insert into chunks values (?, ?, ?)", [(c, label, doc_id) for c, label in chunks]
            )
        self._add_vectors()
        return {"id": doc_id, "name": name, "parts": len(chunks), "link": link}

    def has_pages(self) -> bool:
        """Whether there is a page from the web among the documents."""
        with closing(self._connect()) as db:
            return db.execute("select 1 from docs where link != ''").fetchone() is not None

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
            rows = db.execute("select id, name, parts, link from docs order by name")
            return [dict(r) for r in rows]

    def passage(self, address: str) -> str:
        """The text at an address that `search` gave, or nothing."""
        _, _, number = address.rpartition("/")
        with closing(self._connect()) as db:
            found = db.execute("select text from chunks where rowid = ?", (int(number),)).fetchone()
        return found["text"] if found else ""

    def find(self, words: str, limit: int = 6) -> list[dict]:
        """Documents with these words in their name or text, for somebody who is typing. That never
        asks the model that finds meaning, which would take the memory of another one."""
        wanted = words.lower().split()
        named = [d for d in self.all() if wanted and all(w in d["name"].lower() for w in wanted)]
        found = [{"id": d["id"], "name": d["name"], "text": ""} for d in named]
        passages = self._by_words(words)
        marks = ",".join("?" * len(passages))
        with closing(self._connect()) as db:
            rows = db.execute(
                "select chunks.rowid as n, text, doc_id, name from chunks "
                f"join docs on docs.id = doc_id where chunks.rowid in ({marks})",
                passages,
            ).fetchall()
        for row in sorted(rows, key=lambda row: passages.index(row["n"])):
            has_all = all(word in row["text"].lower() for word in wanted)
            if has_all and row["doc_id"] not in {f["id"] for f in found}:
                text = excerpt(row["text"], wanted)
                found.append({"id": row["doc_id"], "name": row["name"], "text": text})
        return found[:limit]

    def delete(self, doc_id: str) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                "delete from vectors where chunk in (select rowid from chunks where doc_id = ?)",
                (doc_id,),
            )
            db.execute("delete from chunks where doc_id = ?", (doc_id,))
            db.execute("delete from docs where id = ?", (doc_id,))

    def search(self, query: str, limit: int = 4, only_public: bool = False) -> list[dict]:
        """Passages that fit a query. `only_public`: from pages of the web, not from files."""
        best = merge_rankings(self._by_words(query), self._by_meaning(query))
        if not only_public:  # otherwise some of them are about to go
            best = best[:limit]
        marks = ",".join("?" * len(best))
        with closing(self._connect()) as db:
            rows = {
                r["n"]: r
                for r in db.execute(
                    "select chunks.rowid as n, text, label, name, doc_id, link from chunks "
                    f"join docs on docs.id = doc_id where chunks.rowid in ({marks})",
                    best,
                )
            }
        return [
            {
                "url": f"doc://{r['doc_id']}/{n}",
                "title": f"{r['name']}, {r['label']}",
                "text": r["text"],
                "link": r["link"] or "",
            }
            for n in best
            if (r := rows.get(n)) and (r["link"] or not only_public)
        ][:limit]
