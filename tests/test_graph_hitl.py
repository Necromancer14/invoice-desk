"""Step 1b: human_review pauses with an interrupt, a SQLite checkpointer keeps the run, and resume finishes it."""
from __future__ import annotations

import json

import pytest

pytest.importorskip("langgraph")
pytest.importorskip("langgraph.checkpoint.sqlite")

from invoice_desk.db import DB  # noqa: E402
from invoice_desk.desk import Desk, DeskError  # noqa: E402
from invoice_desk.graph import nodes  # noqa: E402
from invoice_desk.graph.build import build_graph, checkpoint_path, open_checkpointer  # noqa: E402
from invoice_desk.graph.runner import NotPaused, pending, resume, start, thread  # noqa: E402

from conftest import GOOD, TODAY  # noqa: E402

LATE_DUE = GOOD.replace("Due Date: 2026-11-01", "Due Date: 2026-09-01")     # review failure: goes through the copilot
WRONG_VAT = GOOD.replace("VAT (15%): 150.00", "VAT (15%): 100.00")          # reject failure
SECRET = "sk-test-SECRET-do-not-store-123"


class Setup:
    """A desk on a database file and a graph on a checkpoint file, both in tmp_path, so a restart can be simulated."""

    def __init__(self, tmp_path, llm=None):
        self.desk_file, self.cp_file = str(tmp_path / "desk.sqlite"), str(tmp_path / "cp.sqlite")
        self.llm = llm
        self.open()

    def open(self):
        self.desk = Desk(self.desk_file, today=TODAY, sync=True)
        self.graph = build_graph(self.desk, open_checkpointer(self.cp_file), self.llm)

    def submit(self, text: str) -> int:
        return self.desk.submit("inv.txt", text.encode(), "text/plain", "tester", mode="rules", defer=True)

    def start(self, text: str) -> tuple[int, dict]:
        rid = self.submit(text)
        return rid, start(self.desk, rid, self.graph)

    def resume(self, rid: int, decision: str, **kw) -> dict:
        kw.setdefault("actor", "rana")
        return resume(self.desk, rid, decision, graph=self.graph, **kw)

    def audit(self, rid: int, prefix: str) -> list[dict]:
        return [a for a in self.desk.audit_log(1000) if a["target"] == str(rid) and a["action"].startswith(prefix)]

    def snap(self, rid: int):
        return self.graph.get_state(thread(rid))


@pytest.fixture
def s(tmp_path):
    return Setup(tmp_path)


# ------------------------------------------------------------------------------------------------------------ pause
def test_review_run_pauses_at_human_review_with_the_payload(s):
    rid, out = s.start(LATE_DUE)
    assert out["status"] == "paused"
    assert s.snap(rid).next == ("human_review",)
    p = out["payload"]
    assert p["run_id"] == rid and p["filename"] == "inv.txt" and p["route"] == "copilot"
    assert p["fields"]["invoice_number"] == "ACM-2026-0001"
    assert [c["key"] for c in p["failed_checks"] if c["severity"] != "info"] == ["date-order"]
    assert p["proposal"]["recommendation"] in ("approve", "reject", "hold")
    assert s.desk.get_run(rid)["status"] == "needs_review"             # in the review queue while the graph waits


def test_low_confidence_pauses_without_a_copilot(s):
    rid, out = s.start("hello")
    assert out["status"] == "paused"
    assert out["payload"]["route"] == "human_review" and out["payload"]["proposal"] is None
    assert not s.desk.proposals(rid)


def test_pending_lists_paused_runs_from_the_checkpointer(s):
    a, _ = s.start(LATE_DUE)
    s.start(GOOD)                                                        # finishes, so it is not pending
    b, _ = s.start("hello")
    listed = pending(s.desk, s.graph)
    assert [x["run_id"] for x in listed] == [a, b]
    assert listed[0]["next"] == ["human_review"]
    assert listed[0]["payload"]["failed_checks"][0]["key"] == "date-order"


def test_start_again_on_a_paused_run_returns_the_same_pause_and_writes_nothing(s):
    rid, first = s.start(LATE_DUE)
    rows = len(s.desk.audit_log(1000))
    again = start(s.desk, rid, s.graph)
    assert again == first
    assert len(s.desk.audit_log(1000)) == rows


