"""Step 1d: the engine switch. The key API behaviour runs under both engines, and must come out the same."""
from __future__ import annotations

import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from invoice_desk.api import create_app
from invoice_desk.auth import Auth
from invoice_desk.desk import Desk
from invoice_desk.samples import DEMO_SET, sample_bytes
from conftest import GOOD, TODAY

try:
    import langgraph.checkpoint.sqlite  # noqa: F401
    HAVE_GRAPH = True
except ImportError:
    HAVE_GRAPH = False
needs_graph = pytest.mark.skipif(not HAVE_GRAPH, reason='the "graph" extra is not installed')
ENGINES = ["classic", pytest.param("graph", marks=needs_graph)]

LATE_DUE = GOOD.replace("Due Date: 2026-11-01", "Due Date: 2026-09-01")     # a review failure
WRONG_VAT = GOOD.replace("VAT (15%): 150.00", "VAT (15%): 100.00")          # a reject failure
SRC = str(Path(__file__).resolve().parents[1] / "src")


class Api:
    def __init__(self, desk: Desk):
        self.desk = desk
        self.c = TestClient(create_app(desk, Auth(secret="s", demo=True, users="boss:pw:admin"), rate_limit=1000))
        self.h = {r: {"Authorization": "Bearer " + self.c.post("/api/auth/demo", json={"role": r}).json()["token"]}
                  for r in ("viewer", "reviewer", "admin")}

    def upload(self, text: str, name: str = "inv.txt") -> int:
        res = self.c.post("/api/runs", files=[("files", (name, text.encode(), "text/plain"))], data={"mode": "rules"},
                          headers=self.h["reviewer"])
        assert res.status_code == 200, res.text
        return res.json()["ids"][0]

    def run(self, rid: int) -> dict:
        return self.c.get(f"/api/runs/{rid}", headers=self.h["viewer"]).json()

    def review(self, rid: int, decision: str, note: str = "", edits: dict | None = None, role: str = "reviewer"):
        return self.c.post(f"/api/runs/{rid}/review", json=dict(decision=decision, note=note, edits=edits or {}),
                           headers=self.h[role])

    def queue(self) -> list[int]:
        return [q["id"] for q in self.c.get("/api/review/queue", headers=self.h["viewer"]).json()]

    def badge(self) -> int:
        return self.c.get("/api/stats", headers=self.h["viewer"]).json()["review_queue"]


@pytest.fixture(params=ENGINES)
def api(request, tmp_path):
    return Api(Desk(":memory:", today=TODAY, sync=True, engine=request.param))


@pytest.fixture(params=ENGINES)
def engine(request):
    return request.param


# ------------------------------------------------------------------------------------------------------------ switch
def test_health_reports_the_engine(api):
    assert api.c.get("/api/health").json()["engine"] == api.desk.engine


def test_engine_defaults_to_classic_and_ignores_case(monkeypatch):
    monkeypatch.delenv("INVOICE_DESK_ENGINE", raising=False)
    assert Desk(":memory:", sync=True).engine == "classic"
    monkeypatch.setenv("INVOICE_DESK_ENGINE", "Classic")
    assert Desk(":memory:", sync=True).engine == "classic"


@needs_graph
def test_engine_comes_from_the_environment(monkeypatch):
    monkeypatch.setenv("INVOICE_DESK_ENGINE", "graph")
    assert Desk(":memory:", sync=True).engine == "graph"


def test_an_unknown_engine_is_refused():
    with pytest.raises(ValueError, match="INVOICE_DESK_ENGINE"):
        Desk(":memory:", sync=True, engine="turbo")


def test_the_classic_engine_never_imports_langgraph():
    code = ("import sys\n"
            "from invoice_desk.desk import Desk\n"
            "from invoice_desk.api import create_app\n"
            "d = Desk(':memory:', sync=True, engine='classic')\n"
            "rid = d.submit('a.txt', b'Invoice No: 1', 'text/plain', 'x', mode='rules')\n"
            "d.review_queue(); d.reset('x')\n"
            "assert not [m for m in sys.modules if m.startswith('langgraph')], 'langgraph was imported'\n")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env={"PYTHONPATH": SRC, "SYSTEMROOT": "C:\\Windows"})
    assert out.returncode == 0, out.stderr


# ----------------------------------------------------------------------------------------------------------- outcomes
def test_automatic_outcomes(api):
    ok, bad = api.upload(GOOD), api.upload(WRONG_VAT, "bad.txt")
    assert api.run(ok)["status"] == "approved"
    assert api.run(bad)["status"] == "rejected"
    assert api.queue() == [] and api.badge() == 0


def test_a_run_for_review_waits_in_the_queue(api):
    rid = api.upload(LATE_DUE)
    assert api.run(rid)["status"] == "needs_review"
    assert api.queue() == [rid] and api.badge() == 1


