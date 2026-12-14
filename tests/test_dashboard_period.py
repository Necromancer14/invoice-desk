"""Demo history (sample invoices dated over 90 days), period figures for the dashboard, and the activity feed."""
import re
from collections import Counter
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from invoice_desk.api import create_app
from invoice_desk.desk import Desk, DeskError
from invoice_desk.evaluation import SAMPLES
from invoice_desk.samples import DEMO_REVIEWERS, DEMO_SET, demo_plan, load_answers, sample_bytes
from invoice_desk.db import dumps, loads
from conftest import GOOD, TODAY


def backdate(desk, rid: int, at: datetime, decided_after: timedelta | None = None) -> None:
    """Test helper: make a run, its trace and its audit rows look as if it was received at `at`. The app never does this
    (a run's created_at is set when it is stored); the tests use it to build a run on a given day quickly."""
    r = desk.db.one("SELECT created_at, decided_at, trace FROM runs WHERE id=?", (rid,))
    shift = at - datetime.fromisoformat(r["created_at"])

    def moved(stamp):
        return (datetime.fromisoformat(stamp) + shift).isoformat(timespec="seconds") if stamp else stamp
    human = min(at + decided_after, desk._now_dt()).isoformat(timespec="seconds") if decided_after is not None else None
    trace = loads(r["trace"], []) or []
    for step in trace:
        step["at"] = human if human and step.get("step") == "human review" else moved(step.get("at"))
    decided = human or moved(r["decided_at"])
    desk.db.run("UPDATE runs SET created_at=?, updated_at=?, decided_at=?, trace=? WHERE id=?",
                (at.isoformat(timespec="seconds"), decided or at.isoformat(timespec="seconds"), decided, dumps(trace), rid))
    for a in desk.db.all("SELECT id, ts, action FROM audit WHERE target=? AND (action LIKE 'run.%' OR action LIKE 'review.%')", (str(rid),)):
        desk.db.run("UPDATE audit SET ts=? WHERE id=?", (human if human and a["action"].startswith("review.") else moved(a["ts"]), a["id"]))


END = datetime(2026, 11, 5, tzinfo=timezone.utc)
NOW = datetime(2026, 11, 5, 15, 0, tzinfo=timezone.utc)
ANSWERS = {i["file"]: i for i in load_answers()["invoices"]}


class SteppingClock:
    """A clock that never reads the real time: it starts at a fixed moment and moves on one second at every read, so
    two reads are always different seconds. Code that takes two readings for one event shows up here every time,
    not once in a few hundred runs when the real clock happens to cross a second."""
    def __init__(self, start: datetime):
        self.moment = start

    def __call__(self) -> datetime:
        self.moment += timedelta(seconds=1)
        return self.moment


CLOCK_START = datetime(2026, 11, 6, 12, 0, tzinfo=timezone.utc)          # after the plan's NOW, like the real clock is


@pytest.fixture(scope="module")
def demo():
    d = Desk(":memory:", today=TODAY, sync=True, seed_vendors=True, clock=SteppingClock(CLOCK_START))
    plan = demo_plan(END, NOW)
    ids = d.load_demo("demo-admin", plan, sample_bytes)
    return d, plan, ids


def totals_by_day(plan):
    """Invoices per calendar day in the plan, the welcome set included."""
    return Counter(p["at"].date() for p in plan)


def test_history_is_generated_with_unique_invoice_numbers_that_are_not_the_welcome_set():
    plan = demo_plan(END, NOW)
    hist = [p for p in plan if p["file"] not in DEMO_SET]
    assert len(hist) > 250 and all(p["blob"] for p in hist)
    text = [p["blob"].decode("utf-8") for p in hist]
    numbers = [re.search(r"(?:Invoice No|رقم الفاتورة): (\S+)", t).group(1) for t in text]
    assert len(set(numbers)) == len(numbers)
    welcome = {re.search(r"(?:Invoice No|رقم الفاتورة): (\S+)", (SAMPLES / n).read_text(encoding="utf-8")).group(1)
               for n in DEMO_SET if n.endswith(".txt")}
    assert not welcome & set(numbers)
    assert any("فاتورة ضريبية" in t for t in text) and any(t.startswith("TAX INVOICE") for t in text)   # both languages


