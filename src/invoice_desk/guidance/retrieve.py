"""Retrieval over a GuidanceStore: BM25, vector search, hybrid with rank fusion, and the relevance gate.

Nothing here knows about SQLite. The one place that decides "nothing relevant was found" is the gate in Retriever.search.
"""
from __future__ import annotations

import os
import sqlite3
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Hashable, Sequence

from .embed import Embedder, EmbedderUnavailable, NoEmbedder, passage_fingerprint, passages_to_embed
from .ingest import rules_chunks
from .normalize import embed_query_text, tokenize
from .stopwords import content_tokens
from .store import GuidanceStore, Hit, IndexMismatch, SqliteStore

RRF_K = 60

_OFF = {"0", "off", "false", "no"}


@dataclass
class RetrievalConfig:
    """Every number the retrieval and the gate depend on, in one place. Thresholds are tuned on a dev split in step 8; until
    then they are conservative guesses read off the measurements printed by tools/guidance_probe.py."""
    top_k: int = 5
    candidates: int = 30            # taken from BM25 and from vector search before fusion
    stopwords: bool = True          # leave English and Arabic stopwords out of the BM25 query (the index is unchanged)
    min_bm25: float = 1.0           # gate: a passage needs at least this BM25 score ...
    min_cosine: float = 0.78        # ... or at least this cosine to the query (hybrid only)
    max_rules_with_guidance: int = 1   # at most this many rules chunks in the answer when a guidance passage passed the gate
    rerank_top: int = 20            # how many fused candidates the optional rerank hook sees

    @classmethod
    def from_env(cls) -> "RetrievalConfig":
        return cls(stopwords=(os.environ.get("INVOICE_DESK_GUIDANCE_STOPWORDS") or "1").strip().lower() not in _OFF)


# ------------------------------------------------------------------------------------------------ fusion
def rrf(rankings: Sequence[Sequence[Hashable]], k: int = RRF_K, limit: int | None = None) -> list[tuple[Hashable, float]]:
    """Reciprocal rank fusion. Each ranking is a list of ids, best first; an id scores the sum of 1 / (k + rank) over the
    rankings it appears in (rank starts at 1; an id repeated inside one ranking counts once, at its best place).
    Returns [(id, score)], best first. Ties go to the id that ranks best in any list, then to the one seen first."""
    score: dict[Hashable, float] = {}
    best: dict[Hashable, int] = {}
    first: dict[Hashable, int] = {}
    for ranking in rankings:
        seen: set = set()
        for rank, ident in enumerate(ranking, 1):
            if ident in seen:
                continue
            seen.add(ident)
            score[ident] = score.get(ident, 0.0) + 1.0 / (k + rank)
            best[ident] = min(best.get(ident, rank), rank)
            first.setdefault(ident, len(first))
    order = sorted(score, key=lambda i: (-round(score[i], 12), best[i], first[i]))
    return [(i, score[i]) for i in (order[:limit] if limit else order)]


def fuse(result_lists: Sequence[Sequence[Hit]], k: int = RRF_K, limit: int | None = None) -> list[Hit]:
    """RRF over lists of hits (for example BM25 and vector results). The returned hits carry the fused score and a new rank."""
    by_id = {h.chunk.chunk_id: h for hits in result_lists for h in reversed(hits)}
    fused = rrf([[h.chunk.chunk_id for h in hits] for hits in result_lists], k=k, limit=limit)
    return [Hit(chunk=by_id[i].chunk, score=s, rank=n) for n, (i, s) in enumerate(fused, 1)]


def bm25(store: GuidanceStore, query: str, k: int = 5, stopwords: bool = True, **filters) -> list[Hit]:
    """The top k chunks by BM25. Filters: corpus ('rules' or 'pdf'), lang ('en' or 'ar'), doc."""
    return store.bm25(query, k, {n: v for n, v in filters.items() if v is not None}, stopwords)


