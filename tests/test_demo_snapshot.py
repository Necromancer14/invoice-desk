"""The demo snapshot: finished rows loaded in one transaction, dates moved by whole weeks, and a guard that fails when the
snapshot no longer matches what the engine does (rebuild with `py tools/build_demo_snapshot.py`)."""
import re
from datetime import date, datetime, timedelta, timezone

import pytest

from invoice_desk import demo_snapshot as snap_mod
from invoice_desk.db import dumps, loads
from invoice_desk.desk import Desk
from invoice_desk.samples import DEMO_SET, sample_bytes

ANCHOR = snap_mod.ANCHOR
UTC = timezone.utc


def at_evening(day: date) -> datetime:
    return datetime.combine(day, datetime.min.time(), tzinfo=UTC) + timedelta(hours=18)


@pytest.fixture(scope="module")
def snap():
    s = snap_mod.read()
    assert s is not None, "data/demo_snapshot.json.gz is missing: py tools/build_demo_snapshot.py"
    return s


def fresh(today: date, engine: str = "classic") -> Desk:
    return Desk(":memory:", today=today, sync=True, seed_vendors=True, engine=engine, clock=lambda: at_evening(today))


# ------------------------------------------------------------------------------------------------------ the file
def test_committed_snapshot_matches_the_current_rules_and_vendor_master(snap):
    assert snap["fingerprint"] == snap_mod.fingerprint(fresh(ANCHOR)), \
        "rules, vendors or settings changed since the snapshot was built: py tools/build_demo_snapshot.py"
    assert snap["format"] == snap_mod.FORMAT and snap["engine"] == "graph"
    assert snap["counts"]["needs_review"] == 6 and snap["counts"]["total"] > 300


def test_the_fingerprint_does_not_depend_on_the_calendar(snap):
    """Only rules, vendors and settings go into it, so a later date cannot make the committed file look stale."""
    for day in (date(2026, 11, 5), date(2027, 3, 1), date(2031, 1, 1)):
        assert snap_mod.fingerprint(fresh(day)) == snap["fingerprint"]


def test_the_clock_can_be_pinned_by_the_environment(monkeypatch):
    monkeypatch.setenv("INVOICE_DESK_NOW", "2027-03-01T23:30:00Z")
    d = Desk(":memory:", sync=True)                                  # no today, no clock: the pin decides both
    assert d._now_dt().isoformat().startswith("2027-03-01T23:3") and d._today() == date(2027, 3, 1)
    assert d.agent_today() == date(2027, 3, 2)                       # 02:30 in Riyadh
    monkeypatch.setenv("INVOICE_DESK_NOW", "real")
    assert abs((Desk(":memory:", sync=True)._now_dt() - datetime.now(UTC)).total_seconds()) < 5
    assert Desk(":memory:", today=date(2026, 1, 2), sync=True)._today() == date(2026, 1, 2)    # an explicit date wins


def test_building_again_gives_the_same_outcomes(snap):
    """Not byte for byte (the trace keeps real timings), but the same invoices, fields, results and decisions."""
    again = snap_mod.build("graph", None)
    assert again["fingerprint"] == snap["fingerprint"] and again["counts"] == snap["counts"]
    for a, b in zip(again["items"], snap["items"]):
        assert (a["file"], a["run"]["status"], a["run"]["fields"], a["run"]["results"]) == (b["file"], b["run"]["status"], b["run"]["fields"], b["run"]["results"])


# ------------------------------------------------------------------------------------------------------ dates
def test_shift_text_moves_dates_and_the_date_inside_a_qr_payload():
    from invoice_desk import qr
    payload = qr.encode("Acme", "300000000000003", "2026-10-01T09:30:00Z", 115.0, 15.0)
    text = dumps({"issue_date": "2026-10-01", "due_date": "2026-10-31", "invoice_number": "ACM-2026-2001", "qr_payload": payload,
                  "note": "dated 2026-12-31"})
    moved = loads(snap_mod.shift_text(text, 14))
    assert (moved["issue_date"], moved["due_date"], moved["note"]) == ("2026-10-15", "2026-11-14", "dated 2027-01-14")
    assert moved["invoice_number"] == "ACM-2026-2001"                                  # not a date
    assert qr.decode(moved["qr_payload"])["timestamp"] == "2026-10-15T09:30:00Z"
    assert qr.decode(moved["qr_payload"])["total"] == "115.00"
    assert snap_mod.shift_text(text, 0) == text


