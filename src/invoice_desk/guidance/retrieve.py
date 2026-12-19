"""Retrieval over a GuidanceStore: BM25, rank fusion, and the store the app searches.

Nothing here knows about SQLite. Vector search and the relevance gate join this module with the embedding step.
"""
from __future__ import annotations

from pathlib import Path
from typing import Hashable, Sequence

from .ingest import rules_chunks
from .store import GuidanceStore, Hit, SqliteStore

RRF_K = 60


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


def bm25(store: GuidanceStore, query: str, k: int = 5, **filters) -> list[Hit]:
    """The top k chunks by BM25. Filters: corpus ('rules' or 'pdf'), lang ('en' or 'ar'), doc."""
    return store.bm25(query, k, {n: v for n, v in filters.items() if v is not None})


def open_guidance(index_path: str | Path | None = None) -> SqliteStore:
    """The store the app searches, held in memory: the rules corpus (always, built from rules.py and the Arabic copy), plus
    the chunks of a built PDF index when index_path names one that exists. One index means BM25 scores are comparable
    across both corpora. A PDF index built by a different version or embedder is refused (IndexMismatch)."""
    store = SqliteStore(":memory:")
    store.add(rules_chunks())
    if index_path and Path(index_path).exists():
        disk = SqliteStore(index_path)           # raises IndexMismatch when it was built differently
        try:
            store.add(list(disk.iter_chunks("pdf")))
        finally:
            disk.close()
    return store
