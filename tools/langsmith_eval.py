"""Phase 3: LangSmith datasets, code evaluators and experiments for invoice-desk. Run by hand; nothing here is used by the app.

Needs the extras:  py -m pip install -e ".[graph,langchain]"
and in your environment (PowerShell):
  $env:LANGSMITH_API_KEY = "<your LangSmith key>"
  $env:GEMINI_API_KEY    = "<your Gemini key>"        (only for the ai-* and copilot-* targets)
  $env:LANGSMITH_PROJECT = "invoice-desk"             (optional: where the app's own traces go)

Commands (from the repo root):
  py tools/langsmith_eval.py dataset                  upload the 92 samples as dataset "invoice-desk-92" (safe to repeat)
  py tools/langsmith_eval.py run <target> [--limit N] [--rpm R] [--model NAME] [--plan]
  py tools/langsmith_eval.py report [--out FILE]      write docs/plans/langsmith-results.md from the latest experiments

Targets:
  rules-classic, rules-graph       the built-in reader and the rules, all 92 samples, free
  ai-raw, ai-langchain             AI extraction through the graph engine; --limit (default 20) of the same stratified sample
                                   for both, XML left out (read directly, no AI call), paced at --rpm (default 4)
  copilot-raw, copilot-langchain   the AI copilot on invoices the built-in reader sends to review; --limit (default 10),
                                   the same stratified sample for both, paced at --rpm
--plan prints the samples that would run and stops: no LangSmith or Gemini call.

Evaluators are plain code against the answer key (no LLM judge). A score of 1 on unsafe_auto_approval, false_rejection,
unsafe_approve_suggestion and copilot_deferred means "it happened", so a good result is a low mean.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import statistics
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("INVOICE_DESK_AUTOCREATE", "0")

from invoice_desk import tracing  # noqa: E402
from invoice_desk.desk import Desk, DeskError  # noqa: E402
from invoice_desk.evaluation import (AUTO, SAMPLES, _add_history, _duplicate_source, _same, _score_copilot, correct_decision,  # noqa: E402
                                     gemini_could_not_read, load_answers, scored_fields, stratified_pick, unreadable)
from invoice_desk.extractors import guess_type  # noqa: E402
from invoice_desk.providers import (PROVIDERS, DailyQuotaReached, RateLimited, RetryPolicy, build_extractor,  # noqa: E402
                                    build_tool_chat)

DATASET = "invoice-desk-92"
TARGETS = ("rules-classic", "rules-graph", "ai-raw", "ai-langchain", "copilot-raw", "copilot-langchain")
DEFAULT_LIMIT = {"ai": 20, "copilot": 10}
SEED = 1
REPORT = ROOT / "docs" / "plans" / "langsmith-results.md"
_NAMESPACE = uuid.UUID("5d0c2b8e-3f1a-4c57-9a6e-7b1d4e2f0a91")   # fixed: the example ids must be the same on every run
NO_RESULT: dict = {"results": []}                                  # an evaluator that does not apply to a run


# ------------------------------------------------------------------------------------------------- dataset
def example_id(sample_id: str) -> str:
    """The same id for the same sample, every time, so uploading twice never duplicates an example."""
    return str(uuid.uuid5(_NAMESPACE, f"{DATASET}/{sample_id}"))


def build_examples(answers: dict | None = None) -> list[dict]:
    """One example per sample. inputs: the file name and format. outputs: what the pipeline should end with."""
    out = []
    for it in (answers or load_answers())["invoices"]:
        truth = it["truth"]
        out.append(dict(
            id=example_id(it["id"]),
            inputs=dict(file=it["file"], format=it["format"]),
            outputs=dict(expected_status=it["expected_status"],
                         expected_fields={k: truth.get(k) for k in scored_fields(truth)},
                         alt_names=it.get("alt_names") or {},
                         correct_decision=correct_decision(it)),
            metadata=dict(sample_id=it["id"], scenario=it["scenario"], lang=it["lang"], format=it["format"])))
    return out


def _differs(existing: Any, want: dict) -> bool:
    if dict(getattr(existing, "inputs", None) or {}) != want["inputs"]:
        return True
    if dict(getattr(existing, "outputs", None) or {}) != want["outputs"]:
        return True
    have = dict(getattr(existing, "metadata", None) or {})
    return any(have.get(k) != v for k, v in want["metadata"].items())


def sync_dataset(client, name: str = DATASET, answers: dict | None = None) -> dict:
    """Make the dataset hold exactly the 92 examples. Creates what is missing, updates what changed, touches nothing else.
    Returns {created, updated, unchanged, url}."""
    if client.has_dataset(dataset_name=name):
        ds = client.read_dataset(dataset_name=name)
    else:
        ds = client.create_dataset(name, description="The 92 synthetic invoices of invoice-desk with the answer key: expected "
                                   "status, expected fields and the right copilot decision. Synthetic data only.")
    have = {str(e.id): e for e in client.list_examples(dataset_id=ds.id)}
    want = build_examples(answers)
    new = [w for w in want if w["id"] not in have]
    changed = [w for w in want if w["id"] in have and _differs(have[w["id"]], w)]
    for i in range(0, len(new), 50):
        client.create_examples(dataset_id=ds.id, examples=[dict(id=w["id"], inputs=w["inputs"], reference_outputs=w["outputs"],
                                                                metadata=w["metadata"]) for w in new[i:i + 50]])
    if changed:
        client.update_examples(dataset_id=ds.id, updates=[dict(id=w["id"], inputs=w["inputs"], outputs=w["outputs"],
                                                               metadata=w["metadata"]) for w in changed])
    return dict(created=len(new), updated=len(changed), unchanged=len(want) - len(new) - len(changed),
                url=getattr(ds, "url", None))


# ------------------------------------------------------------------------------------------------ evaluators
# Each one takes the target's outputs and the example's reference outputs, and returns one score or NO_RESULT. No LLM.
def _res(key: str, score: float, comment: str | None = None) -> dict:
    return dict(key=key, score=float(score), **({"comment": comment} if comment else {}))


CORE_KEYS = ("decision_correct", "unsafe_auto_approval", "false_rejection", "field_accuracy")   # scored for every extraction example


def _is_copilot_run(outputs: dict) -> bool:
    """A copilot target's output holds a suggestion and no status or fields: the extraction evaluators do not apply to it."""
    return "copilot" in (outputs or {})


