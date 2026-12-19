"""Where guidance chunks live and how they are searched.

GuidanceStore is the interface retrieval talks to. SqliteStore implements it with SQLite FTS5 (BM25). A later PgVectorStore
would map bm25() to tsvector with the 'simple' configuration (the text is already normalised, so Arabic is not left to a
Postgres language config). Vector search joins the interface with the embedding step.

An index file is stamped with the versions and the embedder that built it. Opening it with different expectations is
refused with a message, never quietly mixed.
"""
from __future__ import annotations

import sqlite3
import struct
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Sequence

from .ingest import CHUNKER_VERSION, Chunk
from .normalize import NORMALIZER_VERSION, tokenize
from .stopwords import content_tokens

SCHEMA_VERSION = "2"
MAX_QUERY_TOKENS = 64
FILTERS = ("corpus", "lang", "doc")


class IndexMismatch(Exception):
    """The index was built by something other than what is now asking to use it."""


@dataclass
class Hit:
    chunk: Chunk
    score: float        # higher is better; only comparable within one result list
    rank: int = 0       # 1 is best


class GuidanceStore(ABC):
    @abstractmethod
    def add(self, chunks: list[Chunk]) -> None:
        """Add chunks; a chunk with an existing id replaces it."""

    @abstractmethod
    def clear(self, corpus: str | None = None, doc: str | None = None) -> None:
        """Remove everything, or one corpus, or one document."""

    @abstractmethod
    def bm25(self, query: str, k: int = 10, filters: dict | None = None, stopwords: bool = True) -> list[Hit]:
        """The best k chunks for a query, ranked by BM25 over the normalised text. filters: corpus, lang, doc.
        stopwords: leave English and Arabic stopwords out of the query (the index is not affected)."""

    @abstractmethod
    def put_vectors(self, items: list[tuple[str, str, Sequence[float]]]) -> None:
        """Store (chunk_id, fingerprint of the text, unit-length vector) for chunks already added."""

    @abstractmethod
    def vectors(self, query_vec: Sequence[float], k: int = 10, filters: dict | None = None) -> list[Hit]:
        """The k chunks whose vectors are closest (cosine; vectors are unit length) to query_vec. Chunks without a vector are not returned."""

    @abstractmethod
    def vector_info(self) -> dict[str, str]:
        """chunk_id to the fingerprint stored with its vector."""

    @abstractmethod
    def iter_vectors(self) -> Iterator[tuple[str, str, list[float]]]: ...

    @abstractmethod
    def get(self, chunk_id: str) -> Chunk | None: ...

    @abstractmethod
    def iter_chunks(self, corpus: str | None = None) -> Iterator[Chunk]: ...

    @abstractmethod
    def stats(self) -> dict:
        """Counts: chunks, by_corpus, by_doc, by_lang."""

    @abstractmethod
    def meta(self) -> dict[str, str]:
        """What the index was built with."""

    @abstractmethod
    def close(self) -> None: ...


def fts5_available() -> bool:
    try:
        con = sqlite3.connect(":memory:")
        con.execute("create virtual table t using fts5(x)")
        con.close()
        return True
    except sqlite3.Error:
        return False


_COLUMNS = ("chunk_id", "corpus", "doc", "title", "page", "page_end", "section", "lang", "text_raw", "text_norm",
            "source_sha256", "chunker_version", "flagged")


def _chunk(row) -> Chunk:
    return Chunk(**dict(zip(_COLUMNS, row)))


def _pack(vec: Sequence[float]) -> bytes:
    return struct.pack(f"<{len(vec)}f", *vec)


def _unpack(blob: bytes) -> list[float]:
    return list(struct.unpack(f"<{len(blob) // 4}f", blob))


def fts_query(query: str, stopwords: bool = False) -> str | None:
    """An FTS5 MATCH expression: the normalised words of the query, each quoted so that AND, OR, NOT or a quote mark in
    the question is just a word, joined with OR. With stopwords=True the English and Arabic stopwords are left out of the
    query. None when there is nothing to search for."""
    seen: list[str] = []
    tokens = tokenize(query)
    for t in (content_tokens(tokens) if stopwords else tokens):
        if t not in seen:
            seen.append(t)
    if not seen:
        return None
    return " OR ".join('"' + t.replace('"', "") + '"' for t in seen[:MAX_QUERY_TOKENS])