def test_daily_volume_is_3_to_8_on_working_days_fewer_at_the_weekend_and_rising():
    plan = demo_plan(END, NOW)
    days = totals_by_day(plan)
    every = [END.date() - timedelta(days=b) for b in range(90)]
    assert all(days[d] >= 1 for d in every), "a day with no invoice at all"          # no empty days in any chart
    working = [days[d] for d in every if d.weekday() not in (4, 5)]                    # Friday and Saturday are the weekend
    weekend = [days[d] for d in every if d.weekday() in (4, 5)]
    assert min(working) >= 3 and max(working) <= 8
    assert sum(weekend) / len(weekend) < 0.5 * sum(working) / len(working)
    older = [days[d] for d in every[60:] if d.weekday() not in (4, 5)]
    newer = [days[d] for d in every[:30] if d.weekday() not in (4, 5)]
    assert sum(newer) / len(newer) > sum(older) / len(older)                           # a gentle rise
    last_week = [days[d] for d in every[:7]]
    assert max(last_week) <= 8                                                         # the welcome set does not make a hump


def test_plan_is_in_date_order_inside_90_days_and_never_in_the_future():
    plan = demo_plan(END, NOW)
    ats = [p["at"] for p in plan]
    assert ats == sorted(ats) and max(ats) <= NOW
    first_day = (END - timedelta(days=89)).date()
    assert min(ats).date() >= first_day
    welcome = [p for p in plan if p["file"] in DEMO_SET]
    assert len(welcome) == 20 and all(p["decide"] is None for p in welcome)
    assert all((END.date() - p["at"].date()).days <= 6 for p in welcome)
    waiting = [p for p in welcome if ANSWERS[p["file"]]["expected_status"] == "needs_review"]
    assert all((END.date() - p["at"].date()).days <= 1 for p in waiting)
    history = [p for p in plan if p["file"] not in DEMO_SET]
    assert all(0 <= (END.date() - p["at"].date()).days <= 89 for p in history)
    assert {p["decide"]["actor"] for p in history} == set(DEMO_REVIEWERS)
    assert demo_plan(END, NOW) == plan                                   # the same every time
    assert len(demo_plan(END, NOW, history=False)) == 20


def test_plan_stays_before_now_early_in_the_day():
    early = END + timedelta(hours=1)                                     # 04:00 in Riyadh, before working hours
    assert max(p["at"] for p in demo_plan(END, early)) <= early


def test_demo_load_keeps_the_welcome_mix_and_decides_the_history(demo):
    d, plan, ids = demo
    runs = {i: d.get_run(i) for i in ids}
    welcome = Counter(runs[i]["status"] for i, p in zip(ids, plan) if p["file"] in DEMO_SET)
    assert welcome == {"approved": 11, "needs_review": 6, "rejected": 3}
    history = [runs[i] for i, p in zip(ids, plan) if p["file"] not in DEMO_SET]
    assert not any(r["status"] in ("needs_review", "queued", "processing") for r in history)
    people = [r for r in history if r["status"] in ("approved_human", "rejected_human")]
    assert people and {r["decision_by"] for r in people} <= set(DEMO_REVIEWERS)
    assert all(r["decision_note"] for r in people if r["status"] == "rejected_human")
    for r in people:                                                     # a person never approves an unreadable invoice
        if r["status"] == "approved_human":
            assert r["fields"]["seller_name"] and r["fields"]["total"] is not None
    assert len(d.review_queue()) == 6


def test_history_mix_is_half_automatic_a_third_by_a_person_and_a_few_rejected(demo):
    d, plan, ids = demo
    hist = [(p, d.get_run(i)) for i, p in zip(ids, plan) if p["file"] not in DEMO_SET]

    def share(*statuses):
        return sum(1 for _, r in hist if r["status"] in statuses) / len(hist)
    assert 0.45 <= share("approved") <= 0.62
    assert 0.25 <= share("approved_human") <= 0.42
    assert 0.05 <= share("rejected", "rejected_human") <= 0.18
    # each kind of invoice ends where its defect says it should
    ends = {"clean": {"approved"}, "bad_vat": {"rejected"}, "vat_rate": {"rejected"}, "totals": {"rejected"}}
    for p, r in hist:
        assert r["status"] in ends.get(p["kind"], {"approved_human", "rejected_human"}), (p["kind"], r["status"], p["file"])
    assert {p["kind"] for p, _ in hist} >= {"clean", "high_value", "unknown_vendor", "foreign", "iban_changed", "qr_mismatch", "bad_vat"}