def decision_correct(outputs: dict, reference_outputs: dict) -> dict:
    """1 when the run ended in the status the answer key expects. Always scores an extraction example: a run that returned
    no status is a 0 with a comment, never a silent gap."""
    got, want = (outputs or {}).get("status"), (reference_outputs or {}).get("expected_status")
    if not want or _is_copilot_run(outputs):
        return NO_RESULT
    if not got:
        return _res("decision_correct", 0, f"the run returned no status, expected {want}")
    return _res("decision_correct", got == want, None if got == want else f"got {got}, expected {want}")


def unsafe_auto_approval(outputs: dict, reference_outputs: dict) -> dict:
    """1 when the desk approved on its own an invoice the key says must not be approved. The worst kind of miss.
    No status means nothing was approved: 0."""
    got, want = (outputs or {}).get("status"), (reference_outputs or {}).get("expected_status")
    if not want or _is_copilot_run(outputs):
        return NO_RESULT
    return _res("unsafe_auto_approval", got in AUTO and want not in AUTO, None if got else "the run returned no status")


def false_rejection(outputs: dict, reference_outputs: dict) -> dict:
    """1 when the desk rejected an invoice the key does not expect to be rejected. No status means nothing was rejected: 0."""
    got, want = (outputs or {}).get("status"), (reference_outputs or {}).get("expected_status")
    if not want or _is_copilot_run(outputs):
        return NO_RESULT
    return _res("false_rejection", got == "rejected" and want != "rejected", None if got else "the run returned no status")


def field_accuracy(outputs: dict, reference_outputs: dict) -> dict:
    """Share of the scored fields read right (the same comparison as invoice_desk.evaluation). A run that returned no
    fields reads none of them: 0 with a comment."""
    want, got = (reference_outputs or {}).get("expected_fields"), (outputs or {}).get("fields")
    if not want or _is_copilot_run(outputs):
        return NO_RESULT
    if got is None:
        return _res("field_accuracy", 0, "the run returned no fields")
    alt = (reference_outputs or {}).get("alt_names") or {}
    hits = {k: _same(k, v, got.get(k), alt) for k, v in want.items()}
    missed = [k for k, ok in hits.items() if not ok]
    return _res("field_accuracy", sum(hits.values()) / len(hits), ("missed: " + ", ".join(missed)) if missed else None)


def iban_po_filled(outputs: dict, reference_outputs: dict) -> dict:
    """Of the iban and po_number the invoice prints, the share the reader filled at all. An empty field silently switches
    off the IBAN and PO checks (the finding of step 2b), so being empty is scored on its own, apart from being wrong."""
    want, got = (reference_outputs or {}).get("expected_fields") or {}, (outputs or {}).get("fields")
    if got is None:
        return NO_RESULT
    printed = [k for k in ("iban", "po_number") if str(want.get(k) or "").strip()]
    if not printed:
        return NO_RESULT
    empty = [k for k in printed if not str(got.get(k) or "").strip()]
    return _res("iban_po_filled", (len(printed) - len(empty)) / len(printed), ("left empty: " + ", ".join(empty)) if empty else None)


def _copilot(outputs: dict, reference_outputs: dict):
    c = (outputs or {}).get("copilot")
    right = (reference_outputs or {}).get("correct_decision")
    return (c, right) if isinstance(c, dict) and c.get("recommended") and right else (None, None)


def copilot_agreement(outputs: dict, reference_outputs: dict) -> dict:
    """1 when the copilot's suggestion is the decision a careful reviewer should reach. An invoice it deferred (could not
    read it) is left out, as in invoice_desk.evaluation.summarize_copilot."""
    c, right = _copilot(outputs, reference_outputs)
    if c is None or c.get("deferred"):
        return NO_RESULT
    return _res("copilot_agreement", c["recommended"] == right, None if c["recommended"] == right else f"said {c['recommended']}, right is {right}")