def test_review_approve(api):
    rid = api.upload(LATE_DUE)
    res = api.review(rid, "approve", "checked with the vendor")
    assert res.status_code == 200 and res.json()["status"] == "approved_human"
    got = api.run(rid)
    assert got["decision_by"] == "demo-reviewer" and got["decision_note"] == "checked with the vendor"
    assert api.queue() == [] and api.badge() == 0
    actions = [a["action"] for a in api.c.get("/api/audit", headers=api.h["admin"]).json() if a["target"] == str(rid)]
    assert actions.count("review.approve") == 1 and actions.count("run.decision") == 1


def test_review_reject_with_a_note(api):
    rid = api.upload(LATE_DUE)
    res = api.review(rid, "reject", "not ours")
    assert res.status_code == 200 and res.json()["status"] == "rejected_human"
    assert api.queue() == []


def test_a_rejection_without_a_note_is_refused_and_the_run_stays_in_the_queue(api):
    rid = api.upload(LATE_DUE)
    res = api.review(rid, "reject")
    assert res.status_code == 400 and "note" in res.json()["detail"].lower()
    assert api.run(rid)["status"] == "needs_review" and api.queue() == [rid] and api.badge() == 1
    assert api.review(rid, "reject", "now with a reason").status_code == 200       # still decidable afterwards


def test_a_viewer_cannot_decide_and_a_decided_run_cannot_be_decided_again(api):
    rid = api.upload(LATE_DUE)
    assert api.review(rid, "approve", role="viewer").status_code == 403
    assert api.review(rid, "approve").status_code == 200
    again = api.review(rid, "approve")
    assert again.status_code == 409 and "only runs waiting for review" in again.json()["detail"]
    done = api.upload(GOOD.replace("0001", "0002"))
    assert api.review(done, "approve").status_code == 409


def test_a_correction_is_stored_with_the_decision(api):
    rid = api.upload(LATE_DUE)
    res = api.review(rid, "approve", edits={"due_date": "2026-11-30"})
    assert res.status_code == 200
    got = api.run(rid)
    assert got["edited"] and got["final_fields"]["due_date"] == "2026-11-30"


# --------------------------------------------------------------------------------------------------------- reprocess
def test_reprocess_a_run_waiting_for_review_starts_again_and_can_still_be_decided(api):
    rid = api.upload(LATE_DUE)
    assert api.c.post(f"/api/runs/{rid}/reprocess", headers=api.h["reviewer"]).status_code == 200
    assert api.run(rid)["status"] == "needs_review" and api.queue() == [rid]
    assert api.review(rid, "approve").status_code == 200
    assert api.run(rid)["status"] == "approved_human"


def test_reprocess_after_a_decision_runs_the_whole_flow_again(api):
    rid = api.upload(LATE_DUE)
    api.review(rid, "reject", "no")
    assert api.c.post(f"/api/runs/{rid}/reprocess", headers=api.h["reviewer"]).status_code == 200
    got = api.run(rid)
    assert got["status"] == "needs_review" and got["decision_by"] is None and got["final_fields"] is None
    assert api.queue() == [rid]
    assert api.review(rid, "approve").status_code == 200


def test_reprocess_picks_up_a_rule_change(api):
    rid = api.upload(LATE_DUE)
    for rule in api.desk.rules():
        if rule["key"] == "date-order":
            api.desk.upsert_rule(dict(rule, enabled=False), "boss")
    api.c.post(f"/api/runs/{rid}/reprocess", headers=api.h["reviewer"])
    assert api.run(rid)["status"] == "approved"
    assert api.queue() == []


@needs_graph
def test_the_graph_reprocess_deletes_the_old_thread(tmp_path):
    from invoice_desk.graph import runner
    desk = Desk(":memory:", today=TODAY, sync=True, engine="graph")
    api = Api(desk)
    rid = api.upload(LATE_DUE)
    graph = desk._graph()
    first = graph.get_state(runner.thread(rid)).config["configurable"]["checkpoint_id"]
    assert runner.is_paused(graph.get_state(runner.thread(rid)))
    desk.drop_thread(rid)
    assert not graph.get_state(runner.thread(rid)).values                 # the old thread is gone
    desk.db.run("UPDATE runs SET status='queued' WHERE id=?", (rid,))
    desk.run_engine(rid)
    again = graph.get_state(runner.thread(rid))
    assert runner.is_paused(again) and again.config["configurable"]["checkpoint_id"] != first


# --------------------------------------------------------------------------------------------------- engine specifics
@needs_graph
def test_the_graph_engine_writes_graph_steps_into_the_trace():
    api = Api(Desk(":memory:", today=TODAY, sync=True, engine="graph"))
    rid = api.upload(LATE_DUE)
    steps = [s["step"] for s in api.run(rid)["trace"]]
    assert "copilot" in steps and steps[-1] == "route"
    api.review(rid, "approve")
    steps = [s["step"] for s in api.run(rid)["trace"]]
    assert "human review" in steps