@pytest.mark.parametrize("today", [date(2026, 11, 5), date(2026, 12, 13), date(2027, 2, 28), date(2026, 10, 1)])
def test_the_move_is_whole_weeks_and_covers_today(today):
    s = snap_mod.week_shift(today)
    assert s % 7 == 0 and 0 <= (ANCHOR + timedelta(days=s) - today).days <= 6


@pytest.mark.parametrize("today", [date(2026, 11, 5), date(2026, 12, 13), date(2027, 3, 2)])
def test_materialized_runs_have_real_dates_and_the_text_matches_them(snap, today):
    now = at_evening(today)
    items = snap_mod.materialize(snap, today, now)
    history = [i for i in items if not i["welcome"]]
    assert len(history) > 230 and sum(i["welcome"] for i in items) == 20
    for i in items:
        r = i["run"]
        assert r["created_at"] <= now.isoformat(timespec="seconds")
        assert datetime.fromisoformat(r["created_at"]).date() >= today - timedelta(days=89)
        assert not r["decided_at"] or r["decided_at"] <= now.isoformat(timespec="seconds")
    days = {datetime.fromisoformat(i["run"]["created_at"]).date() for i in items}
    assert all(today - timedelta(days=n) in days for n in range(0, 90)), "a day with no invoice at all"
    for i in history:
        f = loads(i["run"]["fields"])
        text = i["run"]["blob"].decode("utf-8")
        if text.startswith("TAX INVOICE"):                                           # an English one
            assert f"Issue Date: {f['issue_date']}" in text
        assert f["issue_date"] == i["run"]["created_at"][:10]                       # received the day it is dated
        assert [a["action"] for a in i["audit"]][0] == "run.submit"
    assert [i["run"]["created_at"] for i in items] == sorted(i["run"]["created_at"] for i in items)


@pytest.mark.parametrize("today", [date(2026, 12, 7) + timedelta(days=n) for n in range(7)])
def test_the_welcome_samples_do_not_make_the_last_week_taller_on_any_weekday(snap, today):
    """Whatever day of the week it is, the last 7 days hold what the generator planned (about 35), not 20 more."""
    items = snap_mod.materialize(snap, today, at_evening(today))
    by_day = {}
    for i in items:
        d = datetime.fromisoformat(i["run"]["created_at"]).date()
        by_day[d] = by_day.get(d, 0) + 1
    week = [by_day.get(today - timedelta(days=n), 0) for n in range(7)]
    assert 26 <= sum(week) <= 42, week
    assert max(week) <= 9 and min(week) >= 1, week


def test_weekend_dips_stay_on_fridays_and_saturdays_after_the_move(snap):
    for today in (date(2026, 11, 5), date(2026, 12, 13), date(2027, 1, 20)):
        items = [i for i in snap_mod.materialize(snap, today, at_evening(today)) if not i["welcome"]]
        by_day = {}
        for i in items:
            d = datetime.fromisoformat(i["run"]["created_at"]).date()
            by_day[d] = by_day.get(d, 0) + 1
        weekend = [n for d, n in by_day.items() if d.weekday() in (4, 5) and d < today - timedelta(days=7)]
        working = [n for d, n in by_day.items() if d.weekday() not in (4, 5) and d < today - timedelta(days=7)]
        assert sum(weekend) / len(weekend) < 0.6 * sum(working) / len(working)


# ------------------------------------------------------------------------------------------------------ loading
def test_load_stores_finished_rows_in_one_transaction():
    d = fresh(date(2026, 12, 13))
    out = snap_mod.load(d, "demo-admin", True)
    assert out is not None and len(out["live"]) == 6 and len(out["welcome"]) == 20
    s = d.stats("upload", 90)
    assert s["by_status"]["queued"] + s["by_status"]["processing"] == 0
    assert s["by_status"]["needs_review"] == 6 and s["review_queue"] == 6
    assert s["period"]["current"]["received"] == s["total"]
    assert d.db.one("SELECT COUNT(*) n FROM audit WHERE action='run.submit'")["n"] == s["total"]
    assert d.db.one("SELECT COUNT(*) n FROM audit WHERE action='run.decision'")["n"] == s["total"]   # one decision row per run


