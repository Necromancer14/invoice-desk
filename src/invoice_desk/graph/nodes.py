"""The nodes of the review graph, and the routing function between them.

Plain functions: no langgraph import here. Each node takes the desk (and the AI settings, for extract) first, then the
state, and returns only the keys it changes. build.py binds the desk so the graph sees one-argument nodes.
"""
from __future__ import annotations

import time

from ..agent import investigate
from ..desk import Desk
from ..rules import run_rules
from .state import ReviewState

ROUTES = ("auto_approve", "auto_reject", "copilot", "human_review")


def _step(name: str, detail: str, ok: bool = True, desk: Desk | None = None) -> dict:
    at = desk._now() if desk else ""
    return dict(step=name, ms=0, ok=ok, detail=detail, at=at)


def route_for(results: list[dict], types: dict[str, str], auto_approve: bool = True) -> str:
    """Pick the next node from the rule results. Pure: no database, no clock.

    types maps a rule key to its rule type, because a result does not carry its type.
    1. a failed reject-severity rule             -> auto_reject
    2. a failed min_confidence rule              -> human_review (unreadable or low confidence: nothing for a copilot to check)
    3. any other failed review-severity rule     -> copilot, then human_review
    4. everything passes                         -> auto_approve, or human_review when auto-approve is switched off
    """
    failed = [x for x in results if x["status"] == "fail"]
    if any(x["severity"] == "reject" for x in failed):
        return "auto_reject"
    review = [x for x in failed if x["severity"] == "review"]
    if any(types.get(x["key"]) == "min_confidence" for x in review):
        return "human_review"
    if review:
        return "copilot"
    return "auto_approve" if auto_approve else "human_review"


def route(state: ReviewState) -> str:
    """The conditional edge after check: the check node already worked out the route, this reads it."""
    return state["route"]


def extract(desk: Desk, llm: dict | None, state: ReviewState) -> dict:
    """Read the invoice (extractor plus QR scan). The steps it took go to the trace."""
    steps: list = []
    fields, meta = desk.read_invoice(state["run_id"], llm, steps)
    return dict(fields=fields, extraction=meta, trace=steps)


def check(desk: Desk, state: ReviewState) -> dict:
    """Run the rules, then choose the route. The rule engine is ordinary code; this node only calls it."""
    t0 = time.time()
    results = run_rules(desk.rules(), state["fields"], desk._ctx(state["run_id"], state["extraction"]["confidence"]))
    types = {r["key"]: r["type"] for r in desk.rules()}
    where = route_for(results, types, desk.settings()["auto_approve"] != "false")
    fails = [x["name"] for x in results if x["status"] == "fail"]
    step = dict(step="validate", ms=int((time.time() - t0) * 1000), ok=True, at=desk._now(),
                detail=f"{len(results)} rules, {len(fails)} failed" + (f": {', '.join(fails)}" if fails else ""))
    return dict(results=results, route=where, trace=[step])


def copilot(desk: Desk, state: ReviewState) -> dict:
    """Investigate with the rule-based copilot and keep its proposal. It writes a proposal and nothing else: no status.

    The copilot reads the run from the database and refuses runs that are not waiting for review, so the run is stored
    first as needs_review (without the decision audit row; the runner writes the final one). This path always ends in
    human_review, so that is the status the run finishes with.
    """
    desk.save_outcome(state["run_id"], state["fields"], state["extraction"], state["results"], "needs_review",
                      state["trace"], audit=False)
    proposal = investigate(desk, state["run_id"], "graph", mode="rules")
    return dict(proposal=proposal, trace=[_step("copilot", f"proposed {proposal.get('recommendation', 'hold')}", desk=desk)])


def human_review(desk: Desk, state: ReviewState) -> dict:
    """Park the invoice for a person. In this step the graph stops here; the interrupt comes later."""
    switched_off = not any(x["status"] == "fail" and x["severity"] in ("review", "reject") for x in state["results"])
    text = "auto-approve is switched off, sent to review" if switched_off else "sent to human review"
    return dict(status="needs_review", trace=[_step("route", text, desk=desk)])


def auto_approve(desk: Desk, state: ReviewState) -> dict:
    return dict(status="approved", trace=[_step("route", "auto-approved", desk=desk)])


def auto_reject(desk: Desk, state: ReviewState) -> dict:
    return dict(status="rejected", trace=[_step("route", "rejected automatically", desk=desk)])


def finalize(desk: Desk, state: ReviewState) -> dict:
    """The one place every path ends. Checks that a status was set; the runner stores the outcome."""
    if state.get("status") not in ("approved", "rejected", "needs_review"):
        raise ValueError(f"the graph ended without a status: {state.get('status')!r}")
    return dict(trace=[_step("finalize", state["status"], desk=desk)])