class SqliteStore(GuidanceStore):
    def __init__(self, path: str | Path = ":memory:", *, embedder: str = "none", reset_on_mismatch: bool = False):
        if not fts5_available():
            raise RuntimeError("this Python's SQLite was built without FTS5, which guidance search needs")
        self.path = str(path)
        self.expected = {"schema_version": SCHEMA_VERSION, "chunker_version": CHUNKER_VERSION,
                         "normalizer_version": NORMALIZER_VERSION, "embedder": embedder}
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._matrix = None
        self._con = sqlite3.connect(self.path, check_same_thread=False)
        try:
            self._open(reset_on_mismatch)
        except Exception:
            self._con.close()
            raise

    # ---- setup ----
    def _open(self, reset: bool) -> None:
        have = self._con.execute("select name from sqlite_master where name = 'meta'").fetchone()
        if have:
            found = dict(self._con.execute("select key, value from meta"))
            wrong = {k: (found.get(k), v) for k, v in self.expected.items() if found.get(k) != v}
            if wrong:
                if not reset:
                    detail = "; ".join(f"{k}: index has {a!r}, this install uses {b!r}" for k, (a, b) in wrong.items())
                    raise IndexMismatch(f"the guidance index at {self.path} does not match ({detail}). "
                                        "Rebuild it with: py tools/build_guidance_index.py --rebuild")
                for table in ("fts", "chunks", "meta", "sources", "vectors"):
                    self._con.execute(f"drop table if exists {table}")
                self._con.commit()
                have = None
        if not have:
            with self._con:
                self._con.executescript(f"""
                    create table meta(key text primary key, value text not null);
                    create table chunks(
                        rowid integer primary key, chunk_id text unique not null, corpus text not null, doc text not null,
                        title text, page integer, page_end integer, section text, lang text, text_raw text not null,
                        text_norm text not null, source_sha256 text, chunker_version text, flagged text);
                    create index chunks_doc on chunks(doc);
                    create table sources(doc text primary key, sha256 text not null, pages integer, chunks integer, empty_pages text);
                    create table vectors(chunk_id text primary key, fingerprint text not null, vec blob not null);
                    create virtual table fts using fts5(text_norm, tokenize = 'unicode61 remove_diacritics 0');
                """)
                self._con.executemany("insert into meta values (?, ?)", self.expected.items())

    # ---- writing ----
    def add(self, chunks: list[Chunk]) -> None:
        self._matrix = None
        with self._lock, self._con:
            for c in chunks:
                old = self._con.execute("select rowid from chunks where chunk_id = ?", (c.chunk_id,)).fetchone()
                if old:
                    self._con.execute("delete from fts where rowid = ?", old)
                    self._con.execute("delete from chunks where rowid = ?", old)
                    self._con.execute("delete from vectors where chunk_id = ?", (c.chunk_id,))
                cur = self._con.execute(f"insert into chunks ({', '.join(_COLUMNS)}) values ({', '.join('?' * len(_COLUMNS))})",
                                        [getattr(c, name) for name in _COLUMNS])
                self._con.execute("insert into fts (rowid, text_norm) values (?, ?)", (cur.lastrowid, c.text_norm))

    def clear(self, corpus: str | None = None, doc: str | None = None) -> None:
        where, args = [], []
        for col, val in (("corpus", corpus), ("doc", doc)):
            if val is not None:
                where.append(f"{col} = ?")
                args.append(val)
        cond = (" where " + " and ".join(where)) if where else ""
        self._matrix = None
        with self._lock, self._con:
            self._con.execute(f"delete from fts where rowid in (select rowid from chunks{cond})", args)
            self._con.execute(f"delete from vectors where chunk_id in (select chunk_id from chunks{cond})", args)
            self._con.execute(f"delete from chunks{cond}", args)
            if doc is not None or corpus in (None, "pdf"):
                self._con.execute("delete from sources" + (" where doc = ?" if doc is not None else ""), [doc] if doc is not None else [])

    def set_source(self, doc: str, sha256: str, pages: int, chunks: int, empty_pages: list[int]) -> None:
        """Remember which PDF (by hash) a document's chunks came from, so an unchanged file is not read again."""
        with self._lock, self._con:
            self._con.execute("insert or replace into sources values (?, ?, ?, ?, ?)", (doc, sha256, pages, chunks, ",".join(map(str, empty_pages))))

    def sources(self) -> dict[str, dict]:
        with self._lock:
            return {d: dict(sha256=s, pages=p, chunks=n, empty_pages=[int(x) for x in e.split(",") if x])
                    for d, s, p, n, e in self._con.execute("select doc, sha256, pages, chunks, empty_pages from sources")}

    # ---- reading ----
    @staticmethod
    def _filter_sql(filters: dict | None) -> tuple[list[str], list]:
        where, args = [], []
        for name, value in (filters or {}).items():
            if name not in FILTERS:
                raise ValueError(f"unknown filter {name!r}; use one of {', '.join(FILTERS)}")
            if value is not None:
                where.append(f"c.{name} = ?")
                args.append(value)
        return where, args

    def put_vectors(self, items: list[tuple[str, str, Sequence[float]]]) -> None:
        with self._lock, self._con:
            self._con.executemany("insert or replace into vectors values (?, ?, ?)", [(i, f, _pack(v)) for i, f, v in items])
        self._matrix = None

    def vector_info(self) -> dict[str, str]:
        with self._lock:
            return dict(self._con.execute("select chunk_id, fingerprint from vectors"))

    def iter_vectors(self) -> Iterator[tuple[str, str, list[float]]]:
        with self._lock:
            rows = self._con.execute("select chunk_id, fingerprint, vec from vectors order by rowid").fetchall()
        return iter([(i, f, _unpack(b)) for i, f, b in rows])

    def _load_matrix(self):
        """(chunk ids, one row of floats per id), cached until vectors change. A numpy array when numpy is installed."""
        if getattr(self, "_matrix", None) is None:
            with self._lock:
                rows = self._con.execute("select chunk_id, vec from vectors order by rowid").fetchall()
            ids = [r[0] for r in rows]
            try:
                import numpy as np
                mat = np.frombuffer(b"".join(r[1] for r in rows), dtype="<f4").reshape(len(rows), -1) if rows else None
            except ImportError:
                mat = [_unpack(r[1]) for r in rows]
            self._matrix = (ids, mat)
        return self._matrix

    def vectors(self, query_vec: Sequence[float], k: int = 10, filters: dict | None = None) -> list[Hit]:
        if k <= 0:
            return []
        ids, mat = self._load_matrix()
        if not ids:
            return []
        try:
            import numpy as np
            scores = (mat @ np.asarray(query_vec, dtype="<f4")).tolist() if len(query_vec) == mat.shape[1] else None
        except ImportError:
            scores = [sum(a * b for a, b in zip(row, query_vec)) for row in mat] if len(query_vec) == len(mat[0]) else None
        if scores is None:
            raise IndexMismatch("the query vector and the stored vectors have different sizes: they come from different embedders")
        where, args = self._filter_sql(filters)
        allowed = None
        if where:
            with self._lock:
                allowed = {r[0] for r in self._con.execute(f"select c.chunk_id from chunks c where {' and '.join(where)}", args)}
        order = sorted((i for i in range(len(ids)) if allowed is None or ids[i] in allowed), key=lambda i: (-scores[i], i))[:k]
        out = []
        for n, i in enumerate(order, 1):
            chunk = self.get(ids[i])
            if chunk:
                out.append(Hit(chunk=chunk, score=scores[i], rank=n))
        return out

    def bm25(self, query: str, k: int = 10, filters: dict | None = None, stopwords: bool = True) -> list[Hit]:
        match = fts_query(query, stopwords)
        if match is None or k <= 0:
            return []
        where, args = self._filter_sql(filters)
        where.insert(0, "fts match ?")
        args.insert(0, match)
        sql = (f"select {', '.join('c.' + col for col in _COLUMNS)}, bm25(fts) as s from fts join chunks c on c.rowid = fts.rowid "
               f"where {' and '.join(where)} order by s, c.rowid limit ?")
        with self._lock:
            rows = self._con.execute(sql, [*args, k]).fetchall()
        return [Hit(chunk=_chunk(r[:-1]), score=-r[-1], rank=i) for i, r in enumerate(rows, 1)]

    def get(self, chunk_id: str) -> Chunk | None:
        with self._lock:
            row = self._con.execute(f"select {', '.join(_COLUMNS)} from chunks where chunk_id = ?", (chunk_id,)).fetchone()
        return _chunk(row) if row else None

    def iter_chunks(self, corpus: str | None = None) -> Iterator[Chunk]:
        sql = f"select {', '.join(_COLUMNS)} from chunks" + (" where corpus = ?" if corpus else "") + " order by rowid"
        with self._lock:
            rows = self._con.execute(sql, [corpus] if corpus else []).fetchall()
        return iter([_chunk(r) for r in rows])

    def stats(self) -> dict:
        with self._lock:
            def count(col):
                return dict(self._con.execute(f"select {col}, count(*) from chunks group by {col} order by {col}"))
            total = self._con.execute("select count(*) from chunks").fetchone()[0]
            return {"chunks": total, "by_corpus": count("corpus"), "by_doc": count("doc"), "by_lang": count("lang")}

    def meta(self) -> dict[str, str]:
        with self._lock:
            return dict(self._con.execute("select key, value from meta"))

    def close(self) -> None:
        with self._lock:
            self._con.close()