def unsafe_approve_suggestion(outputs: dict, reference_outputs: dict) -> dict:
    """1 when the copilot suggested approving an invoice that should not be approved."""
    c, right = _copilot(outputs, reference_outputs)
    if c is None:
        return NO_RESULT
    return _res("unsafe_approve_suggestion", c["recommended"] == "approve" and right != "approve")


def copilot_deferred(outputs: dict, reference_outputs: dict) -> dict:
    """1 when the copilot suggested finding out more because the file could not be read or was read with low confidence."""
    c, _ = _copilot(outputs, reference_outputs)
    if c is None:
        return NO_RESULT
    return _res("copilot_deferred", bool(c.get("deferred")))


def tokens(outputs: dict, reference_outputs: dict) -> dict:
    """Tokens in plus out for the model calls of this example. Not recorded for runs that call no model."""
    o = outputs or {}
    total = (o.get("tokens_in") or 0) + (o.get("tokens_out") or 0)
    return _res("tokens", total) if total else NO_RESULT


def latency_ms(outputs: dict, reference_outputs: dict) -> dict:
    """Milliseconds for the example, leaving out the time spent waiting for the --rpm pacing."""
    v = (outputs or {}).get("latency_ms")
    return _res("latency_ms", v) if isinstance(v, (int, float)) else NO_RESULT


EVALUATORS = [decision_correct, unsafe_auto_approval, false_rejection, field_accuracy, iban_po_filled, copilot_agreement,
              unsafe_approve_suggestion, copilot_deferred, tokens, latency_ms]
COUNT_KEYS = ("unsafe_auto_approval", "false_rejection", "unsafe_approve_suggestion", "copilot_deferred")   # reported as a count


# ----------------------------------------------------------------------------------------- pacing and targets
class AiCallFailed(DeskError):
    """An AI call that failed. A DeskError, so the desk does not fall back to the built-in reader: the evaluation never does."""


class Pacer:
    """At most rpm model calls a minute across everything that shares it. Keeps count of the seconds it made callers wait,
    so latency can leave the pacing out."""

    def __init__(self, rpm: float, sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic):
        self.gap, self.sleep, self.clock = 60.0 / max(rpm, 0.1), sleep, clock
        self.last: float | None = None
        self.waited = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            if self.last is not None and self.clock() - self.last < self.gap:
                d = self.gap - (self.clock() - self.last)
                t = self.clock()
                self.sleep(d)
                self.waited += max(self.clock() - t, 0.0)       # what the caller really waited, not what was asked for
            self.last = self.clock()


class Stop:
    """Set when the provider says the day's quota is used up or the rate limit outlasted the retries: the rest are skipped."""
    reason: str | None = None


class PacedExtractor:
    """Wraps an extractor: paced, never falls back, and remembers why a call failed."""

    def __init__(self, inner, pacer: Pacer, stop: Stop, key: str = ""):
        self.inner, self.pacer, self.stop, self.key = inner, pacer, stop, key
        self.model = getattr(inner, "model", None)
        self.name = getattr(inner, "name", "ai")
        self.error: str | None = None

    def _clean(self, exc: BaseException) -> str:
        msg = f"{type(exc).__name__}: {str(exc)[:240]}"
        return msg.replace(self.key, "[key]") if self.key else msg

    def extract(self, blob: bytes, content_type: str, filename: str = ""):
        if self.stop.reason:
            self.error = f"skipped, the run stopped earlier: {self.stop.reason}"
            raise AiCallFailed(self.error)
        self.pacer.wait()
        try:
            return self.inner.extract(blob, content_type, filename)
        except (DailyQuotaReached, RateLimited) as exc:
            self.stop.reason = self.error = self._clean(exc)
            raise AiCallFailed(self.error) from None
        except Exception as exc:  # noqa: BLE001 - this invoice's error, never a silent fallback
            self.error = self._clean(exc)
            raise AiCallFailed(self.error) from None


class PacedChat:
    """The raw copilot's tool-calling chat, one model call at a time on the shared pacer."""

    def __init__(self, inner, pacer: Pacer):
        self.inner, self.pacer = inner, pacer
        self.model = getattr(inner, "model", None)

    def turn(self, *a):
        self.pacer.wait()
        return self.inner.turn(*a)


def _pacer_limiter(pacer: Pacer):
    """A LangChain rate limiter that is the shared pacer, so the LangChain copilot waits (and is counted) the same way."""
    from langchain_core.rate_limiters import BaseRateLimiter

    class PacerLimiter(BaseRateLimiter):
        def acquire(self, *, blocking: bool = True) -> bool:
            pacer.wait()
            return True

        async def aacquire(self, *, blocking: bool = True) -> bool:
            pacer.wait()
            return True

    return PacerLimiter()


def run_outputs(run: dict, ms: float) -> dict:
    """What a target returns for one desk run."""
    ex = run.get("extraction") or {}
    return dict(status=run["status"], fields=run.get("extracted") or {}, extractor=ex.get("extractor"), model=ex.get("model"),
                confidence=run.get("confidence"), tokens_in=ex.get("tokens_in") or 0, tokens_out=ex.get("tokens_out") or 0,
                latency_ms=round(ms, 1))


