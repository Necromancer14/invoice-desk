"""The nodes of the review graph, and the routing function between them.

Plain functions: no langgraph import here. Each node takes the desk (and the AI settings for extract, or the interrupt
function for human_review) first, then the state, and returns only the keys it changes. build.py binds those first
arguments so the graph sees one-argument nodes.

Any node may run more than once for the same invoice: after a crash the graph carries on from the last checkpoint, which
is the start of the node that was running, and human_review runs again from its first line when it is resumed. So every
database write here is safe to repeat (see the docstring of each node).
"""
from __future__ import annotations

import time

from ..agent import copilot_stack, investigate
from ..desk import Desk, DeskError, review_edits
from ..rules import run_rules
from ..tracing import traced
from .state import ReviewState

ROUTES = ("auto_approve", "auto_reject", "copilot", "human_review")
GRAPH_ACTOR = "graph"                   # the actor the graph's own copilot runs as, in proposals and the audit log
DONE_BY_PERSON = ("approved_human", "rejected_human")


def _step(name: str, detail: str, ok: bool = True, desk: Desk | None = None) -> dict:
    at = desk._now() if desk else ""
    return dict(step=name, ms=0, ok=ok, detail=detail, at=at)


@traced("route_for", run_type="tool")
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
    """Read the invoice (extractor plus QR scan). The steps it took go to the trace. Writes nothing."""
    steps: list = []
    fields, meta = desk.read_invoice(state["run_id"], llm, steps)
    return dict(fields=fields, extraction=meta, trace=steps)


def check(desk: Desk, state: ReviewState) -> dict:
    """Run the rules, then choose the route. The rule engine is ordinary code; this node only calls it. Writes nothing."""
    t0 = time.time()
    results = run_rules(desk.rules(), state["fields"], desk._ctx(state["run_id"], state["extraction"]["confidence"]))
    types = {r["key"]: r["type"] for r in desk.rules()}
    where = route_for(results, types, desk.settings()["auto_approve"] != "false")
    fails = [x["name"] for x in results if x["status"] == "fail"]
    step = dict(step="validate", ms=int((time.time() - t0) * 1000), ok=True, at=desk._now(),
                detail=f"{len(results)} rules, {len(fails)} failed" + (f": {', '.join(fails)}" if fails else ""))
    return dict(results=results, route=where, trace=[step])


def graph_proposal(desk: Desk, rid: int) -> dict | None:
    """The proposal the graph's copilot already stored for this run, if any."""
    return next((p for p in desk.proposals(rid, 50) if p.get("requested_by") == GRAPH_ACTOR), None)


def ai_copilot(llm: dict | None, state: ReviewState) -> bool:
    """The AI copilot runs when the run is in AI mode and the request carried a Gemini key. Otherwise the rule-based
    one does, as before: a run read without AI does not spend the key on its copilot either."""
    from ..providers import PROVIDERS
    p = PROVIDERS.get((llm or {}).get("provider") or "") or {}
    return state.get("mode") == "ai" and p.get("kind") == "gemini" and bool(((llm or {}).get("key") or "").strip())


def copilot(desk: Desk, state: ReviewState, llm: dict | None = None, lc_model=None) -> dict:
    """Investigate and keep the proposal. It writes a proposal and nothing else: no status.

    Rule-based copilot, or Gemini when ai_copilot() says so: the raw loop or the LangChain subgraph, picked by
    INVOICE_DESK_COPILOT_STACK inside agent.investigate. llm (with the key) comes from build_graph's closure, never from
    the state. lc_model: a ready chat model for the LangChain stack (tests). If the AI copilot fails, the rule-based one
    runs instead and the trace says so, as the reader falls back when an AI call fails.

    The copilot reads the run from the database and refuses runs that are not waiting for review, so the run is stored
    first as needs_review (without the decision audit row; queue_review writes it).

    Safe to run twice: if a proposal from the graph is already stored, it is reused and nothing is written. For the
    rule-based copilot the provisional save, the proposal and its agent.* audit rows are one transaction, so a crash
    leaves all of them or none. The AI copilot is not held in one transaction, because the transaction holds the
    database lock and model calls take seconds; a crash part way leaves its agent.step audit rows (a true record of what
    it did) and no proposal, and the next run of this node investigates again.
    """
    rid = state["run_id"]
    proposal = graph_proposal(desk, rid)
    note = ""
    if proposal is None and ai_copilot(llm, state):
        desk.save_outcome(rid, state["fields"], state["extraction"], state["results"], "needs_review", state["trace"],
                          audit=False)
        try:
            proposal = investigate(desk, rid, GRAPH_ACTOR, mode="ai", llm=llm, lc_model=lc_model)
            note = f" (Gemini, {copilot_stack()} stack)"
        except DeskError as exc:
            note = f" (rule-based: the AI copilot failed: {str(exc)[:120]})"
    if proposal is None:
        with desk.db.transaction():
            desk.save_outcome(rid, state["fields"], state["extraction"], state["results"], "needs_review", state["trace"],
                              audit=False)
            proposal = investigate(desk, rid, GRAPH_ACTOR, mode="rules")
    return dict(proposal=proposal,
                trace=[_step("copilot", f"proposed {proposal.get('recommendation', 'hold')}{note}", desk=desk)])