# ------------------------------------------------------------------------------------------------------------ resume
def test_resume_approve(s):
    rid, _ = s.start(LATE_DUE)
    out = s.resume(rid, "approve", note="due date confirmed by phone")
    assert out == dict(run_id=rid, status="approved_human")
    run = s.desk.get_run(rid)
    assert run["status"] == "approved_human" and run["decision_by"] == "rana"
    assert [a["actor"] for a in s.audit(rid, "review.")] == ["rana"]     # the reviewer is the audit actor
    assert s.snap(rid).next == ()
    assert s.snap(rid).values["human"]["decision"] == "approve"


def test_resume_reject_needs_a_note(s):
    rid, _ = s.start(LATE_DUE)
    with pytest.raises(DeskError, match="note"):
        s.resume(rid, "reject")
    assert s.snap(rid).next == ("human_review",)                         # a bad answer leaves the run paused
    assert s.desk.get_run(rid)["status"] == "needs_review"
    out = s.resume(rid, "reject", note="due date before issue date")
    assert out["status"] == "rejected_human"
    assert s.desk.get_run(rid)["decision_note"] == "due date before issue date"


@pytest.mark.parametrize("decision, kw, match", [
    ("maybe", {}, "approve or reject"),
    ("approve", dict(edits={"colour": "red"}), "unknown field"),
    ("approve", dict(edits={"total": "lots"}), "number"),
    ("approve", dict(actor=" "), "actor"),
])
def test_resume_checks_the_answer_like_desk_review(s, decision, kw, match):
    rid, _ = s.start(LATE_DUE)
    with pytest.raises(DeskError, match=match):
        s.resume(rid, decision, **kw)
    assert s.snap(rid).next == ("human_review",)


def test_the_node_checks_the_answer_too():
    """If a bad answer reaches the node (not through resume()), the node refuses it with the same message."""
    state = dict(run_id=1, fields={"total": 1.0}, results=[], extraction=dict(confidence=1.0))
    with pytest.raises(DeskError, match="note"):
        nodes.human_review(None, lambda payload: dict(decision="reject", actor="rana"), state)


def test_resume_with_edits_reruns_the_rules(s):
    rid, _ = s.start(LATE_DUE)
    assert s.snap(rid).values["results"] and any(x["status"] == "fail" for x in s.snap(rid).values["results"])
    s.resume(rid, "approve", edits={"due_date": "2026-11-01"})
    values = s.snap(rid).values
    assert values["human"]["changed"] == ["due_date"]
    def blocking(results):
        return [x["key"] for x in results if x["status"] == "fail" and x["severity"] != "info"]
    assert blocking(values["results"]) == []                             # the corrected fields pass
    run = s.desk.get_run(rid)
    assert run["edited"] and run["final_fields"]["due_date"] == "2026-11-01"
    assert blocking(run["results"]) == []
    assert "[edited: due_date]" in s.audit(rid, "review.")[0]["detail"]


def test_resume_twice_raises(s):
    rid, _ = s.start(LATE_DUE)
    s.resume(rid, "approve")
    with pytest.raises(NotPaused, match="already finished"):
        s.resume(rid, "approve")


def test_resume_a_run_that_never_paused_raises(s):
    rid, out = s.start(GOOD)
    assert out["status"] == "approved"
    with pytest.raises(NotPaused):
        s.resume(rid, "approve")
    with pytest.raises(NotPaused, match="never started"):
        s.resume(s.submit(GOOD), "approve")


def test_resume_after_a_decision_in_the_portal_raises(s):
    rid, _ = s.start(LATE_DUE)
    s.desk.review(rid, "approve", "someone-else")
    with pytest.raises(NotPaused, match="approved_human"):
        s.resume(rid, "approve")
    assert pending(s.desk, s.graph) == []


def test_exactly_one_decision_row_each_after_resume(s):
    rid, _ = s.start(LATE_DUE)
    s.resume(rid, "approve")
    assert len(s.audit(rid, "run.decision")) == 1
    assert len(s.audit(rid, "review.")) == 1


