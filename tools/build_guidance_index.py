"""Builds the guidance index (BM25, no embeddings) from the PDFs in data/guidance_src/ into data/guidance/index.sqlite.

    py tools/build_guidance_index.py             add new or changed PDFs, drop removed ones, skip unchanged ones (by sha256)
    py tools/build_guidance_index.py --rebuild   start from an empty index

Both folders are git-ignored: the PDFs are never committed. A PDF that cannot be indexed (no text layer, text in reverse
order, not a PDF) is listed with the reason and left out; pages without text are listed too. Nothing is sent anywhere.
"""
import argparse
import hashlib
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from invoice_desk.guidance.ingest import ingest_pdf  # noqa: E402
from invoice_desk.guidance.store import IndexMismatch, SqliteStore  # noqa: E402

DEFAULT_SRC = ROOT / "data" / "guidance_src"
DEFAULT_OUT = ROOT / "data" / "guidance" / "index.sqlite"


def build(src: Path = DEFAULT_SRC, out: Path = DEFAULT_OUT, rebuild: bool = False) -> dict:
    """Index every PDF in src. Returns {"docs": {doc: report fields}, "removed": [...], "seconds": float, "bytes": int, "chunks": int}."""
    t0 = time.time()
    if rebuild and out.exists():
        out.unlink()
    store = SqliteStore(out)                      # raises IndexMismatch for an index built by another version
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
        total = store.stats()["chunks"]
    finally:
        store.close()
    return dict(docs=docs, removed=removed, seconds=time.time() - t0, bytes=out.stat().st_size, chunks=total)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--src", type=Path, default=DEFAULT_SRC)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--rebuild", action="store_true", help="delete the index first")
    a = ap.parse_args()
    try:
        result = build(a.src, a.out, a.rebuild)
    except IndexMismatch as exc:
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
    print(f"{result['chunks']} chunks in {a.out} ({result['bytes'] / 1024:.0f} KiB), {result['seconds']:.1f} s")
    return 1 if any(i["status"] == "not indexed" for i in result["docs"].values()) else 0


if __name__ == "__main__":
    sys.exit(main())
