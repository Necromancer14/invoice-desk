"""Hands-on demo of step 1b: invoices pause at human_review and are resumed later, even from a new terminal.

Two files, both gitignored:
  data/graph-demo.sqlite           the desk database (runs, audit log, proposals)
  data/graph-checkpoints.sqlite    the LangGraph checkpoints (set INVOICE_DESK_GRAPH_DB to use another file)

Commands (from the repo root, needs the graph extra: py -m pip install -e ".[graph]"):
  py tools/graph_demo.py load [--limit N]        send the sample invoices through the graph
  py tools/graph_demo.py pending                 list paused runs, their failed checks and the copilot's suggestion
  py tools/graph_demo.py show <id>               print the interrupt payload of one paused run
  py tools/graph_demo.py resume <id> approve|reject [--note TEXT] [--actor NAME] [--edit field=value ...]
  py tools/graph_demo.py reset                   delete both files and start again
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from contextlib import contextmanager
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("INVOICE_DESK_AUTOCREATE", "0")

from invoice_desk.desk import Desk, DeskError  # noqa: E402
from invoice_desk.evaluation import SAMPLES, load_answers  # noqa: E402
from invoice_desk.extractors import guess_type  # noqa: E402
from invoice_desk.graph.build import build_graph, checkpoint_path, open_checkpointer  # noqa: E402
from invoice_desk.graph.runner import pending, resume, start  # noqa: E402

DEMO_DB = ROOT / "data" / "graph-demo.sqlite"


@contextmanager
def open_desk():
    """The demo desk (same 'today' and vendor master as the evaluation, so the samples get their intended results)
    and a graph with the SQLite checkpointer. Both connections are closed at the end, so the files are free again."""
    desk = Desk(str(DEMO_DB), today=date.fromisoformat(load_answers()["as_of"]), sync=True, seed_vendors=True)
    saver = open_checkpointer()
    try:
        yield desk, build_graph(desk, saver)
    finally:
        saver.conn.close()
        desk.db.conn.close()


def cmd_load(args) -> None:
    with open_desk() as (desk, graph):
        _load(desk, graph, args)


def _load(desk, graph, args) -> None:
    items = load_answers()["invoices"][: args.limit]
    counts: Counter = Counter()
    for it in items:
        blob = (SAMPLES / it["file"]).read_bytes()
        rid = desk.submit(it["file"], blob, guess_type(it["file"], None), "graph-demo", mode="rules", defer=True)
        out = start(desk, rid, graph)
        counts[out["status"]] += 1
        print(f"  run {rid:>3}  {it['file']:<34} {out['status']}")
    print("\n" + ", ".join(f"{n} {s}" for s, n in sorted(counts.items())))
    print("Next: py tools/graph_demo.py pending")


def cmd_pending(args) -> None:
    with open_desk() as (desk, graph):
        rows = pending(desk, graph)
    if not rows:
        print("No paused runs.")
        return
    for r in rows:
        p = r["payload"]
        checks = [c["name"] for c in p["failed_checks"] if c["severity"] != "info"] or ["(none: auto-approve is off or nothing failed)"]
        prop = p["proposal"]
        said = f"{prop['recommendation']}: {(prop.get('summary') or {}).get('en', '')}" if prop else "no copilot (sent straight to a person)"
        print(f"run {r['run_id']:>3}  {p['filename']}")
        print(f"         failed : {'; '.join(checks)}")
        print(f"         copilot: {said}")
    print(f"\n{len(rows)} paused at {', '.join(sorted({n for r in rows for n in r['next']}))}. "
          "Next: py tools/graph_demo.py show <id>, or resume <id> approve|reject --note \"...\"")


def cmd_show(args) -> None:
    with open_desk() as (desk, graph):
        row = next((r for r in pending(desk, graph) if r["run_id"] == args.id), None)
    if not row:
        sys.exit(f"run {args.id} is not paused")
    print(json.dumps(row["payload"], ensure_ascii=False, indent=2))


def cmd_resume(args) -> None:
    edits = {}
    for e in args.edit or []:
        if "=" not in e:
            sys.exit(f"--edit takes field=value, got {e!r}")
        k, v = e.split("=", 1)
        edits[k.strip()] = v
    with open_desk() as (desk, graph):
        _resume(desk, graph, args, edits)


def _resume(desk, graph, args, edits) -> None:
    try:
        out = resume(desk, args.id, args.decision, edits or None, args.note or "", args.actor, graph=graph)
    except DeskError as exc:
        sys.exit(f"not resumed: {exc}")
    run = desk.get_run(args.id)
    print(f"run {args.id}: {out['status']} by {run['decision_by']}" + (f" (edited: {', '.join(edits)})" if edits else ""))
    last = [a for a in desk.audit_log(20) if a["target"] == str(args.id)][0]
    print(f"audit: {last['ts']}  {last['actor']}  {last['action']}  {last['detail']}")


def cmd_reset(args) -> None:
    for base in (DEMO_DB, checkpoint_path()):
        for p in (base, Path(f"{base}-wal"), Path(f"{base}-shm")):
            if p.exists():
                p.unlink()
                print(f"deleted {p}")


def main(argv=None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # Arabic names in a Windows console
    ap = argparse.ArgumentParser(description="Pause invoices at human_review and resume them later.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("load", help="send the sample invoices through the graph")
    p.add_argument("--limit", type=int, default=None, help="only the first N samples")
    sub.add_parser("pending", help="list paused runs")
    p = sub.add_parser("show", help="print the payload of a paused run")
    p.add_argument("id", type=int)
    p = sub.add_parser("resume", help="give a paused run a decision")
    p.add_argument("id", type=int)
    p.add_argument("decision", choices=["approve", "reject"])
    p.add_argument("--note", default="", help="required for reject")
    p.add_argument("--actor", default="demo-reviewer", help="who decided; recorded in the audit log")
    p.add_argument("--edit", action="append", metavar="FIELD=VALUE", help="correct a field (repeatable)")
    sub.add_parser("reset", help="delete the demo database and the checkpoint file")
    args = ap.parse_args(argv)
    dict(load=cmd_load, pending=cmd_pending, show=cmd_show, resume=cmd_resume, reset=cmd_reset)[args.cmd](args)


if __name__ == "__main__":
    main()
