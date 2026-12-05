"""Runs one stored invoice through the review graph and saves the outcome the same way Desk.process does."""
from __future__ import annotations

from ..desk import Desk
from .build import build_graph


def run_graph(desk: Desk, rid: int, llm: dict | None = None, graph=None) -> dict | None:
    """Process invoice rid through the graph. Returns the final state, or None when there is no such run.

    Mirrors Desk.process: mark the run as processing, do the work, store the outcome with save_outcome, and on any
    error store a failed run with fail_run.
    """
    trace = desk.start_run(rid)
    if trace is None:
        return None
    mode = desk.db.one("SELECT mode FROM runs WHERE id=?", (rid,))["mode"]
    graph = graph or build_graph(desk, llm)
    state: dict = dict(run_id=rid, mode=mode, trace=trace)
    try:
        for state in graph.stream(dict(run_id=rid, mode=mode, trace=trace), stream_mode="values"):
            pass                                    # each value is the whole state after a step; keep the last one
        desk.save_outcome(rid, state["fields"], state["extraction"], state["results"], state["status"], state["trace"])
    except Exception as exc:
        desk.fail_run(rid, state.get("trace", trace), exc)
    return state
