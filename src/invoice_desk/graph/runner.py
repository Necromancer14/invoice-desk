"""Runs stored invoices through the review graph: start, pause at human_review, resume later, list what is waiting.

One LangGraph thread per invoice, thread_id "run-<id>". The checkpointer keeps every step of the thread, so a paused run
can be resumed by another process after a restart.
"""
from __future__ import annotations

from langgraph.types import Command

from ..desk import Desk, DeskError, review_edits
from .build import build_graph, open_checkpointer


class NotPaused(DeskError):
    """resume() was called for a run that is not waiting at human_review."""

    def __init__(self, message: str):
        super().__init__(message, 409)


def thread(rid: int) -> dict:
    """The run config for invoice rid: one thread per invoice."""
    return {"configurable": {"thread_id": f"run-{rid}"}}


def _graph(desk: Desk, graph, llm: dict | None = None):
    if graph is None:
        graph = build_graph(desk, open_checkpointer(), llm)
    if graph.checkpointer is None:
        raise ValueError("start, resume and pending need a graph built with a checkpointer")
    return graph


def is_paused(snap) -> bool:
    """A thread is paused when it has a next node to run and an interrupt waiting for an answer."""
    return bool(snap.next) and bool(snap.interrupts)


def _outcome(desk: Desk, rid: int, snap) -> dict:
    if is_paused(snap):
        return dict(run_id=rid, status="paused", payload=snap.interrupts[0].value)
    row = desk.db.one("SELECT status FROM runs WHERE id=?", (rid,))
    return dict(run_id=rid, status=row["status"] if row else None)


def start(desk: Desk, rid: int, graph=None, llm: dict | None = None) -> dict:
    """Run invoice rid until the graph ends or pauses.

    Returns {run_id, status: "paused", payload} at human_review, else {run_id, status} with the stored status
    (approved, rejected, or failed with an error). Calling it again is safe: a paused run returns its pause, a finished
    one its status, and a thread that stopped part way (the process died) carries on from its last checkpoint.
    """
    graph = _graph(desk, graph, llm)
    cfg = thread(rid)
    snap = graph.get_state(cfg)
    row = desk.db.one("SELECT status, mode, filename FROM runs WHERE id=?", (rid,))
    if not row:
        raise DeskError("run not found", 404)
    if snap.values and row["status"] == "queued":       # a thread for a run this database never started
        raise DeskError(f"thread run-{rid} belongs to an older database (run {rid} was never started here); "
                        "use a fresh checkpoint file", 409)
    if snap.values and (is_paused(snap) or not snap.next):
        return _outcome(desk, rid, snap)                 # already paused or already finished
    if snap.values:                                      # stopped part way: carry on from the last checkpoint
        inp, trace = None, snap.values.get("trace") or []
    else:
        trace = desk.start_run(rid)
        inp = dict(run_id=rid, filename=row["filename"], mode=row["mode"], trace=trace)
    try:
        graph.invoke(inp, cfg)
    except Exception as exc:
        desk.fail_run(rid, list(graph.get_state(cfg).values.get("trace") or trace), exc)
        return dict(run_id=rid, status="failed", error=str(exc))
    return _outcome(desk, rid, graph.get_state(cfg))


def resume(desk: Desk, rid: int, decision: str, edits: dict | None = None, note: str = "", actor: str = "reviewer",
           graph=None) -> dict:
    """Give the paused run a person's decision and finish it. The answer is checked before the graph is touched, so a
    bad answer (a rejection without a note, an unknown field) leaves the run paused. Finishing goes through Desk.review,
    with actor as the audit actor. Raises NotPaused when the run is not waiting at human_review."""
    graph = _graph(desk, graph)
    cfg = thread(rid)
    snap = graph.get_state(cfg)
    if not is_paused(snap):
        why = ("it has already finished" if not snap.next else "it stopped part way; run start again") if snap.values \
            else "it was never started through the graph"
        raise NotPaused(f"run {rid} is not paused at human_review: {why}")
    row = desk.db.one("SELECT status FROM runs WHERE id=?", (rid,))
    if not row or row["status"] != "needs_review":
        raise NotPaused(f"run {rid} is {row['status'] if row else 'missing'} in the desk database, so it is not waiting for review")
    if not (actor or "").strip():
        raise DeskError("say who made the decision (actor)")
    review_edits(snap.values["fields"], decision, edits, note)       # raises DeskError, as Desk.review would
    graph.invoke(Command(resume=dict(decision=decision, edits=edits or {}, note=note or "", actor=actor.strip())), cfg)
    return _outcome(desk, rid, graph.get_state(cfg))


def pending(desk: Desk, graph=None) -> list[dict]:
    """Runs paused at human_review, read from the checkpointer: every thread, then get_state, state.next and the
    interrupt payload. Threads whose run is no longer needs_review in the desk database (decided elsewhere, or from an
    older database) are left out."""
    graph = _graph(desk, graph)
    threads: list[str] = []
    for item in graph.checkpointer.list(None):
        tid = item.config["configurable"]["thread_id"]
        if tid not in threads:
            threads.append(tid)
    out = []
    for tid in threads:
        if not tid.startswith("run-") or not tid[4:].isdigit():
            continue
        snap = graph.get_state({"configurable": {"thread_id": tid}})
        if not is_paused(snap):
            continue
        rid = int(tid[4:])
        row = desk.db.one("SELECT status FROM runs WHERE id=?", (rid,))
        if not row or row["status"] != "needs_review":
            continue
        out.append(dict(run_id=rid, next=list(snap.next), payload=snap.interrupts[0].value))
    return sorted(out, key=lambda x: x["run_id"])


def run_graph(desk: Desk, rid: int, llm: dict | None = None, graph=None) -> dict | None:
    """Step 1a: process invoice rid through a graph without a checkpointer, so nothing pauses. Returns the final state,
    or None when there is no such run. The finalize node stores the outcome; on any error the run is stored as failed."""
    trace = desk.start_run(rid)
    if trace is None:
        return None
    row = desk.db.one("SELECT mode, filename FROM runs WHERE id=?", (rid,))
    graph = graph or build_graph(desk, None, llm)
    first = dict(run_id=rid, filename=row["filename"], mode=row["mode"], trace=trace)
    state: dict = dict(first)
    try:
        for state in graph.stream(first, stream_mode="values"):
            pass                                    # each value is the whole state after a step; keep the last one
    except Exception as exc:
        desk.fail_run(rid, state.get("trace", trace), exc)
    return state