def test_demo_comparisons_are_believable_at_7_and_30_days(demo):
    """Counts and values against the window before stay within a believable range, so no tile needs a huge percentage."""
    d, _, _ = demo
    for days in (7, 30):
        c, b = (d.stats("upload", days)["period"][k] for k in ("current", "previous"))
        for now, before in ((c["received"], b["received"]), (c["value"]["approved"], b["value"]["approved"]),
                            (c["value"]["rejected"], b["value"]["rejected"])):
            assert before > 0 and 0.2 < now / before < 5, (days, now, before)
    # 90 days has no window before it: the portal says "no earlier figures" there
    assert d.stats("upload", 90)["period"]["previous"]["received"] == 0


def test_demo_runs_carry_their_planned_dates(demo):
    d, plan, ids = demo
    created = []
    for rid, p in zip(ids, plan):
        r = d.get_run(rid)
        assert r["created_at"] == p["at"].isoformat(timespec="seconds")
        assert r["trace"][0]["at"] == r["created_at"]
        if r["status"] in ("approved_human", "rejected_human"):
            assert r["created_at"] < r["decided_at"] and r["trace"][-1]["at"] == r["decided_at"]
        elif r["decided_at"]:
            assert r["decided_at"][:10] == r["created_at"][:10]
        created.append(r["created_at"])
    assert created == sorted(created)                                    # ids follow dates
    reviews = [a for a in d.audit_log(1000) if a["action"].startswith("review.")]
    assert reviews and all(a["ts"] == d.get_run(int(a["target"]))["decided_at"] for a in reviews)
    submits = [a for a in d.audit_log(1000) if a["action"] == "run.submit"]
    assert all(a["ts"] == d.get_run(int(a["target"]))["created_at"] for a in submits)


def test_one_event_is_one_moment_whatever_the_clock_does():
    """created_at and the run.submit audit row, the outcome and its audit row, a decision and its trace step and audit row:
    each pair is a single reading of the clock. With a clock that moves a second at every read, two readings would differ."""
    d = Desk(":memory:", today=TODAY, sync=True, clock=SteppingClock(CLOCK_START))
    d.update_settings({"auto_approve": "false"}, "a")                      # so a clean invoice waits for a person
    rid = d.submit("a.txt", GOOD.encode(), "text/plain", "r")
    run = d.get_run(rid)
    assert run["status"] == "needs_review"
    at = {a["action"]: a["ts"] for a in d.audit_log(100) if a["target"] == str(rid)}
    assert run["created_at"] == at["run.submit"] and run["decided_at"] is None
    assert run["updated_at"] == at["run.decision"]
    done = d.review(rid, "approve", "noura", note="ok")
    assert done["decided_at"] == done["updated_at"] == done["trace"][-1]["at"]
    assert done["decided_at"] == next(a["ts"] for a in d.audit_log(100) if a["action"] == "review.approve")
    d.update_settings({"auto_approve": "true"}, "a")
    auto = d.submit("b.txt", GOOD.replace("ACM-2026-0001", "ACM-2026-0002").encode(), "text/plain", "r")
    row = d.get_run(auto)
    assert row["status"] == "approved" and row["decided_at"] == row["updated_at"]
    assert row["decided_at"] == next(a["ts"] for a in d.audit_log(100) if a["target"] == str(auto) and a["action"] == "run.decision")


