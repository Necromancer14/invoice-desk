"""The demo's finished history, stored once and loaded in one transaction.

Running 300-odd invoices through the engine on every cold start is slow on a small host and made the dashboard move while it
happened. So tools/build_demo_snapshot.py runs the whole demo plan through the real engine once and writes what came out
(runs with fields, extraction, results, decisions and traces, the matching audit rows and the copilot's proposals) to
data/demo_snapshot.json.gz. At the first demo sign-in the rows are inserted with their real dates in one transaction. Only
the invoices that wait for a person (the 6 review-queue samples) go through the live engine, so under the graph engine they
have real checkpoints and Approve resumes them.

Dates. The snapshot is built for a fixed anchor day. Loaded on another day it is moved by whole weeks (so the quiet
Fridays and Saturdays stay on Fridays and Saturdays): the invoice text is written again from its stored draft for the new
dates, and every ISO date in the stored fields, results and notes moves by the same number of days. The welcome samples are
real files with fixed text, so they keep their content and only get new received dates.

Staleness. The snapshot records a fingerprint of the rules, vendor master, purchase orders and the auto-approve setting it was
built with. A database that differs gets the live load instead. tests/test_demo_snapshot.py re-runs a sample of the
invoices through the engine and fails when fields, results or decisions differ; rebuild with
`py tools/build_demo_snapshot.py` when rules or the reader change.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import math
import re
import tempfile
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from pathlib import Path

from . import demo_history
from .db import dumps, loads
from .desk import Desk
from .samples import DEMO_SET, HISTORY_DAYS, demo_plan, sample_bytes

FORMAT = 1
ANCHOR = date(2026, 11, 5)          # the day the snapshot is built for (a Thursday)
DAYS = HISTORY_DAYS + 7             # six spare days, so a move by whole weeks still covers the last 90 days
PATH = Path(__file__).resolve().parents[2] / "data" / "demo_snapshot.json.gz"
UTC = timezone.utc

_ISO = re.compile(r"(?<!\d)20\d\d-\d\d-\d\d(?!\d)")        # a literal start, so the scan of long texts is quick
_QR_FIELD = re.compile(r'("qr_payload":\s*")([A-Za-z0-9+/=]+)(")')
_QR_DATE = re.compile(rb"(\d{4}-\d{2}-\d{2})(T\d{2}:\d{2}:\d{2}Z)")


# ----------------------------------------------------------------------------------------------------------- shifting
@lru_cache(maxsize=4096)
def _moved_date(iso: str, days: int) -> str:
    """One ISO date moved by `days`; text that only looks like a date (month 13) comes back unchanged. Cached: a snapshot
    holds a few hundred different dates and uses each of them over and over."""
    try:
        return (date(int(iso[:4]), int(iso[5:7]), int(iso[8:10])) + timedelta(days=days)).isoformat()
    except ValueError:
        return iso


def shift_text(text: str | None, days: int) -> str | None:
    """Move every ISO date in a piece of stored JSON or text by `days`, and the date inside a QR payload with it."""
    if not text or not days:
        return text

    def one(m: re.Match) -> str:
        return _moved_date(m[0], days)

    def qr(m: re.Match) -> str:
        import base64
        try:
            raw = base64.b64decode(m[2], validate=True)
        except ValueError:
            return m[0]
        raw = _QR_DATE.sub(lambda g: one(re.match(_ISO, g[1].decode())).encode() + g[2], raw)
        return m[1] + base64.b64encode(raw).decode("ascii") + m[3]
    if '"qr_payload"' in text:
        text = _QR_FIELD.sub(qr, text)
    return _ISO.sub(one, text)


def _stamp(s: str | None, delta: timedelta, now: datetime) -> str | None:
    """A stored timestamp moved by `delta`, never past the present."""
    if not s:
        return s
    return min(datetime.fromisoformat(s) + delta, now).isoformat(timespec="seconds")


def week_shift(today: date, anchor: date = ANCHOR) -> int:
    """Days to move the history by: a whole number of weeks, the smallest one that puts the anchor on or after today."""
    return 7 * math.ceil((today - anchor).days / 7)


# --------------------------------------------------------------------------------------------------- fingerprint
def fingerprint(desk: Desk) -> str:
    """What the stored outcomes depend on: the rules, the vendor master and purchase orders, and whether clean invoices
    are approved automatically."""
    rules = [[r["key"], r["name"], r["type"], r["params"], r["severity"], r["enabled"], r["message"]] for r in desk.rules()]
    vendors = sorted([v["name_en"], v["name_ar"], v["vat"], v["iban"], v["currency"], v["status"]] for v in desk.db.all("SELECT * FROM vendors"))
    pos = sorted([p["po_number"], p["vendor_name"], p["amount"], p["currency"], p["status"]] for p in desk.db.all("SELECT * FROM purchase_orders"))
    aliases = desk.db.one("SELECT COUNT(*) n FROM vendor_aliases")["n"]
    blob = json.dumps(dict(rules=rules, vendors=vendors, pos=pos, aliases=aliases, auto=desk.settings()["auto_approve"]),
                      sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


# ------------------------------------------------------------------------------------------------------------- file
def write(snap: dict, path: Path = PATH) -> None:
    raw = json.dumps(snap, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    with path.open("wb") as f, gzip.GzipFile(fileobj=f, mode="wb", compresslevel=9, mtime=0) as z:   # mtime 0: same bytes for same data
        z.write(raw)


def read(path: Path = PATH) -> dict | None:
    """The snapshot, or None when there is no file or it is of another format."""
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        return None
    snap = _read(str(path), mtime)
    return snap if snap.get("format") == FORMAT else None


@lru_cache(maxsize=2)
def _read(path: str, _mtime: int) -> dict:
    with gzip.open(path, "rb") as f:
        return json.loads(f.read().decode("utf-8"))


# ------------------------------------------------------------------------------------------------------------ build
def build(engine: str = "graph", path: Path | None = PATH, log=lambda s: None) -> dict:
    """Run the demo plan for the anchor day through the real engine on a scratch database and return the snapshot (written
    to `path` unless that is None). Default rules, demo vendor master, built-in reader."""
    end = datetime.combine(ANCHOR, time.min, tzinfo=UTC)
    plan = demo_plan(end, end + timedelta(hours=15), True, days=DAYS)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:    # Windows keeps the checkpoint file open a moment
        desk = Desk(str(Path(tmp) / "desk.sqlite"), today=ANCHOR, sync=True, seed_vendors=True, engine=engine)
        ids = desk.load_demo("system", plan, sample_bytes)
        runs = {r["id"]: r for r in desk.db.all("SELECT * FROM runs")}
        audit: dict[str, list] = {}
        for a in desk.db.all("SELECT * FROM audit WHERE target<>'' ORDER BY id"):
            audit.setdefault(a["target"], []).append(dict(ts=a["ts"], actor=a["actor"], action=a["action"], detail=a["detail"]))
        proposals: dict[int, list] = {}
        for p in desk.db.all("SELECT * FROM proposals ORDER BY id"):
            proposals.setdefault(p["run_id"], []).append({k: v for k, v in p.items() if k not in ("id", "run_id")})
        items = []
        for rid, p in zip(ids, plan):
            r = runs[rid]
            welcome = p["file"] in DEMO_SET
            by_person = r["status"] in ("approved_human", "rejected_human")
            item = dict(kind="welcome" if welcome else "history", file=p["file"], engine_status="needs_review" if by_person else r["status"],
                        # the four JSON columns stay as the text that was stored, so loading needs no parse and no dump
                        run=dict(status=r["status"], mode=r["mode"], fields=r["fields"], extraction=r["extraction"],
                                 results=r["results"], error=r["error"], decision_by=r["decision_by"],
                                 decision_note=r["decision_note"], final_fields=r["final_fields"], edited=r["edited"],
                                 created_at=r["created_at"], updated_at=r["updated_at"], decided_at=r["decided_at"],
                                 trace=loads(r["trace"], [])),
                        audit=audit.get(str(rid), []), proposals=proposals.get(rid, []))
            if not welcome:
                item.update(history_kind=p["kind"], issue=p["issue"], draft=p["draft"])
            items.append(item)
        snap = dict(format=FORMAT, anchor=ANCHOR.isoformat(), engine=engine, days=DAYS, fingerprint=fingerprint(desk),
                    counts=_counts(items), items=items)
        desk.db.conn.close()
        if desk._checkpointer is not None:
            desk._checkpointer.conn.close()
    if path is not None:
        write(snap, path)
    return snap


def _counts(items: list[dict]) -> dict:
    out: dict[str, int] = {}
    for it in items:
        out[it["run"]["status"]] = out.get(it["run"]["status"], 0) + 1
    return dict(sorted(out.items()), total=len(items))


# --------------------------------------------------------------------------------------------------------- loading
def materialize(snap: dict, today: date, now: datetime, history: bool = True, actor: str = "system", read_file=sample_bytes) -> list[dict]:
    """The snapshot's invoices as they would be stored today: each item has `run` (columns, JSON as text), `audit` and
    `proposals` rows, `live` (goes through the engine after the insert) and `welcome`. Dates are moved as the module doc
    says. Nothing is later than `now`; history older than the 90 days is left out."""
    anchor = date.fromisoformat(snap["anchor"])
    d = (today - anchor).days
    s = week_shift(today, anchor)
    out = []
    for idx, it in enumerate(snap["items"]):
        run = it["run"]
        created0 = datetime.fromisoformat(run["created_at"])
        hist = it["kind"] == "history"
        if hist:
            if not history:
                continue
            created = created0 + timedelta(days=s)
            if created.date() > today or created.date() < today - timedelta(days=HISTORY_DAYS - 1):
                continue
            blob = demo_history.render(it["draft"], date.fromisoformat(it["issue"]) + timedelta(days=s)).encode("utf-8")
            content = s
        else:
            created = created0 + timedelta(days=d)
            blob = read_file(it["file"])
            content = 0
        created = min(created, now - timedelta(minutes=5 + (idx * 37) % 86))   # nothing arrives in the future
        delta = created - created0
        # the welcome samples that wait for a person: their finished rows are stored like the rest, so the queue and every
        # figure are right from the first moment; the live engine then gives them real graph checkpoints (see load)
        live = not hist and it["engine_status"] == "needs_review" and not run["decision_by"]
        c = created.isoformat(timespec="seconds")
        trace = [dict(step, at=_stamp(step.get("at"), delta, now)) for step in run["trace"]]
        row = dict(filename=it["file"], content_type=_ctype(it["file"]), blob=blob, size=len(blob), mode=run["mode"], created_at=c,
                   status=run["status"], error=run["error"], decision_by=run["decision_by"], decision_note=run["decision_note"],
                   edited=run["edited"], updated_at=_stamp(run["updated_at"], delta, now), decided_at=_stamp(run["decided_at"], delta, now),
                   trace=dumps(trace), submitted_by=actor,
                   **{k: shift_text(run[k], content) for k in ("fields", "extraction", "results", "final_fields")})
        audits = [dict(a, ts=_stamp(a["ts"], delta, now), actor=actor if a["action"] == "run.submit" else a["actor"]) for a in it["audit"]]
        proposals = [dict(p, created_at=_stamp(p["created_at"], delta, now),
                          **{k: shift_text(p[k], content) for k in ("summary", "findings", "evidence", "steps", "recommendation")})
                     for p in it["proposals"]]
        out.append(dict(run=row, audit=audits, proposals=proposals, live=live, welcome=not hist, kind=it.get("history_kind")))
    out.sort(key=lambda x: x["run"]["created_at"])
    return _thin_welcome_days(out, snap, today, s - d)


def _thin_welcome_days(items: list[dict], snap: dict, today: date, slack: int) -> list[dict]:
    """The generator makes room for the welcome samples: on each of the 7 days they fall on, it makes that many fewer
    history invoices, so those days are no taller than the days around them. Moving the history by whole weeks can leave the
    quiet days up to 6 days away from the days the welcome samples land on (`slack`: how far). Take the difference out of
    the history on each day, clean invoices first and the latest first, so no day is taller than it was planned to be."""
    anchor = date.fromisoformat(snap["anchor"])
    made_room = {}                                        # frame day (days back from the anchor) -> history left out for the welcome set
    for it in snap["items"]:
        if it["kind"] == "welcome":
            back = (anchor - datetime.fromisoformat(it["run"]["created_at"]).date()).days
            made_room[back] = made_room.get(back, 0) + 1
    drop: set[int] = set()
    for i in range(7):
        day = today - timedelta(days=i)
        welcome = sum(1 for x in items if x["welcome"] and datetime.fromisoformat(x["run"]["created_at"]).date() == day)
        excess = welcome - made_room.get(i + slack, 0)    # room this real day already has: the frame day that now falls on it
        if excess <= 0:
            continue
        history = [n for n, x in enumerate(items) if not x["welcome"] and datetime.fromisoformat(x["run"]["created_at"]).date() == day]
        history.sort(key=lambda n: (items[n]["kind"] != "clean", -n))
        drop.update(history[:excess])
    return [x for n, x in enumerate(items) if n not in drop]


def _ctype(name: str) -> str:
    from .extractors import guess_type
    return guess_type(name, None)


def insert(desk: Desk, items: list[dict]) -> list[int]:
    """Store materialised items in one transaction and return their run ids in date order."""
    version = desk.rules_version()
    ids = []
    with desk.db.transaction():
        for it in items:
            r = it["run"]
            cur = desk.db.run(
                "INSERT INTO runs(filename,content_type,blob,source,size,status,mode,fields,extraction,results,rules_version,error,"
                "decision_by,decision_note,final_fields,edited,decided_at,created_at,updated_at,submitted_by,trace) "
                "VALUES(?,?,?,'upload',?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (r["filename"], r["content_type"], r["blob"], r["size"], r["status"], r["mode"], r["fields"], r["extraction"],
                 r["results"], version, r["error"], r["decision_by"], r["decision_note"], r["final_fields"],
                 r["edited"], r["decided_at"], r["created_at"], r["updated_at"], r["submitted_by"], r["trace"]))
            rid = cur.lastrowid
            ids.append(rid)
            it["id"] = rid
            for a in it["audit"]:
                desk.db.run("INSERT INTO audit(ts,actor,action,target,detail) VALUES(?,?,?,?,?)",
                            (a["ts"], a["actor"], a["action"], str(rid), a["detail"]))
            for p in it["proposals"]:
                desk.db.run("INSERT INTO proposals(run_id,mode,model,recommendation,summary,findings,evidence,steps,finished,tokens_in,"
                            "tokens_out,requested_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (rid, p["mode"], p["model"], p["recommendation"], p["summary"], p["findings"], p["evidence"], p["steps"],
                             p["finished"], p["tokens_in"], p["tokens_out"], p["requested_by"], p["created_at"]))
    return ids


def load(desk: Desk, actor: str, history: bool = True, snap: dict | None = None, read_file=sample_bytes) -> dict | None:
    """Load the demo from the snapshot. Returns {ids, welcome} (run ids in date order, and the welcome set's), or None when
    there is no usable snapshot for this database (none built, another format, or rules, vendors or settings that differ from
    the ones it was built with): the caller then loads the plan through the engine instead.
    The runs that wait for a person are stored finished, like the others, so the queue and the figures are final from the
    first moment. Under the graph engine the live engine then reads those few invoices again in the background and parks
    each at human_review (Desk.adopt_for_graph), so they have real checkpoints and Approve resumes them. That changes
    nothing that is counted or shown, and an Approve that comes before it is done waits for it."""
    snap = snap or read()
    if snap is None:
        return None
    if not desk.db.one("SELECT id FROM runs WHERE source='upload' LIMIT 1"):
        desk._restore_default_rules()                       # a fresh load is checked with the default rules, as the live load does
    if snap.get("fingerprint") != fingerprint(desk):
        return None
    items = materialize(snap, desk._today(), desk._now_dt(), history, actor, read_file)
    ids = insert(desk, items)
    live = [it["id"] for it in items if it["live"]]
    if desk.engine == "graph":
        desk.expect_threads(live)                           # before returning, so an early Approve knows to wait
        if desk.sync:
            for rid in live:
                desk.adopt_for_graph(rid)
        else:
            for rid in live:
                desk.pool.submit(desk.adopt_for_graph, rid)
    return dict(ids=ids, welcome=[it["id"] for it in items if it["welcome"]], live=live)
