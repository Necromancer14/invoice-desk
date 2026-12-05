"""Hands-on demo of step 1b: invoices pause at human_review and are resumed later, even from a new terminal.

Two files, both gitignored:
  data/graph-demo.sqlite           the desk database (runs, audit log, proposals)
  data/graph-checkpoints.sqlite    the LangGraph checkpoints (set INVOICE_DESK_GRAPH_DB to use another file)

Commands (from the repo root, needs the graph extra: py -m pip install -e ".[graph]"):
  py tools/graph_demo.py load [--limit N]        send the sample invoices through the graph
  py tools/graph_demo.py pending                 list paused runs, their failed checks and the copilot's suggestion
  py tools/graph_demo.py show <id>               print the interrupt payload of one paused run
  py tools/graph_demo.py resume <id> approve|reject [--note TEXT] [--actor NAME] [--edit field=value ...]
  py tools/graph_demo.py stream <sample>         one sample through a fresh in-memory graph, step by step (stream_mode="updates")
  py tools/graph_demo.py extract <sample> [--stack raw|langchain] [--model NAME]
                                                 one sample through one extractor only, against the answer key
                                                 (reads GEMINI_API_KEY from the environment; the key is never printed)
  py tools/graph_demo.py copilot <sample> [--stack raw|langchain] [--model NAME] [--no-history]
                                                 the AI copilot on one sample in review: each tool call, the guard's
                                                 drops, the proposal, tokens and latency (GEMINI_API_KEY, never printed)
  py tools/graph_demo.py reset                  delete both files and start again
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
from invoice_desk.evaluation import SAMPLES, _same, load_answers, scored_fields  # noqa: E402
from invoice_desk.extractors import guess_type  # noqa: E402
from invoice_desk.providers import build_extractor  # noqa: E402
from invoice_desk.schema import SCALARS  # noqa: E402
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


def _short(v, width: int = 60) -> str:
    """A value on one short line: long text and big structures are cut or summarised."""
    if isinstance(v, list):
        return f"[{len(v)} item{'s' if len(v) != 1 else ''}]"
    if isinstance(v, dict):
        return "{" + ", ".join(list(v)[:4]) + (", ..." if len(v) > 4 else "") + "}"
    text = str(v).replace("\n", " ")
    return text if len(text) <= width else text[: width - 3] + "..."


def _sample(sample: str) -> tuple[str, Path]:
    """A sample file name (the extension may be left off) to its name and path; exits when there is no such sample."""
    name = sample if "." in sample else next(
        (it["file"] for it in load_answers()["invoices"] if it["file"].rsplit(".", 1)[0] == sample), sample)
    path = SAMPLES / name
    if not path.is_file():
        sys.exit(f"no sample named {sample!r} in {SAMPLES}")
    return name, path


def cmd_stream(args) -> None:
    """One sample through a fresh graph (in-memory desk, in-memory checkpointer: your demo files are not touched),
    printing each step as it happens: the node and the keys it changed."""
    from langgraph.checkpoint.memory import InMemorySaver
    from invoice_desk.graph.runner import thread
    name, path = _sample(args.sample)
    desk = Desk(":memory:", today=date.fromisoformat(load_answers()["as_of"]), sync=True, seed_vendors=True)
    graph = build_graph(desk, InMemorySaver())
    rid = desk.submit(name, path.read_bytes(), guess_type(name, None), "graph-demo", mode="rules", defer=True)
    trace = desk.start_run(rid)
    first = dict(run_id=rid, filename=name, mode="rules", trace=trace)
    print(f"{name}  (run {rid})")
    for n, update in enumerate(graph.stream(first, thread(rid), stream_mode="updates"), 1):
        for node, changed in update.items():
            if node == "__interrupt__":
                print(f"{n:>2}. PAUSED at human_review, waiting for a person")
                continue
            keys = ", ".join(f"{k}={_short(v)}" for k, v in (changed or {}).items() if k != "trace")
            print(f"{n:>2}. {node:<13} {keys}")
    print(f"stored status: {desk.get_run(rid)['status']}")


SHOWN = SCALARS + ["invoice_type", "iban", "po_number"]


def cmd_extract(args) -> None:
    """One sample through one extractor only (no rules, no graph, nothing stored): the fields read, which ones differ
    from the answer key, tokens and latency. The key comes from GEMINI_API_KEY and is never printed."""
    key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not key:
        sys.exit("set GEMINI_API_KEY first, in PowerShell:  $env:GEMINI_API_KEY = '<your key>'")
    name, path = _sample(args.sample)
    item = next((it for it in load_answers()["invoices"] if it["file"] == name), None)
    llm = {"provider": "gemini", "key": key, "model": args.model or ""}
    try:
        ext = build_extractor(llm, stack=args.stack)
        got = ext.extract(path.read_bytes(), guess_type(name, None), name)
    except Exception as exc:       # a readable one-line reason; the message is scrubbed in case a library quoted the key
        sys.exit(f"{name} via {args.stack} failed: {str(exc).replace(key, '[key]')}")
    truth = (item or {}).get("truth") or {}
    alt = (item or {}).get("alt_names")
    scored = scored_fields(truth)
    wrong = [k for k in scored if item and not _same(k, truth.get(k), got.fields.get(k), alt)]
    print(f"{name}  via {args.stack} ({got.extractor}, model {got.model})")
    for k in SHOWN:
        mark = "   <-- differs" if k in wrong else ""
        print(f"  {k:<15} {_short(got.fields.get(k), 70)}{mark}")
    lines = got.fields.get("line_items") or []
    expected = len(truth.get("line_items") or [])
    print(f"  {'line_items':<15} {len(lines)} read" + (f", {expected} in the answer key" if item else "") +
          ("   <-- differs" if item and len(lines) != expected else ""))
    if not item:
        print("\nNo answer key for this file, so nothing to compare.")
    elif wrong:
        print(f"\nDiffers from the answer key ({len(wrong)} of {len(scored)} fields):")
        for k in wrong:
            print(f"  {k:<15} read {_short(got.fields.get(k), 50)!r}   expected {_short(truth.get(k), 50)!r}")
    else:
        print(f"\nAll {len(scored)} scored fields match the answer key.")
    if got.notes:
        print("Model notes: " + "; ".join(_short(n, 80) for n in got.notes[:5]))
    print(f"confidence {got.confidence}   tokens in {got.tokens_in}, out {got.tokens_out}   latency {got.latency_ms} ms")


def _item_text(it: dict) -> str:
    """A reason or context item: Gemini writes en/ar; the rule-based fallback gives a code."""
    return it.get("en") or it.get("code") or json.dumps(it, ensure_ascii=False)


def cmd_copilot(args) -> None:
    """One sample through the AI copilot with one stack (raw loop or LangChain subgraph), on a fresh in-memory desk.
    The samples before it in the answer key are loaded first with the built-in reader (free, no AI), so vendor
    history and duplicates look as they do in the evaluation. The key comes from GEMINI_API_KEY and is never printed."""
    import time
    from invoice_desk.agent import audit_text, investigate
    key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not key:
        sys.exit("set GEMINI_API_KEY first, in PowerShell:  $env:GEMINI_API_KEY = '<your key>'")
    name, path = _sample(args.sample)
    answers = load_answers()
    desk = Desk(":memory:", today=date.fromisoformat(answers["as_of"]), sync=True, seed_vendors=True)
    own_id = name.rsplit(".", 1)[0]
    earlier = [] if args.no_history else [it for it in answers["invoices"] if it["id"] < own_id]
    for it in earlier:
        desk.submit(it["file"], (SAMPLES / it["file"]).read_bytes(), guess_type(it["file"], None), "graph-demo", mode="rules")
    rid = desk.submit(name, path.read_bytes(), guess_type(name, None), "graph-demo", mode="rules")
    run = desk.get_run(rid)
    if run["status"] != "needs_review":
        sys.exit(f"{name} is {run['status']} with the built-in reader; the copilot only looks at invoices waiting for "
                 "review. Try inv-083 (changed IBAN), inv-006 (QR disagrees) or inv-042 (date in the future).")
    failed = [x["name"] for x in run["results"] if x["status"] == "fail" and x["severity"] != "info"]
    print(f"{name}  run {rid}  ({len(earlier)} earlier samples loaded as history)")
    print(f"failed checks: {'; '.join(failed) or '-'}")
    print(f"copilot stack: {args.stack}\n")
    llm = {"provider": "gemini", "key": key, "model": args.model or ""}
    t0 = time.time()
    try:
        p = investigate(desk, rid, "graph-demo", "ai", llm, stack=args.stack)
    except DeskError as exc:      # a readable one-line reason; scrubbed in case a library quoted the key
        sys.exit(f"the copilot failed: {str(exc).replace(key, '[key]')}")
    ms = int((time.time() - t0) * 1000)
    for s in p["steps"]:
        if s["tool"] == "guard":
            r = s["result"]
            print(f"  guard  dropped a {r.get('what', 'reason')}: {_short(r.get('text', ''), 70)!r}")
            print(f"         why: {r.get('why', '')}")
        else:
            print(f"  {s['n']:>2}. {_short(audit_text(s['tool'], s['args'], s['result']), 110)}" + ("" if s["ok"] else "   (error)"))
    print(f"\nproposal: {p['recommendation'].upper()}" + ("" if p["finished"] else "   (unfinished: step limit or no answer)"))
    summary = p.get("summary") or {}
    print(f"  en: {summary.get('en', '')}")
    print(f"  ar: {summary.get('ar', '')}")
    for label in ("reasons", "context"):
        for it in p.get(label) or []:
            print(f"  {label[:-1] if label == 'reasons' else 'context'} [{it.get('source', '-')}]"
                  f"{' check=' + it['check'] if it.get('check') else ''}: {_short(_item_text(it), 90)}")
    tool_calls = sum(s["tool"] != "guard" for s in p["steps"])
    print(f"\nmodel {p.get('model') or '-'}   tool calls {tool_calls}   tokens in {p['tokens_in']}, out {p['tokens_out']}   "
          f"latency {ms} ms")
    print(f"status of the run: {desk.get_run(rid)['status']} (the copilot only suggests)")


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
    p = sub.add_parser("stream", help="run one sample through a fresh graph and print each step")
    p.add_argument("sample", help="a sample file name, e.g. inv-001.png (the extension may be left off)")
    p = sub.add_parser("extract", help="read one sample with one extractor (needs GEMINI_API_KEY) and compare with the answer key")
    p.add_argument("sample", help="a sample file name, e.g. inv-001.png (the extension may be left off)")
    p.add_argument("--stack", choices=["raw", "langchain"], default="raw", help="which extractor (default raw)")
    p.add_argument("--model", default="", help="Gemini model name; the provider default when omitted")
    p = sub.add_parser("copilot", help="run the AI copilot on one sample in review (needs GEMINI_API_KEY)")
    p.add_argument("sample", help="a sample in review with the built-in reader, e.g. inv-083 (the extension may be left off)")
    p.add_argument("--stack", choices=["raw", "langchain"], default="raw", help="which copilot (default raw)")
    p.add_argument("--model", default="", help="Gemini model name; the provider default when omitted")
    p.add_argument("--no-history", action="store_true", help="do not load the earlier samples first (faster, no vendor history)")
    sub.add_parser("reset", help="delete the demo database and the checkpoint file")
    args = ap.parse_args(argv)
    dict(load=cmd_load, pending=cmd_pending, show=cmd_show, resume=cmd_resume, stream=cmd_stream,
         extract=cmd_extract, copilot=cmd_copilot, reset=cmd_reset)[args.cmd](args)


if __name__ == "__main__":
    main()
