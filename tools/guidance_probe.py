"""Looks inside the guidance index (data/guidance/index.sqlite). Read-only; nothing is sent anywhere.

    py tools/guidance_probe.py flagged                  full text of every chunk that reads like an instruction to an AI
    py tools/guidance_probe.py grep WORD [WORD ...]     chunks whose indexed text contains any of the words (doc, page, snippet)
    py tools/guidance_probe.py show DOC PAGE            the full text of the chunks on one page
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from invoice_desk.guidance.normalize import normalize  # noqa: E402
from invoice_desk.guidance.store import IndexMismatch, SqliteStore  # noqa: E402

INDEX = ROOT / "data" / "guidance" / "index.sqlite"


def ask(a) -> int:
    """Each QUERY (quoted, one per argument): the top 3 passages the gate lets through, or the refusal. Local only."""
    from invoice_desk.guidance.embed import EmbedderUnavailable, build_embedder
    from invoice_desk.guidance.retrieve import Retriever, open_guidance

    emb = build_embedder("local" if a.mode == "hybrid" else "off")
    try:
        store = open_guidance(a.index, emb)
        r = Retriever(store, emb)
        for q in a.words:
            res = r.search(q, mode=a.mode, k=5)
            print(f"\n[{res.mode}] {q}  ->  {'ANSWERED' if res.answered else 'REFUSED'}" + (f"   ({res.note})" if res.note else ""))
            shown = res.passages[:3] if not a.raw else res.considered[:8]
            for p in shown:
                c = p.chunk
                words = " ".join(c.text_raw.split()[:20])
                where = f"{c.doc} p{c.page}" if c.page else f"{c.doc}/{c.section}"
                cos = f"{p.cosine:.3f}" if p.cosine is not None else "-"
                bm = f"{p.bm25:.2f}" if p.bm25 is not None else "-"
                print(f"  {p.rank}. {where} [{c.corpus}] bm25={bm} cos={cos} {'PASS' if p.passed else 'fail'} shared={p.shared[:4]}\n     {words}")
        return 0
    except (EmbedderUnavailable, IndexMismatch) as exc:
        print(exc)
        return 2


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("what", choices=["flagged", "grep", "show", "ask"])
    ap.add_argument("words", nargs="*")
    ap.add_argument("--index", type=Path, default=INDEX)
    ap.add_argument("--width", type=int, default=160)
    ap.add_argument("--mode", choices=["bm25", "hybrid"], default="bm25")
    ap.add_argument("--raw", action="store_true", help="ask: also show candidates that did not pass the gate")
    a = ap.parse_args()
    if a.what == "ask":
        return ask(a)
    from invoice_desk.guidance.retrieve import _index_meta
    store = SqliteStore(a.index, embedder=_index_meta(a.index).get("embedder", "none"))     # read whatever built the vectors
    try:
        chunks = list(store.iter_chunks("pdf"))
        if a.what == "flagged":
            for c in chunks:
                if c.flagged:
                    print(f"=== {c.doc}  page {c.page}-{c.page_end}  section: {c.section}  ({c.chunk_id})")
                    print(f"matched text: {c.flagged!r}")
                    print("--- full chunk text ---")
                    print(c.text_raw)
                    print()
            return 0
        if a.what == "show":                      # show DOC PAGE: the full text of every chunk that starts or ends on that page
            doc, page = a.words[0], int(a.words[1])
            for c in chunks:
                if c.doc == doc and c.page is not None and c.page <= page <= (c.page_end or c.page):
                    print(f"=== {c.doc} page {c.page}-{c.page_end} section: {c.section}\n{c.text_raw}\n")
            return 0
        wanted = {normalize(w) for w in a.words}
        for c in chunks:
            toks = set(c.text_norm.split())
            hit = sorted(w for w in wanted if w in toks)
            if not hit:
                continue
            raw = c.text_raw.replace("\n", " ")
            at = min((raw.lower().find(w) for w in hit if raw.lower().find(w) >= 0), default=0)
            print(f"{c.doc} p{c.page}  [{', '.join(hit)}]  ...{raw[max(0, at - a.width // 2): at + a.width // 2]}...")
        return 0
    finally:
        store.close()


if __name__ == "__main__":
    sys.exit(main())