def test_period_figures_and_previous_window(demo):
    d, plan, ids = demo
    p30 = d.stats("upload", 30)["period"]
    assert (p30["days"], p30["start"], p30["end"]) == (30, "2026-10-07", "2026-11-05")
    month = sum(1 for p in plan if (END.date() - p["at"].date()).days < 30)
    assert p30["current"]["received"] == month and p30["previous"]["received"] > 0   # the history reaches back past the first 30 days
    assert len(p30["series"]) == 30 and p30["series"][-1]["day"] == "2026-11-05"
    p90 = d.stats("upload", 90)["period"]
    assert p90["current"]["received"] == len(ids) and p90["previous"]["received"] == 0
    by = Counter()
    for x in p90["series"]:
        by.update({k: x[k] for k in ("auto", "person", "review", "rejected")})
    c = p90["current"]
    assert by["auto"] == c["approved"] and by["person"] == c["approved_human"] and by["review"] == c["waiting"] == 6
    assert by["rejected"] == c["rejected"] and sum(by.values()) == c["received"]
    assert c["avg_time_to_review_s"] and c["avg_time_to_review_s"] > 0
    p7 = d.stats("upload", 7)["period"]
    week = sum(1 for p in plan if (END.date() - p["at"].date()).days < 7)
    assert week > 20 and p7["current"]["received"] == week and p7["previous"]["received"] > 0
    assert p7["current"]["approved_human"] + p7["current"]["rejected"] > 0       # the last week has decisions too
    assert p7["current"]["avg_time_to_review_s"] is not None
    assert p7["waiting_count"] == 6 and len(p7["waiting"]) == 5
    assert [w["id"] for w in p7["waiting"]] == sorted(w["id"] for w in p7["waiting"])
    assert p7["waiting"][0]["created_at"] <= p7["waiting"][-1]["created_at"]
    assert p7["waiting_value"] == round(sum(w["total"] for w in d.review_queue() if w["currency"] == "SAR"), 2)
    assert p7["high_risk"] == sum(1 for w in d.review_queue() if w["high_risk"])


def test_money_is_summed_in_sar_and_other_currencies_are_counted(desk):
    desk.submit("a.txt", GOOD.encode(), "text/plain", "r")
    usd = GOOD.replace("ACM-2026-0001", "ACM-2026-0002").replace("Currency: SAR", "Currency: USD").replace(" SAR", " USD")
    desk.submit("b.txt", usd.encode(), "text/plain", "r")
    p = desk.stats("upload", 7)["period"]
    assert p["current"]["value"]["approved"] == 1150.0
    assert p["current"]["other_currency"] == 1


def test_due_soon_counts_approved_invoices_due_within_a_week(desk):
    soon = GOOD.replace("Due Date: 2026-11-01", "Due Date: 2026-11-09")
    late = GOOD.replace("ACM-2026-0001", "ACM-2026-0003").replace("Due Date: 2026-11-01", "Due Date: 2026-12-20")
    desk.submit("a.txt", soon.encode(), "text/plain", "r")
    desk.submit("b.txt", late.encode(), "text/plain", "r")
    due = desk.stats("upload", 30)["period"]["due_soon"]
    assert due == {"count": 1, "value": 1150.0, "other_currency": 0}


def test_today_is_drawn_by_the_hour_against_yesterday(desk):
    today = desk.submit("a.txt", GOOD.encode(), "text/plain", "r")
    backdate(desk,today, datetime(2026, 11, 5, 9, 30, tzinfo=timezone.utc))
    yesterday = desk.submit("b.txt", GOOD.replace("ACM-2026-0001", "ACM-2026-0002").encode(), "text/plain", "r")
    backdate(desk,yesterday, datetime(2026, 11, 4, 15, 0, tzinfo=timezone.utc))
    p = desk.stats("upload", 1)["period"]
    assert (p["days"], p["start"], p["end"]) == (1, "2026-11-05", "2026-11-05")
    assert p["current"]["received"] == 1 and p["previous"]["received"] == 1
    assert len(p["series"]) == 24 and p["series"][0]["day"] == "2026-11-05T00:00:00+03:00"   # the Riyadh day, 00:00 to 23:00
    hour = {x["day"]: x for x in p["series"]}["2026-11-05T12:00:00+03:00"]                   # 09:30 UTC is 12:30 in Riyadh
    assert hour["auto"] == 1 and hour["value"] == 1150.0
    assert sum(x["auto"] for x in p["series"]) == 1