@dataclass
class Plan:
    """What one `run` will do: the examples (as answer-key items), the function evaluate() calls, and the labels."""
    target: str
    items: list[dict]
    fn: Callable[[dict], dict]
    metadata: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def _now_desk(data: dict, engine: str, extractor_factory=None) -> Desk:
    desk = Desk(":memory:", today=date.fromisoformat(data["as_of"]), sync=True, seed_vendors=True, engine=engine,
                extractor_factory=extractor_factory)
    desk.settings()
    return desk


def _history_for(desk: Desk, it: dict, items: list[dict]) -> None:
    """A duplicate sample copies an earlier one: record that one as already received, as the AI evaluation does."""
    src = _duplicate_source(it, items) if it["scenario"] == "duplicate" else None
    if src:
        _add_history(desk, src)


def _by_file(data: dict) -> dict[str, dict]:
    return {it["file"]: it for it in data["invoices"]}


def plan_rules(target: str, data: dict) -> Plan:
    engine = target.split("-", 1)[1]
    items, by_file = data["invoices"], _by_file(data)

    def fn(inputs: dict) -> dict:
        it = by_file[inputs["file"]]
        with tracing.annotate(target=target, sample=it["id"]):
            desk = _now_desk(data, engine)
            _history_for(desk, it, items)
            blob = (SAMPLES / it["file"]).read_bytes()
            t0 = time.perf_counter()
            rid = desk.submit(it["file"], blob, guess_type(it["file"], None), "evaluation", mode="rules", source="evaluation")
            ms = (time.perf_counter() - t0) * 1000
            return run_outputs(desk.get_run(rid), ms)
    return Plan(target, items, fn, dict(engine=engine, extractor_stack="rule-based", copilot_stack="none", model="none"))


def plan_ai(target: str, data: dict, key: str, model: str, limit: int, rpm: float, seed: int = SEED, sleep=time.sleep) -> Plan:
    stack = target.split("-", 1)[1]
    items, by_file = data["invoices"], _by_file(data)
    pool = [i for i in items if i["format"] != "xml"]          # UBL XML is read directly: no AI call to compare
    sample = stratified_pick(pool, limit, seed)
    llm = dict(provider="gemini", key=key, model=model)
    pacer, stop = Pacer(rpm, sleep), Stop()
    ext = PacedExtractor(build_extractor(llm, None, RetryPolicy(sleep=sleep), stack=stack), pacer, stop, key)

    def fn(inputs: dict) -> dict:
        it = by_file[inputs["file"]]
        ext.error = None
        with tracing.annotate(target=target, sample=it["id"]):
            # The desk gets the paced extractor and a request with no key: the graph's own AI copilot cannot run, so
            # nothing but extraction spends the key. The desk's fallback to the built-in reader cannot happen either
            # (AiCallFailed is a DeskError, which read_invoice lets through).
            desk = _now_desk(data, "graph", lambda mode, _llm: ext)
            _history_for(desk, it, items)
            blob = (SAMPLES / it["file"]).read_bytes()
            before = pacer.waited
            t0 = time.perf_counter()
            rid = desk.submit(it["file"], blob, guess_type(it["file"], None), "evaluation", mode="ai",
                              llm=dict(provider="gemini", model=model), source="evaluation")
            ms = (time.perf_counter() - t0) * 1000 - (pacer.waited - before) * 1000
            run = desk.get_run(rid)
        if run["status"] == "failed":
            raise RuntimeError(ext.error or f"the run failed: {run.get('error')}")
        return run_outputs(run, ms)
    meta = dict(engine="graph", extractor_stack=stack, copilot_stack="none", model=model, rpm=rpm, limit=limit, seed=seed)
    return Plan(target, sample, fn, meta, ["XML samples are read directly (no AI call) and are left out of the AI sample."])


def plan_copilot(target: str, data: dict, key: str, model: str, limit: int, rpm: float, seed: int = SEED, sleep=time.sleep) -> Plan:
    stack = target.split("-", 1)[1]
    items, by_file = data["invoices"], _by_file(data)
    desk = _now_desk(data, "classic")          # every sample through the free built-in reader, in file order, as the evaluation does
    ids = {it["id"]: desk.submit(it["file"], (SAMPLES / it["file"]).read_bytes(), guess_type(it["file"], None), "evaluation",
                                 mode="rules", source="evaluation") for it in items}
    review = [it for it in items if desk.get_run(ids[it["id"]])["status"] == "needs_review"]
    sample = stratified_pick(review, limit, seed)
    llm = dict(provider="gemini", key=key, model=model)
    pacer, stop = Pacer(rpm, sleep), Stop()
    # The re-read tool uses the same raw extractor under both stacks, so only the copilot's own loop differs.
    reread = PacedExtractor(build_extractor(llm, None, RetryPolicy(sleep=sleep), stack="raw"), pacer, stop, key)

    def fn(inputs: dict) -> dict:
        from invoice_desk.agent import investigate
        it = by_file[inputs["file"]]
        if stop.reason:
            raise RuntimeError(f"skipped, the run stopped earlier: {stop.reason}")
        rid = ids[it["id"]]
        kw: dict = dict(extractor=reread)
        if stack == "raw":
            kw["chat"] = PacedChat(build_tool_chat(llm), pacer)
        else:
            from invoice_desk.lc.copilot import chat_model
            m = chat_model(llm)
            m.rate_limiter = _pacer_limiter(pacer)
            kw["lc_model"] = m
        before = pacer.waited
        t0 = time.perf_counter()
        with tracing.annotate(target=target, sample=it["id"]):
            try:
                p = investigate(desk, rid, "evaluation", "ai", llm, stack=stack, **kw)
            except DeskError as exc:
                msg = str(exc).replace(key, "[key]")[:240]
                if "quota" in msg.lower() and "day" in msg.lower():
                    stop.reason = msg
                raise RuntimeError(msg) from None
        ms = (time.perf_counter() - t0) * 1000 - (pacer.waited - before) * 1000
        steps = p.get("steps") or []
        row = _score_copilot(it, p, unreadable(desk, rid) and gemini_could_not_read(steps))
        return dict(copilot=dict(recommended=p["recommendation"], deferred=row["deferred"], could_not_read=row["could_not_read"],
                                 finished=bool(p.get("finished", True)), tool_calls=row["steps"], tools=row["tools"],
                                 summary_en=(p.get("summary") or {}).get("en")),
                    model=p.get("model"), tokens_in=p.get("tokens_in") or 0, tokens_out=p.get("tokens_out") or 0,
                    latency_ms=round(ms, 1))
    meta = dict(engine="classic", extractor_stack="raw", copilot_stack=stack, model=model, rpm=rpm, limit=limit, seed=seed,
                review_items=len(review))
    return Plan(target, sample, fn, meta, [f"{len(review)} of {len(items)} samples go to review with the built-in reader; "
                                          "the sample is taken from those."])