def queue_review(desk: Desk, state: ReviewState) -> dict:
    """Store the run as needs_review, with its run.decision audit row, so it is in the review queue while the graph waits.

    This is a node of its own because human_review may not write anything before it pauses (see there). Safe to run
    twice: save_outcome writes the same row again and never a second run.decision row.
    """
    switched_off = not any(x["status"] == "fail" and x["severity"] in ("review", "reject") for x in state["results"])
    step = _step("route", "auto-approve is switched off, sent to review" if switched_off else "sent to human review", desk=desk)
    desk.save_outcome(state["run_id"], state["fields"], state["extraction"], state["results"], "needs_review",
                      state["trace"] + [step])
    return dict(status="needs_review", trace=[step])


def review_payload(state: ReviewState) -> dict:
    """What a reviewer needs to decide, built from the state only. The AI key is never in the state, so it cannot be here."""
    p = state.get("proposal")
    return dict(
        run_id=state["run_id"], filename=state.get("filename"), route=state.get("route"),
        fields=state["fields"], confidence=(state.get("extraction") or {}).get("confidence"),
        failed_checks=[dict(key=x["key"], name=x["name"], severity=x["severity"], detail=x.get("detail", ""))
                       for x in state["results"] if x["status"] == "fail"],
        proposal=None if not p else dict(id=p.get("id"), recommendation=p.get("recommendation"), summary=p.get("summary"),
                                         reasons=p.get("reasons") or [], finished=p.get("finished", True)),
    )


def human_review(desk: Desk, ask, state: ReviewState) -> dict:
    """Pause until a person decides, then check their answer.

    ask is langgraph's interrupt() when the graph has a checkpointer, and None without one (run_graph, step 1a), in which
    case the run simply stays needs_review.

    IMPORTANT: nothing with a side effect may come before ask(). When the graph is resumed, LangGraph does not continue
    from the line where interrupt() was called: it runs this whole function again from its first line, and this time
    interrupt() returns the resume value instead of pausing. Anything above that call therefore runs once when the graph
    pauses and again on every resume. Building the payload from the state is harmless to repeat; a database write, an
    audit row or an e-mail would happen twice. That is why queue_review, a separate node before this one, stores the run.
    """
    if ask is None:
        return dict(status="needs_review")
    payload = review_payload(state)                  # pure: reads the state only
    answer = ask(payload) or {}                      # pauses here; on resume, returns {decision, edits, note, actor}
    # ---- below this line runs only once a person has answered
    decision, edits, note = answer.get("decision"), answer.get("edits") or {}, answer.get("note") or ""
    actor = (answer.get("actor") or "").strip()
    if not actor:
        raise DeskError("say who made the decision (actor)")
    final, changed = review_edits(state["fields"], decision, edits, note)   # the same checks as Desk.review
    results = state["results"]
    if edits:                                        # the rules again on the corrected fields, for the record
        results = desk.recheck(state["run_id"], final, changed, state["extraction"]["confidence"])
    human = dict(decision=decision, edits=edits, changed=changed, note=note, actor=actor)
    detail = f"{actor} chose {decision}" + (f", corrected {', '.join(changed)}" if changed else "")
    return dict(human=human, results=results, status="approved_human" if decision == "approve" else "rejected_human",
                trace=[_step("human review", detail, desk=desk)])


def auto_approve(desk: Desk, state: ReviewState) -> dict:
    return dict(status="approved", trace=[_step("route", "auto-approved", desk=desk)])


def auto_reject(desk: Desk, state: ReviewState) -> dict:
    return dict(status="rejected", trace=[_step("route", "rejected automatically", desk=desk)])


def finalize(desk: Desk, state: ReviewState) -> dict:
    """The one place every path ends, and where the outcome is stored.

    After a person decided, it goes through Desk.review, the same path as the portal's review button, so the reviewer is
    the audit actor. Otherwise save_outcome. Safe to run twice: a run that already carries a person's decision is left
    alone, and save_outcome never writes a second run.decision row.
    """
    status = state.get("status")
    if status not in ("approved", "rejected", "needs_review", *DONE_BY_PERSON):
        raise ValueError(f"the graph ended without a status: {status!r}")
    rid = state["run_id"]
    step = _step("finalize", status, desk=desk)
    human = state.get("human")
    if human:
        row = desk.db.one("SELECT status FROM runs WHERE id=?", (rid,))
        stored = row["status"] if row else None
        if stored == "needs_review":
            desk.review(rid, human["decision"], human["actor"], human["edits"], human["note"])
        elif stored not in DONE_BY_PERSON:           # already stored by an earlier run of this node: nothing to do
            raise DeskError(f"run {rid} is {stored}, it cannot take the reviewer's decision", 409)
    else:
        desk.save_outcome(rid, state["fields"], state["extraction"], state["results"], status, state["trace"] + [step])
    return dict(trace=[step])