def test_figures_are_final_from_the_first_insert_and_the_graph_adds_threads_without_changing_them():
    """The 6 waiting samples are stored finished, so nothing counted moves while the live engine parks them at human_review."""
    pytest.importorskip("langgraph.checkpoint.sqlite")
    from invoice_desk.graph import runner
    today = date(2026, 12, 13)
    d = fresh(today, "graph")
    d._restore_default_rules()
    items = snap_mod.materialize(snap_mod.read(), today, d._now_dt())
    ids = snap_mod.insert(d, items)
    live = [i for i in items if i["live"]]
    assert len(live) == 6
    before_rows, before = _rows(d), _figures(d)
    assert before[1]["by_status"]["needs_review"] == 6 and before[1]["review_queue"] == 6
    assert before[1]["by_status"]["queued"] + before[1]["by_status"]["processing"] == 0
    d.expect_threads([i["id"] for i in live])
    graph = d._graph()
    assert not any(graph.get_state(runner.thread(i["id"])).values for i in live)
    for i in live:
        d.adopt_for_graph(i["id"])
    assert _rows(d) == before_rows                                                  # same status, dates, fields, results
    assert _figures(d) == before                                                    # same figures, to the last field
    assert d._adopting == set()
    for i in live:
        rid = i["id"]
        assert runner.is_paused(graph.get_state(runner.thread(rid)))               # a real checkpoint, waiting at human_review
        r = d.get_run(rid)
        assert all(t["at"] >= r["created_at"] for t in r["trace"])
        assert max(t["at"] for t in r["trace"]) <= (datetime.fromisoformat(r["created_at"]) + timedelta(minutes=2)).isoformat()
    assert d.db.one("SELECT COUNT(*) n FROM audit WHERE action='run.decision'")["n"] == len(ids)    # no second decision row
    first = live[0]["id"]
    assert d.decide_review(first, "approve", "noura")["status"] == "approved_human"  # resumed through the graph
    snap = graph.get_state(runner.thread(first))
    assert not snap.next and snap.values["human"]["actor"] == "noura"


def test_an_approve_that_comes_before_the_thread_is_ready_waits_for_it():
    import threading
    pytest.importorskip("langgraph.checkpoint.sqlite")
    d = fresh(date(2026, 12, 13), "graph")
    out = snap_mod.load(d, "r", False)                                              # sync desk: threads are made before it returns
    rid = out["live"][0]
    d.drop_thread(rid)                                                              # back to "not made yet"
    d.expect_threads([rid])
    result: dict = {}
    t = threading.Thread(target=lambda: result.update(d.decide_review(rid, "approve", "noura")))
    t.start()
    t.join(0.5)
    assert t.is_alive() and not result                                              # held back, not decided through the old path
    d.adopt_for_graph(rid)
    t.join(30)
    assert result["status"] == "approved_human"
    assert d.db.one("SELECT COUNT(*) n FROM audit WHERE target=? AND action='review.approve'", (str(rid),))["n"] == 1


def test_the_classic_engine_needs_no_threads():
    d = fresh(date(2026, 12, 13), "classic")
    out = snap_mod.load(d, "r", False)
    assert d.decide_review(out["live"][0], "approve", "noura")["status"] == "approved_human"


def test_dates_are_right_from_the_first_insert_and_unfinished_runs_are_not_counted():
    """A queued run carries its intended date from the insert. While it is queued it is in no figure: only in the count of
    runs being read."""
    d = Desk(":memory:", today=date(2026, 11, 5), sync=True)
    rid = d.submit("a.txt", b"TAX INVOICE\n", "text/plain", "r", defer=True, created_at="2026-11-04T09:30:00+00:00")
    assert d.get_run(rid)["created_at"] == "2026-11-04T09:30:00+00:00"
    assert d.db.one("SELECT ts FROM audit WHERE target=?", (str(rid),))["ts"] == "2026-11-04T09:30:00+00:00"
    for days in (1, 7, 30, 90):
        s = d.stats("upload", days)
        assert s["by_status"]["queued"] == 1
        p = s["period"]
        assert p["current"]["received"] == 0 and p["previous"]["received"] == 0
        assert sum(x["received"] for x in p["spark"]) == 0
        assert all(x["auto"] + x["person"] + x["review"] + x["rejected"] == 0 for x in p["series"])
    assert sum(x["count"] for x in d.stats("upload")["series"]) == 0
    d.run_engine(rid)                                                              # read now: it counts, on its own day
    assert d.stats("upload", 7)["period"]["current"]["received"] == 1
    assert d.get_run(rid)["created_at"] == "2026-11-04T09:30:00+00:00"             # processing never moved it


def _rows(d: Desk) -> dict:
    return {r["id"]: r for r in d.db.all("SELECT id,status,created_at,decided_at,fields,final_fields,results,decision_by FROM runs")}


def _figures(d: Desk) -> list:
    return [d.stats("upload", n) for n in (1, 7, 30, 90)]