# ------------------------------------------------------------------------------------------------ results
@dataclass
class Passage:
    chunk: object                    # a Chunk
    score: float                     # the number the list is ordered by: BM25 in bm25 mode, the fused RRF score in hybrid mode
    rank: int
    bm25: float | None = None        # BM25 score when the chunk was among the BM25 candidates
    cosine: float | None = None      # cosine to the query when the chunk was among the vector candidates
    shared: list[str] = field(default_factory=list)   # content words (after stopwords) the query and the passage have in common
    passed: bool = False             # passed the relevance gate


@dataclass
class SearchResult:
    passages: list[Passage]          # only passages that passed the gate, best first, at most top_k
    answered: bool
    mode: str                        # "bm25" or "hybrid"
    note: str | None = None          # for example why hybrid fell back to bm25
    considered: list[Passage] = field(default_factory=list)   # everything that was looked at, for measurement and tests


Rerank = Callable[[str, list[Hit]], list[Hit]]


class Retriever:
    """Searches a store in bm25 or hybrid mode and applies the relevance gate.

    Gate: a passage is an answer only if (1) it shares at least one content word (a word that is not a stopword) with the
    question, so a vector-only near neighbour cannot answer on its own, and (2) it scores at least min_bm25 in BM25 or
    at least min_cosine in cosine. When nothing passes, the result is answered=False with no passages.

    Corpus balance: short rules chunks outrank long guideline pages in BM25 (length normalisation, and they repeat words
    such as "rule" and "settings"). The simplest honest fix is a cap, not new scoring: when any guidance (pdf) passage passes
    the gate, at most max_rules_with_guidance rules chunks are kept. BM25 scores of two corpora of such different shapes
    are not comparable, so I did not try to make them so; a question that is about a rule still gets its rule chunk, and
    one that is about the regulations is no longer answered with a list of rules.
    """

    def __init__(self, store: GuidanceStore, embedder: Embedder | None = None, config: RetrievalConfig | None = None,
                 rerank: Rerank | None = None):
        self.store = store
        self.embedder = embedder or NoEmbedder()
        self.config = config or RetrievalConfig.from_env()
        self.rerank = rerank                    # optional hook, not enabled by anything in this repository
        self._lock = threading.Lock()

    # ---- vectors
    def has_vectors(self) -> bool:
        return bool(self.store.vector_info())

    def ensure_vectors(self, embedder: Embedder) -> int:
        """Embed every chunk that has no vector (or whose text changed), once. In practice the rules chunks, when the index
        file did not already carry their vectors. Returns how many were embedded."""
        with self._lock:
            have = self.store.vector_info()
            todo = [c for c in self.store.iter_chunks() if have.get(c.chunk_id) != passage_fingerprint(c.text_raw)]
            for start in range(0, len(todo), 32):
                part = todo[start:start + 32]
                vecs = embedder.embed_passages(passages_to_embed(part))
                self.store.put_vectors([(c.chunk_id, passage_fingerprint(c.text_raw), v) for c, v in zip(part, vecs)])
            return len(todo)

    # ---- search
    def search(self, query: str, *, k: int | None = None, mode: str = "auto", embedder: Embedder | None = None,
               **filters) -> SearchResult:
        """mode: "bm25", "hybrid", or "auto" (hybrid when an embedder is available, else bm25). A hybrid request that cannot
        be served (no embedder, no key, model missing) falls back to bm25 and says why in result.note."""
        cfg = self.config
        k = k or cfg.top_k
        filt = {n: v for n, v in filters.items() if v is not None}
        emb = embedder or self.embedder
        note = None
        qvec = None
        if mode in ("hybrid", "auto") and not isinstance(emb, NoEmbedder):
            try:
                self.ensure_vectors(emb)
                qvec = emb.embed_query(embed_query_text(query))      # as typed, lightly cleaned: never the BM25 text
            except (EmbedderUnavailable, IndexMismatch) as exc:
                note = f"hybrid search was not available ({exc}); used BM25 only"
        elif mode == "hybrid":
            note = "hybrid search was not available (embeddings are off); used BM25 only"

        bm_hits = self.store.bm25(query, cfg.candidates, filt, cfg.stopwords)
        bm_by = {h.chunk.chunk_id: h.score for h in bm_hits}
        cos_by: dict[str, float] = {}
        if qvec is not None:
            vec_hits = self.store.vectors(qvec, cfg.candidates, filt)
            cos_by = {h.chunk.chunk_id: h.score for h in vec_hits}
            ranked = fuse([bm_hits, vec_hits], limit=cfg.candidates)
            used = "hybrid"
        else:
            ranked, used = bm_hits, "bm25"
        if self.rerank is not None and ranked:
            head = self.rerank(query, ranked[:cfg.rerank_top])
            ranked = head + ranked[cfg.rerank_top:]

        want = set(content_tokens(tokenize(query)))
        considered: list[Passage] = []
        for n, h in enumerate(ranked, 1):
            cid = h.chunk.chunk_id
            shared = sorted(want & set(h.chunk.text_norm.split()))
            ok = bool(shared) and ((bm_by.get(cid, 0.0) >= cfg.min_bm25) or (cos_by.get(cid, 0.0) >= cfg.min_cosine))
            considered.append(Passage(chunk=h.chunk, score=h.score, rank=n, bm25=bm_by.get(cid), cosine=cos_by.get(cid),
                                      shared=shared, passed=ok))
        passed = [p for p in considered if p.passed]
        if any(p.chunk.corpus == "pdf" for p in passed):
            kept, rules = [], 0
            for p in passed:
                if p.chunk.corpus == "rules":
                    rules += 1
                    if rules > cfg.max_rules_with_guidance:
                        continue
                kept.append(p)
            passed = kept
        passed = passed[:k]
        for n, p in enumerate(passed, 1):
            p.rank = n
        return SearchResult(passages=passed, answered=bool(passed), mode=used, note=note, considered=considered)