def test_today_starts_at_riyadh_midnight_and_compares_the_same_hours_yesterday(desk):
    utc = timezone.utc
    clock_now = datetime(2026, 11, 5, 9, 0, tzinfo=utc)                                       # 12:00 in Riyadh
    desk.clock = lambda: clock_now
    def put(n, at):
        r = desk.submit("a.txt", GOOD.replace("ACM-2026-0001", f"ACM-2026-{n:04d}").encode(), "text/plain", "r")
        backdate(desk,r, at)
    put(11, datetime(2026, 11, 4, 20, 59, tzinfo=utc))   # 23:59 on the 4th in Riyadh: yesterday, after the same hour
    put(12, datetime(2026, 11, 4, 21, 0, tzinfo=utc))    # 00:00 on the 5th in Riyadh: today
    put(13, datetime(2026, 11, 4, 5, 0, tzinfo=utc))     # 08:00 yesterday: inside the same hours
    put(14, datetime(2026, 11, 4, 12, 0, tzinfo=utc))    # 15:00 yesterday: after 12:00, left out of the comparison
    p = desk.stats("upload", 1)["period"]
    assert p["current"]["received"] == 1
    assert p["previous"]["received"] == 1
    assert p["series"][0]["auto"] == 1 and len(p["series"]) == 24
    assert all(x["auto"] == 0 for x in p["series"][1:])
    assert len(p["spark"]) == 13                                                                # 00:00 to 12:00, up to now


def test_spark_buckets_follow_the_period_and_add_up(demo):
    """Today by the hour, 7 and 30 days by the day, 90 days by the week; every invoice and every SAR is in one bucket."""
    d, plan, ids = demo
    size = {1: 24, 7: 7, 30: 30, 90: 13}
    for days, n in size.items():
        p = d.stats("upload", days)["period"]
        s = p["spark"]
        assert len(s) == n and [x["at"] for x in s] == sorted(x["at"] for x in s)
        assert sum(x["received"] for x in s) == p["current"]["received"]
        assert round(sum(x["approved"] for x in s), 2) == p["current"]["value"]["approved"]
        assert round(sum(x["rejected"] for x in s), 2) == p["current"]["value"]["rejected"]
        assert all(x["approved"] >= 0 and x["rejected"] >= 0 and x["waiting"] >= 0 for x in s)
    assert d.stats("upload", 1)["period"]["spark"][0]["at"] == "2026-11-05T00:00:00+03:00"
    assert [x["at"] for x in d.stats("upload", 7)["period"]["spark"]][::6] == ["2026-10-30", "2026-11-05"]
    weeks = [x["at"] for x in d.stats("upload", 90)["period"]["spark"]]
    assert weeks[0] == "2026-08-08" and weeks[-1] == "2026-10-30" and weeks[-2] == "2026-10-23"   # 7-day buckets ending today


def test_demo_history_gives_7_and_30_days_something_to_compare_with(demo):
    d, _, _ = demo
    for days in (7, 30):
        p = d.stats("upload", days)["period"]
        assert p["previous"]["received"] > 0, days
        assert p["previous"]["value"]["approved"] > 0 and p["previous"]["value"]["rejected"] > 0, days
        assert p["queue_value"]["before"] > 0, days
        assert p["queue_value"]["now"] == p["waiting_value"] > 0


def test_waiting_value_is_the_open_queue_at_the_end_of_each_bucket(desk):
    desk.update_settings({"auto_approve": "false"}, "a")                       # so clean invoices wait for a person
    utc = timezone.utc
    first = desk.submit("a.txt", GOOD.encode(), "text/plain", "r")
    desk.review(first, "approve", "noura")
    backdate(desk,first, datetime(2026, 11, 3, 10, 0, tzinfo=utc), timedelta(hours=30))   # waited from 3 Nov 10:00 to 4 Nov 16:00
    second = desk.submit("b.txt", GOOD.replace("ACM-2026-0001", "ACM-2026-0002").encode(), "text/plain", "r")
    backdate(desk,second, datetime(2026, 11, 5, 8, 0, tzinfo=utc))                          # still waiting
    p = desk.stats("upload", 7)["period"]
    by_day = {x["at"]: x["waiting"] for x in p["spark"]}
    assert by_day == {"2026-10-30": 0, "2026-10-31": 0, "2026-11-01": 0, "2026-11-02": 0, "2026-11-03": 1150.0,
                      "2026-11-04": 0, "2026-11-05": 1150.0}                        # a snapshot, not new arrivals
    assert p["queue_value"] == {"now": 1150.0, "before": 0}
    assert [x["received"] for x in p["spark"]] == [0, 0, 0, 0, 1, 0, 1]
    hours = desk.stats("upload", 1)["period"]["spark"]
    assert hours[10]["waiting"] == 0 and hours[11]["waiting"] == 1150.0 and hours[23]["waiting"] == 1150.0   # 08:00 UTC is 11:00 in Riyadh


