"""The review flow as a LangGraph graph: routing, parity with Desk.process, and the copilot's limits."""
from __future__ import annotations

import pytest

pytest.importorskip("langgraph")

from invoice_desk.desk import Desk  # noqa: E402
from invoice_desk.evaluation import SAMPLES, _desk, load_answers  # noqa: E402
from invoice_desk.extractors import guess_type  # noqa: E402
from invoice_desk.graph import nodes  # noqa: E402
from invoice_desk.graph.build import build_graph, write_mermaid  # noqa: E402
from invoice_desk.graph.runner import run_graph  # noqa: E402
from invoice_desk.graph.state import ReviewState  # noqa: E402

from conftest import GOOD, TODAY  # noqa: E402


def res(key: str, severity: str, status: str = "fail") -> dict:
    return dict(key=key, name=key, severity=severity, status=status, detail="")


TYPES = {"vat": "vat_rate", "conf": "min_confidence", "date": "date_order", "info": "qr_present", "ok": "totals"}


# ------------------------------------------------------------------------------------------------ routing, pure
@pytest.mark.parametrize("results, auto, expected", [
    ([res("ok", "reject", "pass")], True, "auto_approve"),
    ([res("ok", "reject", "pass")], False, "human_review"),               # auto-approve switched off
    ([res("info", "info")], True, "auto_approve"),                         # an info rule failing does not block
    ([res("vat", "reject")], True, "auto_reject"),
    ([res("vat", "reject"), res("date", "review")], True, "auto_reject"),  # reject beats review
    ([res("vat", "reject"), res("conf", "review")], True, "auto_reject"),
    ([res("conf", "review")], True, "human_review"),                       # low confidence: straight to a person
    ([res("conf", "review"), res("date", "review")], True, "human_review"),
    ([res("date", "review")], True, "copilot"),
    ([res("date", "review"), res("info", "info")], True, "copilot"),
])
def test_route_for(results, auto, expected):
    assert nodes.route_for(results, TYPES, auto) == expected


def test_route_reads_the_state():
    assert nodes.route({"route": "copilot"}) == "copilot"


# ------------------------------------------------------------------------------------------- routing, end to end
def run_text(desk: Desk, text: str) -> dict:
    rid = desk.submit("inv.txt", text.encode(), "text/plain", "tester", mode="rules", defer=True)
    state = run_graph(desk, rid)
    return dict(rid=rid, state=state, run=desk.get_run(rid))


def test_good_invoice_is_auto_approved(desk):
    out = run_text(desk, GOOD)
    assert out["state"]["route"] == "auto_approve"
    assert out["run"]["status"] == "approved"
    assert out["state"].get("proposal") is None


def test_auto_approve_switched_off_goes_to_a_person(desk):
    desk.update_settings({"auto_approve": "false"}, "tester")
    out = run_text(desk, GOOD)
    assert out["state"]["route"] == "human_review"
    assert out["run"]["status"] == "needs_review"
    assert any("switched off" in s["detail"] for s in out["run"]["trace"])


def test_wrong_vat_is_rejected(desk):
    out = run_text(desk, GOOD.replace("VAT (15%): 150.00", "VAT (15%): 100.00"))
    assert out["state"]["route"] == "auto_reject"
    assert out["run"]["status"] == "rejected"


def test_review_failure_goes_through_the_copilot(desk):
    out = run_text(desk, GOOD.replace("Due Date: 2026-11-01", "Due Date: 2026-09-01"))
    assert out["state"]["route"] == "copilot"
    assert out["run"]["status"] == "needs_review"
    assert out["state"]["proposal"]["recommendation"] in ("approve", "reject", "hold")
    assert desk.proposals(out["rid"])


def test_unreadable_invoice_skips_the_copilot(desk):
    out = run_text(desk, "hello")
    assert out["state"]["route"] == "human_review"
    assert out["run"]["status"] == "needs_review"
    assert out["state"].get("proposal") is None
    assert not desk.proposals(out["rid"])


def test_one_decision_audit_row_per_run(desk):
    out = run_text(desk, GOOD.replace("Due Date: 2026-11-01", "Due Date: 2026-09-01"))   # the copilot path stores twice
    rows = [a for a in desk.audit_log(500) if a["action"] == "run.decision" and a["target"] == str(out["rid"])]
    assert len(rows) == 1


def test_a_failing_node_stores_a_failed_run():
    def broken(mode, llm):
        raise RuntimeError("reader exploded")
    desk = Desk(":memory:", today=TODAY, sync=True, extractor_factory=broken)
    rid = desk.submit("inv.txt", GOOD.encode(), "text/plain", "tester", mode="rules", defer=True)
    run_graph(desk, rid)
    run = desk.get_run(rid)
    assert run["status"] == "failed"
    assert "reader exploded" in run["error"]
    assert [s["step"] for s in run["trace"]] == ["ingest", "error"]


