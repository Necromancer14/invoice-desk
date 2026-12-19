"""FastAPI app. Roles: viewer reads, reviewer uploads and decides, admin edits rules and settings."""
from __future__ import annotations

import os
import threading
import time
from collections import defaultdict, deque
from datetime import date, datetime, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__, demo_snapshot
from .auth import Auth, AuthError, allows
from .db import dumps, loads
from .desk import MAX_BYTES, Desk, DeskError
from .agent import investigate
from .evaluation import ai_history, evaluate, evaluate_ai, evaluate_copilot_ai, evaluated_ids, save_ai_rows
from .guidance.service import Guidance, GuidanceError
from .providers import ProviderError, build_extractor, build_tool_chat, public_providers
from .rules import HELP_FUNCS, RULE_TYPES
from .samples import DEMO_SET, demo_plan, list_samples, sample_bytes
from .schema import FIELDS

WEB_DIST = Path(__file__).resolve().parents[2] / "web" / "dist"
RECORDED = Path(__file__).resolve().parents[2] / "data" / "recorded"


class RateLimiter:
    def __init__(self, limit: int, window: float = 60.0):
        self.limit, self.window, self.hits, self.lock = limit, window, defaultdict(deque), threading.Lock()

    def check(self, key: str) -> None:
        now = time.time()
        with self.lock:
            q = self.hits[key]
            while q and q[0] < now - self.window:
                q.popleft()
            if len(q) >= self.limit:
                raise HTTPException(429, "too many requests, slow down a little")
            q.append(now)


SAMPLE_TEXT = "TAX INVOICE\nInvoice No: T-1\nIssue Date: 2026-10-01\nSeller: Test Co\nSeller VAT No: 300000000000003\nCurrency: SAR\nSubtotal: 1,000.00 SAR\nVAT (15%): 150.00 SAR\nTotal (including VAT): 1,150.00 SAR\n"


class Review(BaseModel):
    decision: str
    note: str = ""
    edits: dict = {}


class VendorIn(BaseModel):
    name_en: str = ""
    name_ar: str = ""
    vat: str = ""
    iban: str = ""
    currency: str = "SAR"
    status: str = "approved"


class RuleIn(BaseModel):
    key: str = ""
    name: str
    type: str
    params: dict = {}
    severity: str
    enabled: bool = True
    message: str = ""
    note: str = ""


def llm_from(request: Request) -> dict | None:
    """The browser sends its AI choice per request. Nothing here is stored."""
    h = request.headers
    if not h.get("x-llm-provider"):
        return None
    return dict(provider=h.get("x-llm-provider", ""), key=h.get("x-llm-key", ""), model=h.get("x-llm-model", ""))


def _int(body: dict, key: str, default: int, lo: int, hi: int) -> int:
    try:
        v = int(body.get(key, default))
    except (TypeError, ValueError):
        raise HTTPException(400, f"{key} must be a whole number") from None
    if not lo <= v <= hi:
        raise HTTPException(400, f"{key} must be between {lo} and {hi}")
    return v


