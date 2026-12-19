"""Builds the guidance index (BM25, no embeddings) from the PDFs in data/guidance_src/ into data/guidance/index.sqlite.

    py tools/build_guidance_index.py             add new or changed PDFs, drop removed ones, skip unchanged ones (by sha256)
    py tools/build_guidance_index.py --rebuild   start from an empty index

Both folders are git-ignored: the PDFs are never committed. A PDF that cannot be indexed (no text layer, text in reverse
order, not a PDF) is listed with the reason and left out; pages without text are listed too. Nothing is sent anywhere.
"""
import argparse
import hashlib
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from invoice_desk.guidance.embed import EmbedderUnavailable, LocalOnnxEmbedder, NoEmbedder, build_embedder, passage_fingerprint, passages_to_embed  # noqa: E402
from invoice_desk.guidance.ingest import ingest_pdf, rules_chunks  # noqa: E402
from invoice_desk.guidance.store import IndexMismatch, SqliteStore  # noqa: E402

DEFAULT_SRC = ROOT / "data" / "guidance_src"
DEFAULT_OUT = ROOT / "data" / "guidance" / "index.sqlite"


def embed_missing(store: SqliteStore, embedder, batch: int = 16) -> int:
    """Give every chunk of the index, and every rules chunk, a vector from the embedder. Returns how many were embedded."""
    have = store.vector_info()
    todo = [c for c in [*store.iter_chunks("pdf"), *rules_chunks()] if have.get(c.chunk_id) != passage_fingerprint(c.text_raw)]
    for start in range(0, len(todo), batch):
        part = todo[start:start + batch]
        vecs = embedder.embed_passages(passages_to_embed(part))      # the repaired copy of the raw text, never text_norm
        store.put_vectors([(c.chunk_id, passage_fingerprint(c.text_raw), v) for c, v in zip(part, vecs)])
    return len(todo)


def build(src: Path = DEFAULT_SRC, out: Path = DEFAULT_OUT, rebuild: bool = False, embedder=None) -> dict:
    """Index every PDF in src. Returns {"docs": {doc: report fields}, "removed": [...], "seconds": float, "bytes": int, "chunks": int,
    "embedded": int}. With an embedder, every chunk (and every rules chunk) also gets a vector."""
    t0 = time.time()
    if rebuild and out.exists():
        out.unlink()
    embedder = embedder or NoEmbedder()
    store = SqliteStore(out, embedder=embedder.id)    # raises IndexMismatch for an index built by another version or embedder
    embedded = 0
    try:
        known = store.sources()
        pdfs = sorted(src.glob("*.pdf")) if src.exists() else []
        names = {p.stem for p in pdfs}
        removed = sorted(set(known) - names)
        for doc in removed:
            store.clear(doc=doc)
        docs: dict[str, dict] = {}
        for path in pdfs:
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            if known.get(path.stem, {}).get("sha256") == sha:
                docs[path.stem] = dict(status="unchanged", **{k: known[path.stem][k] for k in ("pages", "chunks", "empty_pages")})
                continue
            chunks, report = ingest_pdf(path)
            store.clear(doc=path.stem)
            if report.not_indexed:
                docs[path.stem] = dict(status="not indexed", reason=report.not_indexed, pages=report.pages, chunks=0, empty_pages=report.empty_pages)
                continue
            store.add(chunks)
            store.set_source(path.stem, sha, report.pages, report.chunks, report.empty_pages)
            docs[path.stem] = dict(status="indexed", pages=report.pages, chunks=report.chunks, words=report.words,
                                   empty_pages=report.empty_pages, flagged=report.flagged)
        if not isinstance(embedder, NoEmbedder):
            embedded = embed_missing(store, embedder)
        total = store.stats()["chunks"]
    finally:
        store.close()
    return dict(docs=docs, removed=removed, seconds=time.time() - t0, bytes=out.stat().st_size, chunks=total, embedded=embedded)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--src", type=Path, default=DEFAULT_SRC)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--rebuild", action="store_true", help="delete the index first")
    ap.add_argument("--embed", choices=["none", "local", "gemini"], default="none",
                    help="also store vectors. local needs the rag extra and the model files (INVOICE_DESK_EMBED_MODEL_DIR); "
                         "gemini reads the key from the GEMINI_API_KEY environment variable, never stores or prints it, and sends the guidance text to Google")
    a = ap.parse_args()
    try:
        embedder = build_embedder({"none": "off"}.get(a.embed, a.embed), key=os.environ.get("GEMINI_API_KEY"))
        if isinstance(embedder, LocalOnnxEmbedder) and embedder.available():
            print(embedder.available())
            return 2
        result = build(a.src, a.out, a.rebuild, embedder)
    except (IndexMismatch, EmbedderUnavailable) as exc:
        print(exc)
        return 2
    for doc, info in result["docs"].items():
        line = f"{info['status']:>12}  {doc}: {info['pages']} pages, {info['chunks']} chunks"
        if info.get("empty_pages"):
            line += f", pages without text: {info['empty_pages']}"
        if info.get("flagged"):
            line += f", {info['flagged']} chunk(s) read like an instruction to an AI (kept, treated as data)"
        if info.get("reason"):
            line += f"  NOT INDEXED: {info['reason']}"
        print(line)
    for doc in result["removed"]:
        print(f"{'removed':>12}  {doc}")
    extra = f", {result['embedded']} vectors from {embedder.id}" if result["embedded"] else ""
    print(f"{result['chunks']} chunks in {a.out} ({result['bytes'] / 1024:.0f} KiB){extra}, {result['seconds']:.1f} s")
    return 1 if any(i["status"] == "not indexed" for i in result["docs"].values()) else 0


if __name__ == "__main__":
    sys.exit(main())