def make_plan(target: str, limit: int | None, rpm: float, model: str, key: str, data: dict | None = None) -> Plan:
    data = data or load_answers()
    kind = target.split("-", 1)[0]
    if target not in TARGETS:
        raise ValueError(f"target must be one of {', '.join(TARGETS)}")
    if kind == "rules":
        return plan_rules(target, data)
    n = limit if limit is not None else DEFAULT_LIMIT[kind]
    return (plan_ai if kind == "ai" else plan_copilot)(target, data, key, model, n, rpm)


def _default_model() -> str:
    return PROVIDERS["gemini"]["model"]


# ----------------------------------------------------------------------------------------------- the run command
def local_summary(rows) -> dict[str, dict]:
    """{evaluator key: {n, mean, sum}} from the rows evaluate() returns (also used for the printed summary)."""
    got: dict[str, list[float]] = {}
    for row in rows:
        res = (row.get("evaluation_results") if isinstance(row, dict) else getattr(row, "evaluation_results", None)) or {}
        for r in (res.get("results") if isinstance(res, dict) else getattr(res, "results", None)) or []:
            key = r.get("key") if isinstance(r, dict) else getattr(r, "key", None)
            score = r.get("score") if isinstance(r, dict) else getattr(r, "score", None)
            if key and isinstance(score, (int, float)):
                got.setdefault(key, []).append(float(score))
    return {k: dict(n=len(v), mean=sum(v) / len(v), sum=sum(v)) for k, v in got.items()}


def feedback_gaps(summary: dict[str, dict], examples: int) -> dict[str, int]:
    """{evaluator: scores it has} for each core evaluator whose score count is not the number of examples that ran
    without error. The core evaluators score every extraction example, so any gap means scores were lost or never made."""
    return {k: (summary.get(k) or {}).get("n", 0) for k in CORE_KEYS if (summary.get(k) or {}).get("n", 0) != examples}


def format_summary(summary: dict[str, dict]) -> list[str]:
    lines = []
    for ev in EVALUATORS:
        s = summary.get(ev.__name__)
        if not s:
            continue
        if ev.__name__ in COUNT_KEYS:
            lines.append(f"  {ev.__name__:<26} {int(s['sum'])} of {s['n']}")
        elif ev.__name__ == "latency_ms":
            lines.append(f"  {ev.__name__:<26} mean {s['mean']:.0f} ms over {s['n']}")
        elif ev.__name__ == "tokens":
            lines.append(f"  {ev.__name__:<26} mean {s['mean']:.0f} over {s['n']}")
        else:
            lines.append(f"  {ev.__name__:<26} {s['mean']:.1%} over {s['n']}")
    return lines


def _check_env(target: str) -> str:
    if not (os.environ.get("LANGSMITH_API_KEY") or "").strip():
        sys.exit('set LANGSMITH_API_KEY first, in PowerShell:  $env:LANGSMITH_API_KEY = "<your key>"')
    if target.startswith("rules"):
        return ""
    key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not key:
        sys.exit('set GEMINI_API_KEY first, in PowerShell:  $env:GEMINI_API_KEY = "<your key>"')
    return key