def test_history_off_loads_only_the_welcome_set():
    d = fresh(date(2026, 12, 13))
    out = snap_mod.load(d, "r", False)
    assert len(out["ids"]) == 20 and out["welcome"] == out["ids"]
    assert d.stats("upload")["by_status"]["needs_review"] == 6


def test_a_database_with_other_rules_or_vendors_does_not_use_the_snapshot():
    d = fresh(date(2026, 12, 13))
    d.submit("a.txt", b"TAX INVOICE\nInvoice No: X-1\n", "text/plain", "r")               # not a fresh database: rules are kept
    d.update_settings({"auto_approve": "false"}, "admin")                                  # changes what the invoices come to
    assert snap_mod.load(d, "r", True) is None
    assert d.db.one("SELECT COUNT(*) n FROM runs")["n"] == 1                             # nothing was half loaded
    v = fresh(date(2026, 12, 13))
    v.db.run("UPDATE vendors SET iban='SA0000000000000000000000' WHERE id=(SELECT MIN(id) FROM vendors)")
    assert snap_mod.load(v, "r", True) is None


def test_reset_then_load_sample_invoices_uses_the_snapshot_again():
    d = fresh(date(2026, 12, 13))
    assert snap_mod.load(d, "r", True) is not None
    d.reset("admin")
    assert d.stats("upload")["total"] == 0
    again = snap_mod.load(d, "r", True)
    assert again is not None and len(again["live"]) == 6 and d.stats("upload")["by_status"]["needs_review"] == 6


# --------------------------------------------------------------------------------------------- the staleness guard
def sample_of(items: list[dict], snap: dict) -> list[dict]:
    """A deterministic sample, at least 20: two of every history kind, four welcome samples, and every 30th of the rest."""
    kinds = {i["file"]: i.get("history_kind") for i in snap["items"]}
    picked, seen = [], {}
    for n, it in enumerate(items):
        k = kinds[it["run"]["filename"]]
        if (k and seen.get(k, 0) < 2) or (not k and it["welcome"] and sum(1 for p in picked if p["welcome"]) < 4 + 2) or n % 30 == 0:
            picked.append(it)
            if k:
                seen[k] = seen.get(k, 0) + 1
    return picked


def engine_ids():
    out = ["classic"]
    try:
        import langgraph.checkpoint.sqlite  # noqa: F401
        out.append("graph")
    except ImportError:
        pass
    return out


@pytest.mark.parametrize("engine", engine_ids())
@pytest.mark.parametrize("today", [date(2026, 11, 5), date(2026, 12, 13)])
def test_snapshot_invoices_get_the_same_outcome_from_the_live_engine(snap, engine, today):
    """Re-run a sample of the snapshot's invoices through the engine (the rules of today, the invoice text written for these
    dates) and compare fields, results and decisions with the stored rows. A difference means the snapshot is stale."""
    items = snap_mod.materialize(snap, today, at_evening(today), read_file=sample_bytes)
    sample = sample_of(items, snap)
    assert len(sample) >= 20
    assert {loads(i["run"]["fields"])["currency"] for i in sample if i["run"]["fields"]} >= {"SAR", "USD"}
    d = fresh(today, engine)
    wrong = []
    for it in sample:
        r = it["run"]
        rid = d.submit(r["filename"], r["blob"], None, "check", "rules")
        got = d.db.one("SELECT status, fields, results FROM runs WHERE id=?", (rid,))      # as stored, not as the API presents it
        got = dict(got, fields=loads(got["fields"]), results=loads(got["results"]))
        stored = r["status"]
        if it["live"]:
            want_engine = "needs_review"
        else:
            want_engine = "needs_review" if stored in ("approved_human", "rejected_human") else stored
        if got["status"] != want_engine:
            wrong.append((r["filename"], "status", got["status"], want_engine))
            continue
        if not it["live"]:
            for key in ("fields", "results"):
                if got[key] != loads(r[key]):
                    wrong.append((r["filename"], key))
        if want_engine == "needs_review" and stored in ("approved_human", "rejected_human"):
            final = d.decide_review(rid, "approve" if stored == "approved_human" else "reject", r["decision_by"], note=r["decision_note"] or "")
            if final["status"] != stored:
                wrong.append((r["filename"], "decision", final["status"], stored))
    assert not wrong, "the snapshot is stale, run py tools/build_demo_snapshot.py: " + str(wrong[:5])
    assert any(i["welcome"] for i in sample) and any(not i["welcome"] for i in sample)
    assert {i["file"] for i in snap["items"] if i["kind"] == "welcome"} == set(DEMO_SET)