@needs_graph
def test_graph_engine_reviews_a_run_made_before_the_switch(tmp_path):
    path = str(tmp_path / "desk.sqlite")
    old = Api(Desk(path, today=TODAY, sync=True, engine="classic"))
    rid = old.upload(LATE_DUE)
    new = Api(Desk(path, today=TODAY, sync=True, engine="graph"))
    assert new.queue() == [rid]                                            # no graph thread for it
    assert new.review(rid, "approve", "ok").status_code == 200
    assert new.run(rid)["status"] == "approved_human"
    other = new.upload(LATE_DUE.replace("0001", "0002"))                   # and a new one goes through the graph
    assert sorted(new.queue()) == [other]
    assert new.c.post(f"/api/runs/{rid}/reprocess", headers=new.h["reviewer"]).status_code == 200
    assert new.run(rid)["status"] in ("needs_review", "approved")


@needs_graph
def test_a_paused_review_survives_a_restart(tmp_path):
    path = str(tmp_path / "desk.sqlite")
    first = Api(Desk(path, today=TODAY, sync=True, engine="graph"))
    rid = first.upload(LATE_DUE)
    del first
    second = Api(Desk(path, today=TODAY, sync=True, engine="graph"))      # a new process: same files
    assert second.queue() == [rid] and second.badge() == 1
    assert second.review(rid, "approve", "after the restart").status_code == 200
    assert second.run(rid)["status"] == "approved_human"
    assert Path(path + ".graph").exists()


@needs_graph
def test_the_worker_pool_runs_the_graph(tmp_path):
    desk = Desk(str(tmp_path / "desk.sqlite"), today=TODAY, sync=False, engine="graph")   # the app's real, threaded mode
    ids = [desk.submit(f"{n}.txt", t.encode(), "text/plain", "x", mode="rules")
           for n, t in enumerate([GOOD, LATE_DUE.replace("0001", "0002"), LATE_DUE.replace("0001", "0003"), WRONG_VAT.replace("0001", "0004")])]
    desk.wait_idle()
    assert [desk.get_run(i)["status"] for i in ids] == ["approved", "needs_review", "needs_review", "rejected"]
    desk.reprocess(ids[1], "x")
    desk.wait_idle()
    assert desk.decide_review(ids[1], "approve", "rana")["status"] == "approved_human"
    assert [q["id"] for q in desk.review_queue()] == [ids[2]]


@needs_graph
def test_the_checkpoint_file_can_be_chosen(tmp_path, monkeypatch):
    target = tmp_path / "elsewhere.sqlite"
    monkeypatch.setenv("INVOICE_DESK_GRAPH_DB", str(target))
    desk = Desk(str(tmp_path / "desk.sqlite"), today=TODAY, sync=True, engine="graph")
    Api(desk).upload(LATE_DUE)
    assert target.exists() and not Path(str(tmp_path / "desk.sqlite") + ".graph").exists()


def test_a_failed_read_ends_as_failed_under_both_engines(engine):
    api = Api(Desk(":memory:", today=TODAY, sync=True, engine=engine))
    def boom(*a, **k):
        raise RuntimeError("reader exploded")
    api.desk.read_invoice = boom
    rid = api.upload(GOOD)
    assert api.run(rid)["status"] == "failed" and api.queue() == []


@needs_graph
def test_reset_clears_the_graph_threads_too():
    api = Api(Desk(":memory:", today=TODAY, sync=True, engine="graph"))
    rid = api.upload(LATE_DUE)
    assert api.c.post("/api/admin/reset", json={}, headers=api.h["admin"]).status_code == 200
    assert api.queue() == []
    again = api.upload(LATE_DUE)
    assert api.run(again)["status"] == "needs_review"                      # a reused run id starts a fresh thread
    assert api.review(again, "approve").status_code == 200
    del rid


# ------------------------------------------------------------------------------------------------------- welcome set
def test_welcome_set_gives_11_approved_6_review_3_rejected(engine):
    api = Api(Desk(":memory:", today=TODAY, sync=True, seed_vendors=True, engine=engine))
    ids = api.c.post("/api/samples/demo", json={"history": False}, headers=api.h["reviewer"]).json()["ids"]
    assert len(ids) == len(DEMO_SET) == 20
    got = Counter(api.run(i)["status"] for i in ids)
    assert got == {"approved": 11, "needs_review": 6, "rejected": 3}
    assert api.badge() == 6 and len(api.queue()) == 6
    first = api.queue()[0]                                                  # and a waiting one can be decided
    assert api.review(first, "approve").status_code == 200
    assert api.badge() == 5


def test_demo_history_is_decided_through_the_engine(engine):
    api = Api(Desk(":memory:", today=TODAY, sync=True, seed_vendors=True, engine=engine))
    assert api.c.post("/api/samples/demo", json={}, headers=api.h["reviewer"]).status_code == 200
    stats = api.c.get("/api/stats", headers=api.h["viewer"]).json()
    assert stats["review_queue"] == len(api.queue()) == 6
    assert sample_bytes(DEMO_SET[0])