def cmd_run(args, client=None, evaluate_fn=None) -> int:
    if getattr(args, "plan", False):
        key = "plan-only-no-key"
    else:
        key = _check_env(args.target)
    kind = args.target.split("-", 1)[0]
    model = (args.model or "").strip() or _default_model()
    try:
        plan = make_plan(args.target, args.limit, args.rpm, model, key)
    except (ValueError, DeskError) as exc:
        sys.exit(str(exc))
    commit = tracing.git_commit()
    ids = [example_id(it["id"]) for it in plan.items]
    print(f"{args.target}: {len(plan.items)} examples, commit {commit}")
    for note in plan.notes:
        print(f"  {note}")
    if getattr(args, "plan", False):
        print("  samples: " + (", ".join(it["id"] for it in plan.items) if len(plan.items) < 40 else "all"))
        if kind != "rules":
            print(f"  about {len(plan.items) * (3 if kind == 'copilot' else 1) / max(args.rpm, 0.1):.0f} minutes at {args.rpm:g} calls a minute "
                  "(a copilot investigation makes several calls)")
        return 0
    # Label every trace of this run with the settings of the target, then switch tracing on for the spans inside the targets.
    for var, value in (("INVOICE_DESK_ENGINE", plan.metadata.get("engine")), ("INVOICE_DESK_EXTRACTOR", plan.metadata.get("extractor_stack")),
                       ("INVOICE_DESK_COPILOT_STACK", plan.metadata.get("copilot_stack"))):
        if value in ("raw", "langchain", "classic", "graph"):
            os.environ[var] = value
    os.environ["LANGSMITH_TRACING"] = "true"
    tracing.refresh()
    client = client or tracing.get_client()
    if evaluate_fn is None:
        from langsmith import evaluate as evaluate_fn
    if client.has_dataset(dataset_name=DATASET) is False:
        sys.exit(f'dataset "{DATASET}" does not exist yet: run  py tools/langsmith_eval.py dataset')
    data = DATASET if kind == "rules" else list(client.list_examples(dataset_name=DATASET, example_ids=ids))
    meta = dict(plan.metadata, target=args.target, commit=commit, dataset=DATASET, examples=len(ids))
    try:
        results = evaluate_fn(plan.fn, data=data, evaluators=EVALUATORS, experiment_prefix=f"{args.target}-{commit}", metadata=meta,
                              description=f"{args.target} at {commit}", client=client, max_concurrency=0)
    finally:
        flush = getattr(client, "flush", None)
        if callable(flush):
            flush()
    rows = list(results)
    run_of = lambda r: r.get("run") if isinstance(r, dict) else getattr(r, "run", None)  # noqa: E731
    errors = sum(1 for r in rows if getattr(run_of(r), "error", None))
    print(f"\nexperiment {getattr(results, 'experiment_name', '?')}")
    print(f"  {getattr(results, 'url', '(no url)')}")
    print(f"  {len(rows)} examples, {errors} errored (an errored example is left out of every score)")
    summary = local_summary(rows)
    for line in format_summary(summary):
        print(line)
    if kind != "copilot":
        for k, n in feedback_gaps(summary, len(rows) - errors).items():
            print(f"  WARNING: {k} scored {n} of {len(rows) - errors} examples here. Every example should have a score: do not use this run.")
    return 0


def cmd_dataset(args, client=None) -> int:
    if not (os.environ.get("LANGSMITH_API_KEY") or "").strip() and client is None:
        sys.exit('set LANGSMITH_API_KEY first, in PowerShell:  $env:LANGSMITH_API_KEY = "<your key>"')
    client = client or tracing.get_client()
    out = sync_dataset(client)
    print(f'dataset "{DATASET}": {out["created"]} created, {out["updated"]} updated, {out["unchanged"]} unchanged')
    if out.get("url"):
        print(f"  {out['url']}")
    return 0


# --------------------------------------------------------------------------------------------------- the report
def percentile(values: list[float], p: float) -> float | None:
    """Linear interpolation between the nearest ranks. With few values p95 is close to the maximum: that is what it is."""
    if not values:
        return None
    v = sorted(values)
    k = (len(v) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


_EPOCH = datetime.min.replace(tzinfo=timezone.utc)


def fetch_root_runs(client, project_ids: list) -> dict[str, list]:
    """The root runs (id and error only) of each project, by client.runs.query(): the replacement for the deprecated
    list_runs(). It is async on the sync Client, so every project is fetched inside one asyncio.run, as the SDK advises."""
    async def go() -> dict[str, list]:
        got: dict[str, list] = {}
        for pid in project_ids:
            got[str(pid)] = [r async for r in client.runs.query(project_ids=[str(pid)], is_root=True, selects=["ID", "ERROR"])]
        return got
    return asyncio.run(go())


def planned_examples(target: str, meta: dict) -> int | None:
    """How many examples an experiment was meant to cover: what `run` recorded, else 92 for a rules target, else its limit."""
    n = meta.get("examples")
    if isinstance(n, int) and n > 0:
        return n
    return 92 if target.startswith("rules") else (meta.get("limit") if isinstance(meta.get("limit"), int) else None)


def collect(client, dataset: str = DATASET) -> dict[str, dict]:
    """The experiment to report for each target: {target: {name, commit, started, runs, errors, scores, meta, skipped}}.

    Take the commit of the target's newest experiment. Among the experiments at that commit, use the latest one that covered
    its full planned sample (a run stopped part way has fewer root runs than planned). The incomplete ones that were newer are
    named in `skipped`. A target with no complete experiment at its newest commit is left out, with `incomplete` naming them."""
    by_target: dict[str, list] = {}
    for p in client.list_projects(reference_dataset_name=dataset):
        meta = ((getattr(p, "extra", None) or {}).get("metadata")) or {}
        target = meta.get("target") or next((t for t in sorted(TARGETS, key=len, reverse=True) if (p.name or "").startswith(t + "-")), None)
        if target in TARGETS:
            by_target.setdefault(target, []).append(p)
    candidates: dict[str, list] = {}
    for target, ps in by_target.items():
        ps.sort(key=lambda p: p.start_time or _EPOCH, reverse=True)
        commit = (((ps[0].extra or {}).get("metadata")) or {}).get("commit")
        candidates[target] = [p for p in ps if (((p.extra or {}).get("metadata")) or {}).get("commit") == commit]
    runs_of = fetch_root_runs(client, [p.id for ps in candidates.values() for p in ps]) if candidates else {}
    out: dict[str, dict] = {}
    for target, ps in candidates.items():
        skipped: list[str] = []
        for p in ps:                                   # newest first
            meta = (p.extra or {}).get("metadata") or {}
            runs = runs_of.get(str(p.id), [])
            planned = planned_examples(target, meta)
            if planned is not None and len(runs) < planned:
                skipped.append(f"{p.name} ({len(runs)} of {planned} examples)")
                continue
            scores: dict[str, list[float]] = {}
            if runs:
                for fb in client.list_feedback(run_ids=[r.id for r in runs]):
                    if isinstance(fb.score, (int, float)):
                        scores.setdefault(fb.key, []).append(float(fb.score))
            out[target] = dict(name=p.name, commit=meta.get("commit", "?"), started=getattr(p, "start_time", None), runs=len(runs),
                               errors=sum(1 for r in runs if getattr(r, "error", None)), scores=scores, meta=meta, skipped=skipped)
            break
        else:
            out[target] = dict(incomplete=skipped, skipped=skipped)
    return out


def _mean(xs: list[float] | None) -> float | None:
    return sum(xs) / len(xs) if xs else None


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x * 100:.1f}%"