def create_app(desk: Desk | None = None, auth: Auth | None = None, rate_limit: int = 40, eval_transport=None,
               agent_transport=None, demo_autoload: bool = False, guidance: Guidance | None = None) -> FastAPI:
    """eval_transport: an httpx transport for the AI evaluation's provider calls (tests use a fake one).
    agent_transport: the same for the review copilot's Gemini calls, in the review panel and its evaluation.
    guidance: the "Ask the rules" service; by default one is built on first use from the environment (INVOICE_DESK_EMBED,
    INVOICE_DESK_GUIDANCE_INDEX).
    demo_autoload: in demo mode, the first demo sign-in loads the welcome sample set if there are no runs yet."""
    desk = desk or Desk(os.environ.get("INVOICE_DESK_DB", ":memory:"), seed_vendors=True,
                        workers=max(1, int(os.environ.get("INVOICE_DESK_WORKERS") or 2)))
    auth = auth or Auth()
    limiter = RateLimiter(rate_limit)
    app = FastAPI(title="invoice-desk", version=__version__,
                  description="Saudi e-invoice intake: extraction, rules-as-data validation, human review, audit.")
    app.state.desk, app.state.auth = desk, auth
    jobs: dict[str, dict] = {}

    def need(role: str):
        def dep(authorization: str | None = Header(default=None)):
            try:
                user = auth.verify((authorization or "").removeprefix("Bearer ").strip() or None)
            except AuthError as exc:
                raise HTTPException(401, str(exc)) from exc
            if not allows(user["role"], role):
                raise HTTPException(403, f"needs the {role} role")
            return user
        return dep

    @app.exception_handler(DeskError)
    async def _desk_error(_: Request, exc: DeskError):
        return JSONResponse({"detail": str(exc)}, status_code=exc.status)

    # ---------------------------------------------------------------- session
    @app.get("/api/health")
    def health():
        # resets_on_restart: the data is gone after a restart. True for an in-memory database, and for a host whose disk is
        # replaced with the container (INVOICE_DESK_EPHEMERAL=1, set in the Dockerfile)
        ephemeral = desk.db.in_memory or os.environ.get("INVOICE_DESK_EPHEMERAL", "").strip() in ("1", "true", "yes")
        return dict(ok=True, version=__version__, demo=auth.demo, in_memory=desk.db.in_memory, engine=desk.engine,
                    resets_on_restart=ephemeral, guidance=guidance_service().health())

    # ---------------------------------------------------------------- guidance ("Ask the rules")
    guidance_lock = threading.Lock()

    def guidance_service() -> Guidance:
        with guidance_lock:
            if not hasattr(app.state, "guidance"):
                app.state.guidance = guidance or Guidance(transport=agent_transport)
            return app.state.guidance

    @app.get("/api/guidance/status")
    def guidance_status(user=Depends(need("viewer"))):
        return guidance_service().status()

    @app.get("/api/guidance/ask")
    def guidance_ask(request: Request, q: str = "", lang: str | None = None, k: int = 5, mode: str = "auto", ai: bool = False,
                     user=Depends(need("viewer"))):
        limiter.check("guidance:" + user["sub"])
        try:
            out = guidance_service().ask(q, lang=lang, k=k, mode=mode, llm=llm_from(request), ai=ai)
        except GuidanceError as exc:
            raise HTTPException(400, str(exc)) from exc
        # The question itself is never written down: only its length, its language, how it was answered and how many passages.
        desk.audit(user["sub"], "guidance.search", "", f"length={len(' '.join(q.split()))} lang={out['lang']} "
                                                       f"mode={out['mode']}/{out['answer_mode']} results={len(out['passages'])}")
        return out

    @app.get("/api/guidance/groups")
    def guidance_groups(request: Request, q: str = "", k: int = 3, user=Depends(need("viewer"))):
        """The portal's panel: passages in two groups (the desk's rules, ZATCA guidance), each ranked on its own."""
        limiter.check("guidance:" + user["sub"])
        try:
            out = guidance_service().search_groups(q, k=k, llm=llm_from(request), mark=True)
        except GuidanceError as exc:
            raise HTTPException(400, str(exc)) from exc
        desk.audit(user["sub"], "guidance.search", "", f"length={len(' '.join(q.split()))} lang={out['lang']} mode=groups "
                                                       f"results={sum(len(g['passages']) for g in out['groups'])}")
        return out

    def load_demo_data(actor: str, history: bool) -> tuple[list[int], list[int]]:
        """The demo's invoices: the stored snapshot when it fits this database (finished rows in one transaction, only the
        review queue goes through the engine), otherwise the plan through the engine. Returns (run ids, welcome set ids)."""
        loaded = None if os.environ.get("INVOICE_DESK_NO_SNAPSHOT") == "1" else demo_snapshot.load(desk, actor, history)
        if loaded is not None:
            return loaded["ids"], loaded["welcome"]
        plan = demo_plan(datetime.combine(desk._today(), datetime.min.time(), tzinfo=timezone.utc), desk._now_dt(), history)
        ids = desk.load_demo(actor, plan, sample_bytes)
        return ids, [rid for rid, p in zip(ids, plan) if p["file"] in DEMO_SET]

    first_visit = threading.Lock()
    app.state.demo_autoloaded = not (demo_autoload and auth.demo)  # True means: nothing to do (or already done)

    if not app.state.demo_autoloaded:
        def warm_up() -> None:
            """Before the first visitor signs in: read the snapshot and, under the graph engine, import LangGraph and open the
            checkpointer, which take seconds on a small host and would otherwise be paid by the first sign-in."""
            try:
                demo_snapshot.read()
                if desk.engine == "graph":
                    desk._cp()
                    desk._graph()
            except Exception:  # noqa: BLE001 - only a head start; the first use does the same work and reports any error
                pass
        threading.Thread(target=warm_up, name="warm-up", daemon=True).start()

    def autoload_demo() -> None:
        """Once per process, in demo mode only: an empty database gets the welcome set so the first visitor sees a full
        dashboard. Reset demo data and Load sample invoices work as before; reset does not trigger a second load."""
        if app.state.demo_autoloaded:
            return
        with first_visit:
            if app.state.demo_autoloaded:
                return
            app.state.demo_autoloaded = True
            if desk.db.one("SELECT id FROM runs LIMIT 1"):
                return
            ids, _ = load_demo_data("system", True)
            desk.audit("system", "demo.samples", "", f"{len(ids)} sample invoices loaded on the first visit")

    @app.post("/api/auth/demo")
    def demo_login(body: dict):
        try:
            role = body.get("role", "")
            token = auth.demo_login(role)
        except AuthError as exc:
            raise HTTPException(403, str(exc)) from exc
        autoload_demo()
        return dict(token=token, role=role, name=f"demo-{role}")

    @app.post("/api/auth/login")
    def login(body: dict):
        limiter.check("login")
        try:
            token = auth.login(body.get("name", ""), body.get("password", ""))
        except AuthError as exc:
            raise HTTPException(401, str(exc)) from exc
        user = auth.verify(token)
        return dict(token=token, role=user["role"], name=user["sub"])

    @app.get("/api/auth/me")
    def me(user=Depends(need("viewer"))):
        return dict(name=user["sub"], role=user["role"])

    # ------------------------------------------------------------------- runs
    @app.post("/api/runs")
    async def submit(request: Request, files: list[UploadFile] = File(...), mode: str = Form(default=""),
                     user=Depends(need("reviewer"))):
        llm = llm_from(request)
        limiter.check(request.client.host if request.client else "local")
        if len(files) > 20:
            raise HTTPException(400, "at most 20 files per upload")
        for f in files:  # refuse before reading anything into memory, when the size is already known
            if f.size is not None and f.size > MAX_BYTES:
                raise HTTPException(413, f"{f.filename}: file is larger than 5 MB")
        ids = []
        for f in files:
            blob = await f.read()
            ids.append(desk.submit(f.filename or "invoice", blob, f.content_type, user["sub"], mode or None, llm))
        return dict(ids=ids)

    @app.get("/api/runs")
    def runs(status: str | None = None, q: str | None = None, limit: int = 50, offset: int = 0, source: str | None = None,
             user=Depends(need("viewer"))):
        return desk.list_runs(status, (q or "")[:200] or None, max(1, min(limit, 200)), max(0, offset), source)

    @app.get("/api/runs/{rid}")
    def run(rid: int, user=Depends(need("viewer"))):
        return desk.get_run(rid)

    @app.get("/api/runs/{rid}/file")
    def run_file(rid: int, user=Depends(need("viewer"))):
        blob, ctype, name = desk.get_blob(rid)
        return Response(blob, media_type=ctype, headers={"Content-Disposition": f'inline; filename="{name}"',
                                                         "X-Content-Type-Options": "nosniff"})

    @app.get("/api/runs/{rid}/invoice")
    def run_invoice(rid: int, user=Depends(need("viewer"))):
        return desk.invoice_view(rid)

    @app.get("/api/runs/{rid}/locate")
    def run_locate(rid: int, user=Depends(need("viewer"))):
        return desk.locate(rid)

    @app.get("/api/runs/{rid}/pages/{n}")
    def run_page(rid: int, n: int, user=Depends(need("viewer"))):
        return Response(desk.page_png(rid, n), media_type="image/png",
                        headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"})

    @app.post("/api/runs/{rid}/review")
    def review(rid: int, body: Review, user=Depends(need("reviewer"))):
        return desk.decide_review(rid, body.decision, user["sub"], body.edits, body.note)

    @app.post("/api/runs/{rid}/reprocess")
    def reprocess(rid: int, request: Request, user=Depends(need("reviewer"))):
        desk.reprocess(rid, user["sub"], llm_from(request))
        return dict(ok=True)

    # ------------------------------------------------------------ review copilot
    @app.post("/api/runs/{rid}/investigate")
    def investigate_run(rid: int, request: Request, body: dict | None = None, user=Depends(need("reviewer"))):
        """mode=rules (default, no key) or ai (Gemini, key from the request headers). Suggests; never decides."""
        mode = (body or {}).get("mode", "rules")
        if desk.get_run(rid)["source"] == "evaluation":
            raise HTTPException(409, "evaluation runs are scored against the answer key, not reviewed")
        if mode == "ai":
            limiter.check("agent:" + (request.client.host if request.client else "local"))
            llm = llm_from(request) or {}
            try:
                chat = build_tool_chat(llm, agent_transport)
                reader = build_extractor(llm, agent_transport)  # for reread(); no call is made until the agent asks
            except ProviderError as exc:
                raise HTTPException(400, str(exc)) from exc
            return investigate(desk, rid, user["sub"], "ai", llm, chat=chat, extractor=reader, guidance=guidance_service())
        return investigate(desk, rid, user["sub"], mode)

    @app.get("/api/runs/{rid}/proposals")
    def run_proposals(rid: int, user=Depends(need("viewer"))):
        desk.get_run(rid)  # 404 for an unknown run
        return desk.proposals(rid)

    # ------------------------------------------------------- vendors and purchase orders
    async def _csv_text(file: UploadFile) -> str:
        blob = await file.read(1024 * 1024 + 1)
        if len(blob) > 1024 * 1024:
            raise HTTPException(413, "a CSV file can be at most 1 MB")
        try:
            return blob.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise HTTPException(400, "the CSV must be saved as UTF-8") from None

    @app.get("/api/vendors")
    def vendors(user=Depends(need("viewer"))):
        return desk.list_vendors()

    @app.post("/api/vendors")
    def vendor_add(body: VendorIn, user=Depends(need("admin"))):
        return desk.save_vendor(body.model_dump(), user["sub"])

    @app.put("/api/vendors/{vid}")
    def vendor_edit(vid: int, body: VendorIn, user=Depends(need("admin"))):
        return desk.save_vendor(body.model_dump(), user["sub"], vid)

    @app.delete("/api/vendors/{vid}")
    def vendor_delete(vid: int, user=Depends(need("admin"))):
        desk.delete_vendor(vid, user["sub"])
        return dict(ok=True)

    @app.post("/api/vendors/import")
    async def vendor_import(file: UploadFile = File(...), user=Depends(need("admin"))):
        return desk.import_vendors(await _csv_text(file), user["sub"])

    @app.get("/api/purchase-orders")
    def pos(user=Depends(need("viewer"))):
        return desk.list_pos()

    @app.post("/api/purchase-orders/import")
    async def po_import(file: UploadFile = File(...), user=Depends(need("admin"))):
        return desk.import_pos(await _csv_text(file), user["sub"])

    @app.delete("/api/purchase-orders/{pid}")
    def po_delete(pid: int, user=Depends(need("admin"))):
        desk.delete_po(pid, user["sub"])
        return dict(ok=True)

    @app.post("/api/runs/{rid}/link-vendor")
    def link_vendor(rid: int, body: dict, user=Depends(need("reviewer"))):
        return desk.link_vendor(rid, _int(body, "vendor_id", 0, 1, 10**9), user["sub"])

    @app.get("/api/review/next")
    def review_next(user=Depends(need("viewer"))):
        return desk.next_review() or {}

    @app.get("/api/review/queue")
    def review_queue(user=Depends(need("viewer"))):
        return desk.review_queue()

    @app.get("/api/stats")
    def stats(source: str = "upload", days: int | None = None, user=Depends(need("viewer"))):
        """source: upload (default), evaluation or all. days (7, 30 or 90): add figures for that period."""
        if source not in ("upload", "evaluation", "all"):
            raise HTTPException(400, "source must be upload, evaluation or all")
        return desk.stats(source, days)

    @app.get("/api/activity")
    def activity(limit: int = 8, user=Depends(need("viewer"))):
        return desk.activity(limit)

    # ------------------------------------------------------------------ rules
    @app.get("/api/rules")
    def rules(user=Depends(need("viewer"))):
        return dict(rules=desk.rules(), version=desk.rules_version())

    @app.get("/api/rules/types")
    def rule_types(user=Depends(need("viewer"))):
        types = {k: {kk: vv for kk, vv in v.items() if kk != "fn"} for k, v in RULE_TYPES.items()}
        return dict(types=types, fields=FIELDS, functions=HELP_FUNCS)

    @app.post("/api/rules")
    def rule_save(body: RuleIn, user=Depends(need("admin"))):
        d = body.model_dump()
        return desk.upsert_rule(d, user["sub"], d.pop("note", ""))

    @app.put("/api/rules/reorder")
    def rule_reorder(body: dict, user=Depends(need("admin"))):
        keys = body.get("keys", [])
        if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
            raise HTTPException(400, "keys must be a list of rule keys")
        return dict(version=desk.reorder_rules(keys, user["sub"]))

    @app.delete("/api/rules/{key}")
    def rule_delete(key: str, user=Depends(need("admin"))):
        return dict(version=desk.delete_rule(key, user["sub"]))

    @app.post("/api/rules/simulate")
    def rule_simulate(body: dict, user=Depends(need("admin"))):
        return desk.simulate(candidate=body.get("rules"), rule=body.get("rule"))

    @app.get("/api/rules/versions")
    def versions(user=Depends(need("viewer"))):
        return desk.rule_versions()

    @app.get("/api/rules/versions/{version}")
    def version_detail(version: int, user=Depends(need("viewer"))):
        return desk.version_rules(version)

    @app.post("/api/rules/rollback")
    def rollback(body: dict, user=Depends(need("admin"))):
        return dict(version=desk.rollback(_int(body, "version", 0, 1, 10**9), user["sub"]))

    # --------------------------------------------------- settings, audit, misc
    @app.get("/api/settings")
    def get_settings(user=Depends(need("viewer"))):
        return desk.settings()

    @app.put("/api/settings")
    def put_settings(body: dict, user=Depends(need("admin"))):
        return desk.update_settings(body, user["sub"])

    @app.get("/api/audit")
    def audit(limit: int = 200, actor: str | None = None, action: str | None = None, user=Depends(need("viewer"))):
        return desk.audit_log(max(1, min(limit, 500)), actor, action)

    @app.get("/api/export.csv")
    def export(user=Depends(need("viewer"))):
        return Response(desk.export_csv(), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=approved-invoices.csv"})

    @app.post("/api/admin/reset")
    def reset(body: dict | None = None, user=Depends(need("admin"))):
        desk.reset(user["sub"], keep_rules=bool((body or {}).get("keep_rules")))
        return dict(ok=True)

    @app.get("/api/samples")
    def samples(user=Depends(need("viewer"))):
        return list_samples()

    @app.post("/api/samples/submit")
    def samples_submit(body: dict, request: Request, mode: str | None = None,
                       user=Depends(need("reviewer"))):
        llm = llm_from(request)
        limiter.check(request.client.host if request.client else "local")
        files = body.get("files", [])
        if not isinstance(files, list) or not all(isinstance(x, str) for x in files):
            raise HTTPException(400, "files must be a list of sample file names")
        files = files[:60]
        known = {s["file"]: s for s in list_samples()}
        ids = []
        for name in files:
            if name not in known:
                raise HTTPException(404, f"unknown sample {name}")
            ids.append(desk.submit(name, sample_bytes(name), None, user["sub"], body.get("mode") or mode, llm, source="upload"))
        return dict(ids=ids)

    @app.post("/api/samples/demo")
    def samples_demo(request: Request, body: dict | None = None, user=Depends(need("reviewer"))):
        """The welcome set (20 samples through the built-in reader: a realistic mix of approved, review and rejected,
        dated over the last 7 days) and, unless body says history: false, a sample history over the 90 days before."""
        limiter.check(request.client.host if request.client else "local")
        history = (body or {}).get("history", True) is not False
        ids, welcome = load_demo_data(user["sub"], history)
        desk.audit(user["sub"], "demo.samples", "", f"{len(ids)} sample invoices loaded")
        return dict(ids=ids, welcome=welcome)

    @app.get("/api/samples/{name}")
    def sample_file(name: str, user=Depends(need("viewer"))):
        try:
            blob = sample_bytes(name)
        except FileNotFoundError:
            raise HTTPException(404, "no such sample") from None
        from .extractors import guess_type
        return Response(blob, media_type=guess_type(name, None))

    # ------------------------------------------------------------- evaluation
    def _run_eval_ai(job_id: str, llm: dict, opts: dict):
        job = jobs[job_id]
        try:
            model = build_extractor(llm).model
            skip = evaluated_ids(desk.db, llm["provider"], model) if opts["only_new"] else []
            res = evaluate_ai(llm, desk.rules(), sample_size=opts["sample_size"], seed=opts["seed"], rpm=opts["rpm"],
                              skip_ids=skip, transport=eval_transport, progress=job.update)
            desk.record_evaluation_runs(res.pop("_runs", []))
            version = desk.rules_version()
            save_ai_rows(desk.db, res["provider"], res["model"], version, res["rows"])
            last = {k: res[k] for k in ("provider", "model", "seed", "sample_size", "attempted", "evaluated", "errors", "stopped")}
            last.update(picked=len(res["picked"]), rpm=opts["rpm"], only_new=opts["only_new"], skipped=len(skip),
                        rules_version=version, ran_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                        error_rows=[r for r in res["rows"] if r["outcome"] == "error"])
            desk.db.run("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        ("eval_ai_last", dumps(last)))
            job.update(status="done", stopped=res["stopped"], evaluated=res["evaluated"], errors=res["errors"], total=len(res["picked"]))
        except Exception as exc:
            job.update(status="error", error=f"{type(exc).__name__}: {exc}")

    def _run_eval_copilot(job_id: str, llm: dict, opts: dict):
        job = jobs[job_id]
        try:
            res = evaluate_copilot_ai(llm, desk.rules(), sample_size=opts["sample_size"], seed=opts["seed"], rpm=opts["rpm"],
                                      chat=build_tool_chat(llm, agent_transport), extractor=build_extractor(llm, agent_transport),
                                      progress=job.update)
            res.update(rules_version=desk.rules_version(), rpm=opts["rpm"], ran_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
            desk.db.run("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        ("eval_copilot_ai", dumps(res)))
            job.update(status="done", stopped=res["stopped"], errors=res["errors"])
        except Exception as exc:
            job.update(status="error", error=f"{type(exc).__name__}: {exc}")

    def _run_eval(job_id: str, mode: str, llm: dict | None):
        try:
            res = evaluate(mode=mode, llm=llm, rules=desk.rules())
            desk.record_evaluation_runs(res.pop("_runs", []))
            res["provider"] = (llm or {}).get("provider")
            res["rules_version"] = desk.rules_version()
            res["ran_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            desk.db.run("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (f"eval_{mode}", dumps(res)))
            jobs[job_id] = dict(status="done", mode=mode)
        except Exception as exc:
            jobs[job_id] = dict(status="error", error=f"{type(exc).__name__}: {exc}", mode=mode)

    @app.post("/api/evaluation/run")
    def eval_run(body: dict, request: Request, user=Depends(need("admin"))):
        """mode=rules: all 60 samples with the built-in reader.
        mode=ai: sample_size (1-60, default 20) picked by seed, paced at rpm requests a minute (default 4),
        only_new skips samples already scored with this model."""
        mode = body.get("mode", "rules")
        llm = llm_from(request)
        if mode == "ai":
            try:
                build_extractor(llm or {})
            except ProviderError as exc:
                raise HTTPException(400, str(exc)) from exc
            if any(j.get("status") == "running" and j.get("mode") == "ai" for j in jobs.values()):
                raise HTTPException(409, "an AI evaluation is already running")
            opts = dict(sample_size=_int(body, "sample_size", 20, 1, 60), rpm=_int(body, "rpm", 4, 1, 60),
                        seed=_int(body, "seed", 1, 0, 1_000_000), only_new=bool(body.get("only_new")))
        elif mode == "copilot_ai":
            try:
                build_tool_chat(llm or {})
            except ProviderError as exc:
                raise HTTPException(400, str(exc)) from exc
            if any(j.get("status") == "running" and j.get("mode") == mode for j in jobs.values()):
                raise HTTPException(409, "a copilot evaluation is already running")
            opts = dict(sample_size=_int(body, "sample_size", 10, 1, 60), rpm=_int(body, "rpm", 4, 1, 60),
                        seed=_int(body, "seed", 1, 0, 1_000_000))
        elif mode != "rules":
            raise HTTPException(400, "mode must be rules, ai or copilot_ai")
        job = f"job{len(jobs) + 1}"
        jobs[job] = dict(status="running", mode=mode)
        if mode == "copilot_ai":  # works on its own scratch database; the kept evaluation runs stay as they are
            desk.audit(user["sub"], "evaluation.run", f"copilot {llm['provider']} n={opts['sample_size']} rpm={opts['rpm']}")
            threading.Thread(target=_run_eval_copilot, args=(job, llm, opts), daemon=True).start()
            return dict(job=job)
        desk.clear_evaluation_runs()  # only the most recent evaluation's runs are kept
        desk.audit(user["sub"], "evaluation.run", mode if mode == "rules" else f"ai {llm['provider']} n={opts['sample_size']} rpm={opts['rpm']}")
        if mode == "ai":
            threading.Thread(target=_run_eval_ai, args=(job, llm, opts), daemon=True).start()
        else:
            threading.Thread(target=_run_eval, args=(job, mode, llm), daemon=True).start()
        return dict(job=job)

    @app.get("/api/evaluation/jobs/{job}")
    def eval_job(job: str, user=Depends(need("viewer"))):
        return jobs.get(job) or {"status": "unknown"}

    @app.get("/api/evaluation")
    def eval_results(user=Depends(need("viewer"))):
        row = desk.db.one("SELECT value FROM settings WHERE key='eval_rules'")
        last = desk.db.one("SELECT value FROM settings WHERE key='eval_ai_last'")
        cop = desk.db.one("SELECT value FROM settings WHERE key='eval_copilot_ai'")
        out = dict(rules=loads(row["value"]) if row else None, ai_models=ai_history(desk.db),
                   ai_last=loads(last["value"]) if last else None, copilot_ai=loads(cop["value"]) if cop else None)
        recorded = RECORDED / "evaluation_ai.json"
        out["recorded_ai"] = loads(recorded.read_text(encoding="utf-8")) if recorded.exists() else None
        return out

    # ------------------------------------------------------------ AI providers
    @app.get("/api/llm/providers")
    def providers(user=Depends(need("viewer"))):
        return public_providers()

    @app.post("/api/llm/test")
    def llm_test(request: Request, user=Depends(need("reviewer"))):
        limiter.check("llmtest:" + (request.client.host if request.client else "local"))
        llm = llm_from(request)
        try:
            ext = build_extractor(llm or {}).extract(SAMPLE_TEXT.encode(), "text/plain", "test.txt")
        except ProviderError as exc:
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(502, f"could not reach the provider: {type(exc).__name__}") from exc
        ok = ext.fields.get("total") == 1150.0
        return dict(ok=ok, latency_ms=ext.latency_ms, model=ext.model,
                    message="Connected and read the test invoice correctly." if ok else "Connected, but the test invoice was not read as expected. Try another model.")

    # --------------------------------------------------------------- frontend
    if WEB_DIST.is_dir():
        app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            if path.startswith("api/"):
                raise HTTPException(404, "not found")
            f = (WEB_DIST / path).resolve()
            if path and WEB_DIST.resolve() in f.parents and f.is_file():
                return FileResponse(f)
            # the page names the hashed bundles, so a browser must ask again each time or it keeps an old build
            return FileResponse(WEB_DIST / "index.html", headers={"Cache-Control": "no-cache"})

    return app


app = create_app(demo_autoload=True) if os.environ.get("INVOICE_DESK_AUTOCREATE", "1") == "1" else None