# ------------------------------------------------------------------------------------- the copilot cannot approve
def test_no_edge_leads_from_the_copilot_to_approval():
    edges = build_graph(Desk(":memory:", today=TODAY, sync=True)).get_graph().edges
    after_copilot = {e.target for e in edges if e.source == "copilot"}
    assert after_copilot == {"queue_review"}        # step 1b: stored as needs_review, then human_review pauses
    assert {e.target for e in edges if e.source == "queue_review"} == {"human_review"}
    # nothing reachable from the copilot is an approval node
    reach, todo = set(), ["copilot"]
    while todo:
        n = todo.pop()
        for e in edges:
            if e.source == n and e.target not in reach:
                reach.add(e.target)
                todo.append(e.target)
    assert "auto_approve" not in reach


def test_copilot_node_returns_only_a_proposal_and_a_step(desk):
    rid = desk.submit("inv.txt", GOOD.replace("Due Date: 2026-11-01", "Due Date: 2026-09-01").encode(), "text/plain",
                      "tester", mode="rules", defer=True)
    trace = desk.start_run(rid)
    state: dict = dict(run_id=rid, mode="rules", trace=trace)
    state.update(nodes.extract(desk, None, state))
    state["trace"] = state["trace"] + trace  # as the reducer would
    state.update(nodes.check(desk, state))
    assert state["route"] == "copilot"
    out = nodes.copilot(desk, state)
    assert set(out) == {"proposal", "trace"}        # no status key: the copilot cannot decide
    assert desk.get_run(rid)["status"] == "needs_review"


def test_a_proposal_to_approve_does_not_approve(desk):
    """Even when the copilot's advice is approve, the run stays with a person."""
    out = run_text(desk, GOOD.replace("Due Date: 2026-11-01", "Due Date: 2026-09-01"))
    assert out["state"]["status"] == "needs_review"


# ------------------------------------------------------------------------------------------------ the trace reducer
def test_trace_keeps_the_steps_of_every_node(desk):
    out = run_text(desk, GOOD.replace("Due Date: 2026-11-01", "Due Date: 2026-09-01"))
    steps = [s["step"] for s in out["state"]["trace"]]
    assert steps[0] == "ingest"
    assert steps.index("extract") < steps.index("validate") < steps.index("copilot") < steps.index("route") < steps.index("finalize")
    assert out["run"]["trace"] == out["state"]["trace"]     # what was stored is the whole list


def test_trace_annotation_is_an_append_reducer():
    import operator
    from typing import get_type_hints
    meta = get_type_hints(ReviewState, include_extras=True)["trace"].__metadata__
    assert meta == (operator.add,)


def test_the_core_app_does_not_import_langgraph():
    import subprocess
    import sys
    code = "import os; os.environ['INVOICE_DESK_AUTOCREATE']='0'; import sys, invoice_desk.api, invoice_desk.desk, invoice_desk.agent; " \
           "print(any(m.split('.')[0] == 'langgraph' for m in sys.modules))"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"


def test_mermaid_file_is_written(tmp_path, desk):
    text = write_mermaid(build_graph(desk), tmp_path / "g.md")
    assert "copilot" in text and "human_review" in text
    assert (tmp_path / "g.md").read_text(encoding="utf-8").count("```") == 2


# ------------------------------------------------------------------------------------------------ parity, all 92
def _failed(desk: Desk, rid: int) -> list[str]:
    return sorted(x["key"] for x in desk.get_run(rid)["results"] if x["status"] == "fail")


def test_parity_with_the_old_flow_on_every_evaluation_invoice():
    data = load_answers()
    items = data["invoices"]
    assert len(items) == 92
    old, new = _desk(data, None), _desk(data, None)
    differences, routes = [], {}
    for it in items:
        blob = (SAMPLES / it["file"]).read_bytes()
        ctype = guess_type(it["file"], None)
        a = old.submit(it["file"], blob, ctype, "evaluation", mode="rules", source="evaluation")
        b = new.submit(it["file"], blob, ctype, "evaluation", mode="rules", source="evaluation", defer=True)
        state = run_graph(new, b)
        routes[state["route"]] = routes.get(state["route"], 0) + 1
        old_run, new_run = old.get_run(a), new.get_run(b)
        if (old_run["status"] != new_run["status"] or _failed(old, a) != _failed(new, b)
                or old_run["extracted"] != new_run["extracted"] or old_run["fields"] != new_run["fields"]):
            differences.append((it["id"], old_run["status"], new_run["status"], _failed(old, a), _failed(new, b),
                                {k: (old_run["extracted"].get(k), new_run["extracted"].get(k)) for k in set(old_run["extracted"]) | set(new_run["extracted"])
                                 if old_run["extracted"].get(k) != new_run["extracted"].get(k)}))
    print("routes:", routes)
    assert not differences, "graph and old flow disagree:\n" + "\n".join(map(str, differences))