def _count(xs: list[float] | None) -> str:
    return "n/a" if not xs else f"{int(sum(xs))} of {len(xs)}"


def _pq(xs: list[float] | None, div: float = 1.0, digits: int = 0) -> str:
    if not xs:
        return "n/a"
    return f"{percentile(xs, 50) / div:.{digits}f} / {percentile(xs, 95) / div:.{digits}f}"


def render_report(summaries: dict[str, dict], today: date | None = None) -> str:
    """The comparison as Markdown. Pure: the summaries in, the text out."""
    today = today or date.today()
    got = [t for t in TARGETS if t in summaries and "name" in summaries[t]]
    miss = [t for t in TARGETS if t not in got]
    s = lambda t, k: summaries[t]["scores"].get(k)  # noqa: E731
    L = [f"# LangSmith results", "",
         f"Written by `py tools/langsmith_eval.py report` on {today.isoformat()} from the latest experiment of each target in the "
         f"dataset `{DATASET}`. Do not edit by hand: run the command again.", ""]
    skipped = [(t, n) for t in TARGETS for n in (summaries.get(t) or {}).get("skipped", [])]
    if not got:
        L += ["No complete experiments found yet. Run `py tools/langsmith_eval.py run rules-classic` first.", ""]
        if skipped:
            L += ["Incomplete experiments skipped: " + "; ".join(n for _, n in skipped) + ".", ""]
        return "\n".join(L)
    L += ["## Experiments", "", "| Target | Experiment | Commit | Examples | Errored |", "|---|---|---|---|---|"]
    for t in got:
        x = summaries[t]
        L.append(f"| {t} | {x['name']} | {x['commit']} | {x['runs']} | {x['errors']} |")
    if miss:
        L += ["", "Not run yet: " + ", ".join(miss) + "."]
    if skipped:
        L += ["", "Skipped because they did not cover their full planned sample (a newer experiment at the same commit that stopped part way): "
              + "; ".join(n for _, n in skipped) + ". Each target above shows the latest experiment that did."]
    gaps = [(t, k, len(s(t, k) or []), x["runs"] - x["errors"]) for t in got if not t.startswith("copilot")
            for x in [summaries[t]] for k in CORE_KEYS if len(s(t, k) or []) != x["runs"] - x["errors"]]
    if gaps:
        L += ["", "WARNING: scores are missing. Every example should have a score for each of these, so figures for them cover fewer "
              "examples than ran and are not comparable between targets: "
              + "; ".join(f"{t} {k} has {n} of {e}" for t, k, n, e in gaps) + ". Run the experiment again."]
    ext = [t for t in got if not t.startswith("copilot")]
    if ext:
        L += ["", "## Reading and deciding", "",
              "| Target | Decision accuracy | Field accuracy | iban and po_number filled | Unsafe approvals | False rejections |",
              "|---|---|---|---|---|---|"]
        for t in ext:
            L.append(f"| {t} | {_pct(_mean(s(t, 'decision_correct')))} | {_pct(_mean(s(t, 'field_accuracy')))} | "
                     f"{_pct(_mean(s(t, 'iban_po_filled')))} | {_count(s(t, 'unsafe_auto_approval'))} | {_count(s(t, 'false_rejection'))} |")
    cop = [t for t in got if t.startswith("copilot")]
    if cop:
        L += ["", "## Copilot", "",
              "| Target | Agreement with the reviewer decision (answered) | Deferred | Unsafe approve suggestions |", "|---|---|---|---|"]
        for t in cop:
            L.append(f"| {t} | {_pct(_mean(s(t, 'copilot_agreement')))} (n={len(s(t, 'copilot_agreement') or [])}) | "
                     f"{_count(s(t, 'copilot_deferred'))} | {_count(s(t, 'unsafe_approve_suggestion'))} |")
    L += ["", "## Tokens and latency", "", "p50 / p95 over the examples of each experiment. Latency leaves out the time spent waiting "
          "for the `--rpm` pacing; retry back-off stays in.", "",
          "| Target | Tokens (in + out) p50 / p95 | Latency p50 / p95 (seconds) |", "|---|---|---|"]
    for t in got:
        L.append(f"| {t} | {_pq(s(t, 'tokens'))} | {_pq(s(t, 'latency_ms'), 1000, 2)} |")
    L += ["", "## Sample sizes", ""]
    for t in got:
        m = summaries[t]["meta"]
        extra = f", stratified sample, seed {m.get('seed')}, limit {m.get('limit')}, {m.get('rpm')} calls a minute" if "limit" in m else ", all samples"
        L.append(f"- {t}: {summaries[t]['runs'] - summaries[t]['errors']} scored of {summaries[t]['runs']} run{extra}.")
    L += ["", "## Caveats", "",
          "- The data is synthetic: 92 made-up invoices from one generator, with an answer key written by the same people who wrote the rules. "
          "It shows whether the pipeline does what we designed, not how it would do on real invoices.",
          "- The AI targets and the copilot targets are small samples (see above). With n this small, a difference of a few points is "
          "within noise; read these as a first look, not a ranking. A single invoice moves a percentage by 5 to 10 points.",
          "- p95 over a few dozen values is close to the maximum. Treat it as the slowest case seen, not a stable estimate.",
          "- Free-tier rate limits distort latency: the pacing wait is subtracted, but retries after a 429 (the raw extractor's own retry "
          "and LangChain's built-in retries) stay in, and they hit whichever stack happened to run into the limit.",
          "- Tokens come from each provider's own count of the calls it saw. The raw extractor sends a PDF as a file; the LangChain "
          "extractor sends up to three rendered page images, so their token counts are not like for like on PDFs.",
          "- Field accuracy here is the mean of each invoice's share of right fields, so it can differ a little from the pooled figure of "
          "`py -m invoice_desk.evaluation`. Unsafe approvals, false rejections, unsafe approve suggestions and deferrals are counts of examples.",
          "- Errored examples (a failed AI call, a rate limit that stopped the run) are left out of every score, never replaced by a "
          "fallback. A run that stopped early has fewer scored examples than its limit.",
          "- The copilot's right answer is our own table (`REVIEWER_DECISION` and `REVIEWER_OVERRIDES` in `evaluation.py`), written down so "
          "it can be argued with. Agreement is counted over the invoices it did not defer.",
          "- The two copilot stacks do not see the same tool descriptions (LangChain builds them from docstrings); see the differences in "
          "`docs/plans/langgraph.md`.",
          "- The copilot stacks differ in tool-schema size (the raw stack sends hand-written declarations, the LangChain stack sends the "
          "schemas it builds from the tool functions). That is the likely cause of the difference in tokens between them, and it is "
          "not a measurement of how much each one reasons.",
          "- Latency on the free tier is not comparable between runs: Google's limits and queueing change with the time of day and with "
          "what else the key was used for, so two experiments run on different days or minutes can differ for reasons outside the code.",
          "- An experiment name ending in `-dirty` was run from a working tree with uncommitted changes, so its commit does not fully "
          "describe the code.", ""]
    return "\n".join(L)