# ------------------------------------------------------------------------------------------------ opening
def _index_meta(path: Path) -> dict[str, str]:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return dict(con.execute("select key, value from meta"))
    except sqlite3.Error:
        return {}
    finally:
        con.close()


def open_guidance(index_path: str | Path | None = None, embedder: Embedder | None = None, embedder_id: str | None = None) -> SqliteStore:
    """The store the app searches, held in memory: the rules corpus (always, built from rules.py and the Arabic copy), plus
    the chunks of a built PDF index when index_path names one that exists. One index means BM25 scores are comparable
    across both corpora.

    An index built by a different version is refused (IndexMismatch). Vectors are used only when the index was built by the
    same embedder as the one given; with another embedder that is refused (IndexMismatch) rather than mixed. With no
    embedder (BM25 only) the index opens whatever built its vectors, and the vectors are simply not loaded."""
    want_id = embedder_id or (embedder or NoEmbedder()).id      # embedder_id: for a Gemini embedder that has no key yet
    store = SqliteStore(":memory:", embedder=want_id)
    store.add(rules_chunks())
    if index_path and Path(index_path).exists():
        built_with = _index_meta(Path(index_path)).get("embedder", "none")
        use_vectors = want_id != "none"
        if use_vectors and built_with != want_id:
            raise IndexMismatch(f"the guidance index at {index_path} has vectors from {built_with!r}, this install uses {want_id!r}. "
                                f"Rebuild it with: py tools/build_guidance_index.py --rebuild --embed {want_id.split(':')[0]}")
        disk = SqliteStore(index_path, embedder=built_with)
        try:
            chunks = list(disk.iter_chunks("pdf"))
            store.add(chunks)
            if use_vectors:
                want = {c.chunk_id: passage_fingerprint(c.text_raw) for c in store.iter_chunks()}
                store.put_vectors([(i, f, v) for i, f, v in disk.iter_vectors() if want.get(i) == f])
        finally:
            disk.close()
    return store