# ------------------------------------------------------------------------------------------------------------ restart
def test_a_paused_run_survives_a_restart(s):
    a, _ = s.start(LATE_DUE)
    b, _ = s.start("hello")
    s.open()                                     # a new process: new Desk and new SqliteSaver on the same two files
    assert [x["run_id"] for x in pending(s.desk, s.graph)] == [a, b]
    assert s.resume(a, "approve")["status"] == "approved_human"
    assert s.resume(b, "reject", note="unreadable scan")["status"] == "rejected_human"
    s.open()
    assert pending(s.desk, s.graph) == []
    assert s.desk.get_run(a)["status"] == "approved_human"
    assert len(s.audit(a, "run.decision")) == 1 and len(s.audit(a, "review.")) == 1


def test_the_checkpoint_file_comes_from_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("INVOICE_DESK_GRAPH_DB", str(tmp_path / "elsewhere.sqlite"))
    assert checkpoint_path() == tmp_path / "elsewhere.sqlite"
    monkeypatch.delenv("INVOICE_DESK_GRAPH_DB")
    assert checkpoint_path().name == "graph-checkpoints.sqlite"


# ------------------------------------------------------------------------------------------------------------ no key
def test_the_payload_and_the_checkpoints_hold_no_key(tmp_path):
    s = Setup(tmp_path, llm=dict(provider="gemini", key=SECRET, model="gemini-test"))
    rid, out = s.start(LATE_DUE)
    assert SECRET not in json.dumps(out["payload"])
    s.resume(rid, "approve")
    blob = b"".join(open(p, "rb").read() for p in tmp_path.iterdir())   # desk and checkpoint files, WAL included
    assert SECRET.encode() not in blob


# ------------------------------------------------------------------------------------------------ paths that never pause
@pytest.mark.parametrize("text, status", [(GOOD, "approved"), (WRONG_VAT, "rejected")])
def test_auto_paths_never_pause(s, text, status):
    rid, out = s.start(text)
    assert out == dict(run_id=rid, status=status)
    assert s.snap(rid).next == ()
    assert "human_review" not in [x.get("step") for x in s.snap(rid).values["trace"]]
    assert pending(s.desk, s.graph) == []
    assert len(s.audit(rid, "run.decision")) == 1


# ------------------------------------------------------------------------------------------------------------ idempotency
def test_copilot_node_twice_writes_one_proposal(s):
    rid, _ = s.start(LATE_DUE)
    state = s.snap(rid).values
    rows = len(s.desk.audit_log(1000))
    again = nodes.copilot(s.desk, state)
    assert again["proposal"]["id"] == state["proposal"]["id"]
    assert len(s.desk.proposals(rid)) == 1
    assert len(s.desk.audit_log(1000)) == rows


def test_queue_review_and_save_outcome_twice_write_one_decision_row(s):
    rid, _ = s.start(LATE_DUE)
    state = s.snap(rid).values
    nodes.queue_review(s.desk, state)
    s.desk.save_outcome(rid, state["fields"], state["extraction"], state["results"], "needs_review", state["trace"])
    assert len(s.audit(rid, "run.decision")) == 1


def test_finalize_twice_after_a_decision_writes_nothing_more(s):
    rid, _ = s.start(LATE_DUE)
    s.resume(rid, "approve")
    rows = len(s.desk.audit_log(1000))
    nodes.finalize(s.desk, s.snap(rid).values)
    assert len(s.desk.audit_log(1000)) == rows
    assert s.desk.get_run(rid)["status"] == "approved_human"


def test_finalize_twice_on_an_auto_path_writes_one_decision_row(s):
    rid, _ = s.start(GOOD)
    nodes.finalize(s.desk, s.snap(rid).values)
    assert len(s.audit(rid, "run.decision")) == 1