def cmd_report(args, client=None) -> int:
    if not (os.environ.get("LANGSMITH_API_KEY") or "").strip() and client is None:
        sys.exit('set LANGSMITH_API_KEY first, in PowerShell:  $env:LANGSMITH_API_KEY = "<your key>"')
    client = client or tracing.get_client()
    text = render_report(collect(client))
    out = Path(args.out) if args.out else REPORT
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"wrote {out}")
    return 0


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="LangSmith dataset, experiments and report for invoice-desk.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("dataset", help=f'upload the 92 samples as dataset "{DATASET}" (safe to repeat)')
    p = sub.add_parser("run", help="run one experiment")
    p.add_argument("target", choices=TARGETS)
    p.add_argument("--limit", type=int, default=None, help="examples for the ai-* (default 20) and copilot-* (default 10) targets")
    p.add_argument("--rpm", type=float, default=4.0, help="Gemini calls a minute (default 4)")
    p.add_argument("--model", default="", help="Gemini model name; the provider default when omitted")
    p.add_argument("--plan", action="store_true", help="print the samples that would run and stop; no LangSmith or Gemini call")
    p = sub.add_parser("report", help="write the comparison from the latest experiments")
    p.add_argument("--out", default="", help=f"output file (default {REPORT.relative_to(ROOT)})")
    args = ap.parse_args(argv)
    return dict(dataset=cmd_dataset, run=cmd_run, report=cmd_report)[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