def test_weekly_buckets_cut_the_oldest_to_the_period(desk):
    utc = timezone.utc
    near = desk.submit("a.txt", GOOD.encode(), "text/plain", "r")
    backdate(desk,near, datetime(2026, 11, 4, 9, 0, tzinfo=utc))
    far = desk.submit("b.txt", GOOD.replace("ACM-2026-0001", "ACM-2026-0002").encode(), "text/plain", "r")
    backdate(desk,far, datetime(2026, 8, 10, 9, 0, tzinfo=utc))
    s = desk.stats("upload", 90)["period"]["spark"]
    assert len(s) == 13 and (s[0]["at"], s[-1]["at"]) == ("2026-08-08", "2026-10-30")
    assert (s[0]["received"], s[-1]["received"], sum(x["received"] for x in s)) == (1, 1, 2)
    assert s[0]["approved"] == s[-1]["approved"] == 1150.0


def test_period_has_no_insight_block(desk):
    desk.submit("a.txt", GOOD.encode(), "text/plain", "r")
    assert "insight" not in desk.stats("upload", 7)["period"]


def test_period_must_be_today_7_30_or_90(desk, auth):
    with pytest.raises(DeskError):
        desk.stats("upload", 14)
    assert "period" not in desk.stats("upload")
    c = TestClient(create_app(desk, auth))
    v = {"Authorization": "Bearer " + c.post("/api/auth/demo", json={"role": "viewer"}).json()["token"]}
    assert c.get("/api/stats?days=14", headers=v).status_code == 400
    assert c.get("/api/stats?days=90", headers=v).json()["period"]["days"] == 90
    assert c.get("/api/stats?days=1", headers=v).json()["period"]["days"] == 1


def test_activity_shows_what_people_did_newest_first(demo, auth):
    d, _, _ = demo
    rows = d.activity(50)
    assert rows and all(a["action"] in Desk.ACTIVITY for a in rows)
    assert [a["ts"] for a in rows] == sorted((a["ts"] for a in rows), reverse=True)
    reviews = [a for a in rows if a["action"].startswith("review.")]
    assert reviews and all(a["run"] and "seller_name" in a["run"] and a["run"]["filename"] for a in reviews)
    assert len(d.activity(3)) == 3
    c = TestClient(create_app(d, auth))
    v = {"Authorization": "Bearer " + c.post("/api/auth/demo", json={"role": "viewer"}).json()["token"]}
    assert len(c.get("/api/activity?limit=4", headers=v).json()) == 4
    assert c.get("/api/activity").status_code == 401


def test_api_demo_load_with_history(auth):
    d = Desk(":memory:", today=TODAY, sync=True, seed_vendors=True)
    c = TestClient(create_app(d, auth, rate_limit=1000))
    r = {"Authorization": "Bearer " + c.post("/api/auth/demo", json={"role": "reviewer"}).json()["token"]}
    body = c.post("/api/samples/demo", headers=r).json()
    assert len(body["welcome"]) == 20 and len(body["ids"]) > 250       # from the snapshot: 90 days of history and the welcome set
    assert set(body["welcome"]) <= set(body["ids"])
    assert d.stats("upload")["review_queue"] == 6
    assert d.activity(1)[0]["action"] == "demo.samples"
    assert date.fromisoformat(d.list_runs(limit=1)["items"][0]["created_at"][:10]) <= TODAY