def test_a_crash_inside_the_copilot_leaves_nothing_and_a_second_start_carries_on(s, monkeypatch):
    real = nodes.investigate

    def crash_after_writing(*a, **kw):
        real(*a, **kw)                                   # the proposal and agent.* rows are written...
        raise RuntimeError("power cut")                  # ...then the process "dies" before the node returns
    monkeypatch.setattr(nodes, "investigate", crash_after_writing)
    rid, out = s.start(LATE_DUE)
    assert out["status"] == "failed"
    assert not s.desk.proposals(rid) and not s.audit(rid, "agent.")      # rolled back together
    assert s.snap(rid).next == ("copilot",)                              # the checkpoint is before the copilot
    monkeypatch.setattr(nodes, "investigate", real)
    s.open()
    out = start(s.desk, rid, s.graph)                                    # carries on from the last checkpoint
    assert out["status"] == "paused"
    assert len(s.desk.proposals(rid)) == 1
    assert len(s.audit(rid, "agent.propose")) == 1
    assert len(s.audit(rid, "run.decision")) == 1


def test_a_thread_from_an_older_database_is_refused(s, tmp_path):
    rid, _ = s.start(GOOD)
    fresh = Desk(str(tmp_path / "other.sqlite"), today=TODAY, sync=True)   # a new desk database, same checkpoint file
    same_id = fresh.submit("inv.txt", LATE_DUE.encode(), "text/plain", "tester", mode="rules", defer=True)
    assert same_id == rid
    with pytest.raises(DeskError, match="older database"):
        start(fresh, same_id, build_graph(fresh, open_checkpointer(s.cp_file)))


def test_graph_demo_cli_round_trip(tmp_path, monkeypatch, capsys):
    """tools/graph_demo.py: load, pending, show, resume in separate calls, each opening the files afresh."""
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[1] / "tools" / "graph_demo.py"
    spec = importlib.util.spec_from_file_location("graph_demo", path)
    demo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo)
    monkeypatch.setattr(demo, "DEMO_DB", tmp_path / "demo.sqlite")
    monkeypatch.setenv("INVOICE_DESK_GRAPH_DB", str(tmp_path / "cp.sqlite"))

    demo.main(["load", "--limit", "12"])
    assert "paused" in capsys.readouterr().out
    demo.main(["pending"])
    out = capsys.readouterr().out
    first = int(out.split()[1])                                          # "run   N  file..."
    assert "failed :" in out and "copilot:" in out
    demo.main(["show", str(first)])
    assert json.loads(capsys.readouterr().out)["run_id"] == first
    with pytest.raises(SystemExit, match="note"):
        demo.main(["resume", str(first), "reject"])
    demo.main(["resume", str(first), "reject", "--note", "wrong bank account", "--actor", "maha"])
    assert "rejected_human by maha" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="not paused"):
        demo.main(["resume", str(first), "approve"])
    demo.main(["reset"])
    assert not (tmp_path / "demo.sqlite").exists() and not (tmp_path / "cp.sqlite").exists()


def test_graph_demo_stream_prints_each_step(tmp_path, monkeypatch, capsys):
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("graph_demo", Path(__file__).resolve().parents[1] / "tools" / "graph_demo.py")
    demo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo)
    monkeypatch.setattr(demo, "DEMO_DB", tmp_path / "demo.sqlite")
    demo.main(["stream", "inv-083"])                       # extension may be left off
    out = capsys.readouterr().out
    steps = [line.split()[1] for line in out.splitlines() if line[:2].strip().isdigit()]
    assert steps[:4] == ["extract", "check", "copilot", "queue_review"]
    assert "PAUSED at human_review" in out and "stored status: needs_review" in out
    assert not (tmp_path / "demo.sqlite").exists()         # a fresh in-memory graph: no demo files touched
    with pytest.raises(SystemExit, match="no sample"):
        demo.main(["stream", "nope.txt"])


def test_db_transaction_commits_together_or_not_at_all(tmp_path):
    db = DB(str(tmp_path / "t.sqlite"))
    with pytest.raises(RuntimeError):
        with db.transaction():
            db.run("INSERT INTO settings VALUES('a','1')")
            with db.transaction():
                db.run("INSERT INTO settings VALUES('b','2')")
            raise RuntimeError("stop")
    assert db.all("SELECT * FROM settings") == []
    with db.transaction():
        db.run("INSERT INTO settings VALUES('a','1')")
    assert DB(str(tmp_path / "t.sqlite")).one("SELECT value FROM settings WHERE key='a'")["value"] == "1"
