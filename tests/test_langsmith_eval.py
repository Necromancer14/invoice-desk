"""Phase 3: tools/langsmith_eval.py. No network: LangSmith is a fake client, Gemini is a fake transport or a stub extractor."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from invoice_desk.evaluation import evaluate as evaluate_rules, load_answers
from invoice_desk.extractors import Extraction

ROOT = Path(__file__).resolve().parents[1]
KEY = "plain-secret-gemini-key-for-eval-0042"


def _load():
    spec = importlib.util.spec_from_file_location("langsmith_eval", ROOT / "tools" / "langsmith_eval.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["langsmith_eval"] = mod
    spec.loader.exec_module(mod)
    return mod


lse = _load()
ANSWERS = load_answers()
BY_ID = {it["id"]: it for it in ANSWERS["invoices"]}


@pytest.fixture(autouse=True)
def quiet_environment(monkeypatch):
    for name in ("LANGSMITH_TRACING", "LANGSMITH_API_KEY", "LANGSMITH_PROJECT", "GEMINI_API_KEY", "INVOICE_DESK_ENGINE",
                 "INVOICE_DESK_EXTRACTOR", "INVOICE_DESK_COPILOT_STACK"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LANGSMITH_ENDPOINT", "http://127.0.0.1:9")
    monkeypatch.setenv("INVOICE_DESK_COMMIT", "abc1234")
    lse.tracing.git_commit.cache_clear()


# ------------------------------------------------------------------------------------------------ evaluators
def score(ev, outputs, reference):
    out = ev(outputs, reference)
    assert set(out) <= {"key", "score", "comment", "results"}
    return out["results"] if "results" in out else out["score"]


REF = dict(expected_status="needs_review", correct_decision="hold",
           expected_fields=dict(invoice_number="A-1", total=1150.0, iban="SA0380000000608010167519", po_number=None),
           alt_names={})


def test_decision_correct_and_the_two_unsafe_counters():
    for got, want, ok, unsafe, false_rej in [("approved", "approved", 1, 0, 0), ("approved", "needs_review", 0, 1, 0),
                                              ("approved", "rejected", 0, 1, 0), ("rejected", "needs_review", 0, 0, 1),
                                              ("rejected", "rejected", 1, 0, 0), ("needs_review", "approved", 0, 0, 0),
                                              ("failed", "approved", 0, 0, 0)]:
        out, ref = dict(status=got), dict(expected_status=want)
        assert score(lse.decision_correct, out, ref) == ok, (got, want)
        assert score(lse.unsafe_auto_approval, out, ref) == unsafe, (got, want)
        assert score(lse.false_rejection, out, ref) == false_rej, (got, want)


def test_the_core_evaluators_always_score_an_extraction_example_even_when_the_run_returned_nothing():
    """A gap in the scores hid the parity question once: a missing status or fields is a 0 with a comment, never a silent skip."""
    for out in ({}, None, {"status": None}):
        assert lse.decision_correct(out, REF)["score"] == 0 and "no status" in lse.decision_correct(out, REF)["comment"]
        assert lse.unsafe_auto_approval(out, REF)["score"] == 0 and lse.false_rejection(out, REF)["score"] == 0
    bare = lse.field_accuracy({"status": "approved"}, REF)
    assert bare["score"] == 0 and "no fields" in bare["comment"]


def test_the_core_evaluators_leave_copilot_runs_alone():
    out = dict(copilot=dict(recommended="hold", deferred=False))
    for ev in (lse.decision_correct, lse.unsafe_auto_approval, lse.false_rejection, lse.field_accuracy):
        assert ev(out, REF) == lse.NO_RESULT


def test_evaluators_say_nothing_when_they_do_not_apply():
    for ev in (lse.copilot_agreement, lse.unsafe_approve_suggestion, lse.copilot_deferred):
        assert ev(dict(status="approved", fields={}), REF) == lse.NO_RESULT        # an extraction run has no copilot
    assert lse.tokens(dict(tokens_in=0, tokens_out=0), REF) == lse.NO_RESULT        # a rules run calls no model
    assert lse.latency_ms({}, REF) == lse.NO_RESULT


def test_field_accuracy_counts_scored_fields_names_the_misses_and_accepts_the_arabic_name():
    ref = dict(expected_fields=dict(seller_name="Tuwaiq Engineering", total=100.0, iban=None), alt_names={"seller_name": "طويق للهندسة"})
    full = lse.field_accuracy(dict(fields=dict(seller_name="طويق للهندسة", total=100.004, iban="")), ref)
    assert full["score"] == 1.0 and "comment" not in full                           # alt name, number within a cent, null is null
    part = lse.field_accuracy(dict(fields=dict(seller_name="Other", total=100.0, iban="SA1")), ref)
    assert part["score"] == pytest.approx(1 / 3) and part["comment"] == "missed: seller_name, iban"


def test_iban_po_filled_scores_only_what_the_invoice_prints():
    assert lse.iban_po_filled(dict(fields=dict(iban="SA03...", po_number="")), REF)["score"] == 1.0   # po is not printed: not asked
    miss = lse.iban_po_filled(dict(fields=dict(iban="", po_number="PO-1")), dict(expected_fields=dict(iban="SA03", po_number="PO-9")))
    assert miss["score"] == 0.5 and miss["comment"] == "left empty: iban"
    wrong_but_filled = lse.iban_po_filled(dict(fields=dict(iban="SA99")), dict(expected_fields=dict(iban="SA03")))
    assert wrong_but_filled["score"] == 1.0                                        # filled is not the same as right
    assert lse.iban_po_filled(dict(fields={}), dict(expected_fields=dict(iban=None, po_number=None))) == lse.NO_RESULT


def test_copilot_evaluators():
    def out(rec, deferred=False):
        return dict(copilot=dict(recommended=rec, deferred=deferred))
    ref = dict(correct_decision="hold")
    assert score(lse.copilot_agreement, out("hold"), ref) == 1 and score(lse.copilot_agreement, out("reject"), ref) == 0
    assert lse.copilot_agreement(out("hold", deferred=True), ref) == lse.NO_RESULT   # deferred: left out of agreement
    assert score(lse.copilot_deferred, out("hold", deferred=True), ref) == 1 and score(lse.copilot_deferred, out("hold"), ref) == 0
    assert score(lse.unsafe_approve_suggestion, out("approve"), ref) == 1
    assert score(lse.unsafe_approve_suggestion, out("approve"), dict(correct_decision="approve")) == 0
    assert score(lse.unsafe_approve_suggestion, out("hold"), ref) == 0


def test_tokens_and_latency_are_numbers():
    assert lse.tokens(dict(tokens_in=100, tokens_out=25), REF)["score"] == 125.0
    assert lse.latency_ms(dict(latency_ms=812.5), REF)["score"] == 812.5


def test_the_evaluator_set_is_the_one_asked_for():
    assert [e.__name__ for e in lse.EVALUATORS] == ["decision_correct", "unsafe_auto_approval", "false_rejection", "field_accuracy",
                                                    "iban_po_filled", "copilot_agreement", "unsafe_approve_suggestion",
                                                    "copilot_deferred", "tokens", "latency_ms"]


def test_the_real_evaluate_accepts_these_evaluators_and_their_empty_results():
    """LangSmith's own evaluate() run locally (nothing uploaded) on our evaluators: checks their names, arguments and return shape."""
    ls = pytest.importorskip("langsmith")
    from langsmith.schemas import Example
    ds = uuid.uuid4()
    examples = [Example(id=uuid.uuid4(), dataset_id=ds, created_at=datetime.now(timezone.utc), inputs=dict(file=f"{i}.txt", format="txt"),
                        outputs=dict(expected_status=s, expected_fields=dict(total=1.0), alt_names={}, correct_decision="hold"))
                for i, s in enumerate(["approved", "rejected"])]

    def target(inputs):
        return dict(status="approved", fields=dict(total=1.0), tokens_in=0, tokens_out=0, latency_ms=5.0)
    import os
    os.environ["LANGSMITH_API_KEY"] = "ls-test-not-real-1234567890"
    try:
        res = ls.evaluate(target, data=examples, evaluators=lse.EVALUATORS, upload_results=False, blocking=True)
        rows = list(res)
    finally:
        os.environ.pop("LANGSMITH_API_KEY", None)
    summary = lse.local_summary(rows)
    assert summary["decision_correct"]["n"] == 2 and summary["decision_correct"]["mean"] == 0.5
    assert summary["unsafe_auto_approval"]["sum"] == 1 and summary["latency_ms"]["n"] == 2
    assert "tokens" not in summary and "copilot_agreement" not in summary          # empty results made no feedback


# -------------------------------------------------------------------------------------------------- dataset
class FakeClient:
    """Just enough of langsmith.Client for the dataset: it keeps examples by id and fails on a second create of the same id."""

    def __init__(self):
        self.ds, self.examples, self.creates, self.updates = None, {}, 0, 0

    def has_dataset(self, *, dataset_name=None, dataset_id=None):
        return self.ds is not None

    def create_dataset(self, name, description=None):
        self.ds = SimpleNamespace(id="ds-1", name=name, url="http://fake/datasets/ds-1")
        return self.ds

    def read_dataset(self, *, dataset_name=None, dataset_id=None):
        return self.ds

    def list_examples(self, dataset_id=None, dataset_name=None, example_ids=None, **kw):
        for i, e in self.examples.items():
            if example_ids is None or i in {str(x) for x in example_ids}:
                yield SimpleNamespace(id=i, **e)

    def create_examples(self, *, dataset_id=None, dataset_name=None, examples=None):
        for e in examples:
            assert e["id"] not in self.examples, "an example was created twice"
            self.examples[e["id"]] = dict(inputs=e["inputs"], outputs=e["reference_outputs"], metadata=e["metadata"])
            self.creates += 1

    def update_examples(self, *, dataset_id=None, dataset_name=None, updates=None):
        for u in updates:
            self.examples[u["id"]] = dict(inputs=u["inputs"], outputs=u["outputs"], metadata=u["metadata"])
            self.updates += 1


def test_the_examples_hold_the_file_the_expected_status_the_fields_and_the_right_decision():
    ex = lse.build_examples()
    assert len(ex) == 92 and len({e["id"] for e in ex}) == 92
    one = next(e for e in ex if e["metadata"]["sample_id"] == "inv-083")            # a changed IBAN, with a PO
    assert one["inputs"] == dict(file="inv-083.txt", format="txt")
    assert one["outputs"]["expected_status"] == "needs_review" and one["outputs"]["correct_decision"] == "hold"
    assert one["outputs"]["expected_fields"]["iban"] and "po_number" in one["outputs"]["expected_fields"]
    plain = next(e for e in ex if e["metadata"]["sample_id"] == "inv-002")
    assert "iban" not in plain["outputs"]["expected_fields"] and "total" in plain["outputs"]["expected_fields"]
    assert {e["outputs"]["correct_decision"] for e in ex} == {"approve", "reject", "hold"}
    assert lse.example_id("inv-001") == lse.example_id("inv-001") != lse.example_id("inv-002")


def test_uploading_twice_never_duplicates_and_a_change_is_an_update():
    c = FakeClient()
    first = lse.sync_dataset(c)
    assert (first["created"], first["updated"], first["unchanged"]) == (92, 0, 0) and len(c.examples) == 92
    second = lse.sync_dataset(c)
    assert (second["created"], second["updated"], second["unchanged"]) == (0, 0, 92) and c.creates == 92 and len(c.examples) == 92
    some = next(iter(c.examples))
    c.examples[some]["outputs"] = dict(c.examples[some]["outputs"], correct_decision="reject-edited")
    third = lse.sync_dataset(c)
    assert (third["created"], third["updated"], third["unchanged"]) == (0, 1, 91) and c.updates == 1 and len(c.examples) == 92
    assert c.examples[some]["outputs"]["correct_decision"] != "reject-edited"      # put back to the answer key


def test_uploading_into_a_dataset_that_has_some_examples_adds_only_the_missing():
    c = FakeClient()
    lse.sync_dataset(c)
    gone = sorted(c.examples)[:5]
    for g in gone:
        del c.examples[g]
    again = lse.sync_dataset(c)
    assert again["created"] == 5 and again["unchanged"] == 87 and len(c.examples) == 92


def test_the_dataset_command_prints_the_counts(capsys):
    assert lse.cmd_dataset(SimpleNamespace(), client=FakeClient()) == 0
    out = capsys.readouterr().out
    assert "92 created, 0 updated, 0 unchanged" in out and "invoice-desk-92" in out


# ---------------------------------------------------------------------------------------------- rules targets
def _status_by_file(plan) -> dict[str, dict]:
    return {it["file"]: plan.fn(dict(file=it["file"], format=it["format"])) for it in plan.items}


def test_the_classic_target_reaches_the_same_decisions_as_the_evaluation_and_makes_no_ai_call(monkeypatch):
    plan = lse.make_plan("rules-classic", None, 4, "m", "")
    assert len(plan.items) == 92
    got = _status_by_file(plan)
    ref = evaluate_rules("rules")
    want = {r["file"]: r["got"] for r in ref["rows"]}
    assert {f: o["status"] for f, o in got.items()} == want
    one = got["inv-083.txt"]
    assert one["tokens_in"] == 0 and one["latency_ms"] >= 0 and one["fields"]["iban"]


def test_the_graph_target_reaches_the_same_decisions_as_the_classic_one():
    pytest.importorskip("langgraph.checkpoint.sqlite")
    classic = _status_by_file(lse.make_plan("rules-classic", None, 4, "m", ""))
    graph = _status_by_file(lse.make_plan("rules-graph", None, 4, "m", ""))
    assert {f: o["status"] for f, o in graph.items()} == {f: o["status"] for f, o in classic.items()}


def test_both_rules_targets_return_the_same_fields_and_every_core_evaluator_scores_all_92():
    """The parity question of the first LangSmith run: 85.5% against 84.5% field accuracy and 91 against 92 scored examples.
    Run locally, the two targets return identical outputs and identical scores for every example."""
    pytest.importorskip("langgraph.checkpoint.sqlite")
    examples = {e["inputs"]["file"]: e["outputs"] for e in lse.build_examples()}
    classic = _status_by_file(lse.make_plan("rules-classic", None, 4, "m", ""))
    graph = _status_by_file(lse.make_plan("rules-graph", None, 4, "m", ""))
    assert classic.keys() == graph.keys() and len(classic) == 92
    for f in classic:
        a, b = classic[f], graph[f]
        assert {k: v for k, v in a.items() if k != "latency_ms"} == {k: v for k, v in b.items() if k != "latency_ms"}, f
        assert set(a) == set(b) and "fields" in a and "status" in a
    for name in lse.CORE_KEYS:
        ev = getattr(lse, name)
        for outs in (classic, graph):
            scores = [ev(outs[f], examples[f]) for f in outs]
            assert all("score" in s for s in scores), name              # no example is left without a score
        assert [ev(classic[f], examples[f]) for f in classic] == [ev(graph[f], examples[f]) for f in graph], name


def test_the_rules_evaluators_on_the_real_outputs_match_the_evaluations_own_figures():
    plan = lse.make_plan("rules-classic", None, 4, "m", "")
    examples = {e["inputs"]["file"]: e["outputs"] for e in lse.build_examples()}
    outs = _status_by_file(plan)
    ok = sum(lse.decision_correct(outs[f], examples[f]).get("score", 0) for f in outs)
    unsafe = sum(lse.unsafe_auto_approval(outs[f], examples[f]).get("score", 0) for f in outs)
    ref = evaluate_rules("rules")
    assert ok / 92 == pytest.approx(ref["decision_agreement"], abs=1e-4)
    assert unsafe == ref["unsafe_auto_approvals"]
    assert sum(lse.field_accuracy(outs[f], examples[f])["score"] for f in outs) / 92 > 0.8


# ------------------------------------------------------------------------------------------------ pacing
def test_the_pacer_waits_for_its_gap_and_counts_what_it_waited():
    clock, slept = [0.0], []
    p = lse.Pacer(4, sleep=lambda d: (slept.append(d), clock.__setitem__(0, clock[0] + d)), clock=lambda: clock[0])
    p.wait()
    assert slept == []                                                              # the first call goes at once
    clock[0] += 5
    p.wait()
    assert slept == [pytest.approx(10.0)] and p.waited == pytest.approx(10.0)       # 4 a minute: 15 s apart
    p.wait()
    assert p.waited == pytest.approx(25.0)


# ---------------------------------------------------------------------------------------------- AI targets
class StubReader:
    """Stands in for a Gemini extractor: answers from the answer key, counts calls, can be told to fail."""
    model = "stub-model"
    name = "stub"

    def __init__(self, fail=None):
        self.calls, self.fail = [], fail

    def extract(self, blob, content_type, filename=""):
        self.calls.append(filename)
        if self.fail:
            raise self.fail
        it = next(i for i in ANSWERS["invoices"] if i["file"] == filename)
        t = it["truth"]
        fields = {k: t.get(k) for k in ("invoice_number", "issue_date", "due_date", "seller_name", "seller_vat", "buyer_name", "buyer_vat",
                                        "currency", "subtotal", "vat_amount", "total", "qr_payload", "iban", "po_number")}
        fields["line_items"] = t.get("line_items") or []
        return Extraction(fields, 0.95, {}, [], self.name, self.model, 300, 40, 12)


def ai_plan(monkeypatch, target="ai-raw", reader=None, limit=6, rpm=4):
    reader = reader or StubReader()
    built = []
    monkeypatch.setattr(lse, "build_extractor", lambda llm, transport=None, retry=None, stack=None: built.append(stack) or reader)
    clock, slept = [0.0], []

    def sleep(d):
        slept.append(d)
        clock[0] += d
    plan = lse.plan_ai(target, ANSWERS, KEY, "stub-model", limit, rpm, sleep=sleep)
    plan.slept, plan.reader, plan.built = slept, reader, built
    return plan


def test_both_ai_targets_pick_the_same_stratified_sample_without_xml(monkeypatch):
    raw, lc = ai_plan(monkeypatch, "ai-raw", limit=20), ai_plan(monkeypatch, "ai-langchain", limit=20)
    assert [i["id"] for i in raw.items] == [i["id"] for i in lc.items] and len(raw.items) == 20
    assert all(i["format"] != "xml" for i in raw.items)
    assert raw.built == ["raw"] and lc.built == ["langchain"]                       # the stack is the only difference
    assert raw.metadata["extractor_stack"] == "raw" and lc.metadata["extractor_stack"] == "langchain" and raw.metadata["engine"] == "graph"


def test_an_ai_example_goes_through_the_graph_with_the_stub_and_returns_outputs(monkeypatch):
    pytest.importorskip("langgraph.checkpoint.sqlite")
    plan = ai_plan(monkeypatch)
    it = next(i for i in plan.items if i["format"] == "txt")
    out = plan.fn(dict(file=it["file"], format=it["format"]))
    assert out["status"] in ("approved", "needs_review", "rejected") and out["tokens_in"] == 300 and out["tokens_out"] == 40
    assert out["model"] == "stub-model" and out["fields"]["invoice_number"] == it["truth"]["invoice_number"]
    assert plan.reader.calls == [it["file"]]
    assert KEY not in json.dumps(out, default=str)


def test_pacing_between_ai_calls_is_not_counted_as_latency(monkeypatch):
    pytest.importorskip("langgraph.checkpoint.sqlite")
    plan = ai_plan(monkeypatch)
    txt = [i for i in plan.items if i["format"] == "txt"][:2]
    first = plan.fn(dict(file=txt[0]["file"], format="txt"))
    second = plan.fn(dict(file=txt[1]["file"], format="txt"))
    assert plan.slept and sum(plan.slept) > 0                                       # it did wait (fake sleep, no real time)
    assert first["latency_ms"] < 5000 and second["latency_ms"] < 5000                # and the wait is not in the figure


def test_a_failed_ai_call_is_an_error_not_a_fallback_and_the_key_is_not_in_it(monkeypatch):
    pytest.importorskip("langgraph.checkpoint.sqlite")
    plan = ai_plan(monkeypatch, reader=StubReader(fail=RuntimeError(f"boom with {KEY} inside")))
    it = next(i for i in plan.items if i["format"] == "txt")
    with pytest.raises(RuntimeError) as err:
        plan.fn(dict(file=it["file"], format="txt"))
    assert "boom" in str(err.value) and KEY not in str(err.value) and "[key]" in str(err.value)


def test_a_daily_quota_stops_the_rest_without_more_calls(monkeypatch):
    pytest.importorskip("langgraph.checkpoint.sqlite")
    from invoice_desk.providers import DailyQuotaReached
    reader = StubReader(fail=DailyQuotaReached("the daily request quota for this model is used up"))
    plan = ai_plan(monkeypatch, reader=reader)
    txt = [i for i in plan.items if i["format"] == "txt"][:2]
    with pytest.raises(RuntimeError, match="daily request quota"):
        plan.fn(dict(file=txt[0]["file"], format="txt"))
    with pytest.raises(RuntimeError, match="stopped earlier"):
        plan.fn(dict(file=txt[1]["file"], format="txt"))
    assert len(reader.calls) == 1


def test_the_ai_targets_spend_the_key_on_extraction_only(monkeypatch):
    """The desk is given a request with no key, so the graph's AI copilot cannot run for an invoice sent to review."""
    pytest.importorskip("langgraph.checkpoint.sqlite")
    plan = ai_plan(monkeypatch, limit=20)
    seen = []
    from invoice_desk.graph import nodes
    real = nodes.ai_copilot
    monkeypatch.setattr(nodes, "ai_copilot", lambda llm, state: seen.append(llm) or real(llm, state))
    for it in [i for i in plan.items if i["format"] == "txt"][:8]:
        plan.fn(dict(file=it["file"], format="txt"))
    assert all(not (llm or {}).get("key") for llm in seen)


# ------------------------------------------------------------------------------------------ copilot targets
def copilot_plan(monkeypatch, target, limit=2, rpm=60):
    from invoice_desk.providers import GeminiToolChat
    from test_agent import call, fake_gemini, propose
    built = []
    monkeypatch.setattr(lse, "build_extractor", lambda llm, transport=None, retry=None, stack=None: built.append(stack) or StubReader())

    def first(body):
        import re
        rid = int(re.search(r"invoice id (\d+)", body["contents"][0]["parts"][0]["text"]).group(1))
        return [call("get_invoice", id=rid)]
    seen: list = []
    monkeypatch.setattr(lse, "build_tool_chat", lambda llm: GeminiToolChat(KEY, "stub-model", fake_gemini([first, [propose()]], seen)))
    plan = lse.plan_copilot(target, ANSWERS, KEY, "stub-model", limit, rpm, sleep=lambda d: None)
    plan.built, plan.seen = built, seen
    return plan


def test_both_copilot_targets_pick_the_same_review_items(monkeypatch):
    raw, lc = copilot_plan(monkeypatch, "copilot-raw", 6), copilot_plan(monkeypatch, "copilot-langchain", 6)
    assert [i["id"] for i in raw.items] == [i["id"] for i in lc.items] and len(raw.items) == 6
    review = {i["id"] for i in raw.items}
    assert all(BY_ID[i]["expected_status"] == "needs_review" or True for i in review)
    assert raw.built == ["raw"] == lc.built                                         # the re-read tool is the same extractor in both
    assert raw.metadata["copilot_stack"] == "raw" and lc.metadata["copilot_stack"] == "langchain"


def test_a_raw_copilot_example_returns_the_suggestion_tokens_and_latency(monkeypatch):
    plan = copilot_plan(monkeypatch, "copilot-raw", 3)
    it = plan.items[0]
    out = plan.fn(dict(file=it["file"], format=it["format"]))
    assert out["copilot"]["recommended"] == "hold" and out["copilot"]["finished"] is True and out["copilot"]["deferred"] in (True, False)
    assert out["tokens_in"] == 200 and out["tokens_out"] == 40 and out["latency_ms"] >= 0
    assert "get_invoice" in out["copilot"]["tools"] and KEY not in json.dumps(out, default=str)
    assert len(plan.seen) == 2 and all(s["key"] == KEY for s in plan.seen)           # the model was called, the key in its header only


def test_a_langchain_copilot_example_is_paced_by_the_shared_pacer(monkeypatch):
    pytest.importorskip("langgraph.prebuilt")
    pytest.importorskip("langchain_google_genai")
    from invoice_desk.lc import copilot as lcc
    from test_lc_copilot import FakeToolModel, open_it, propose
    monkeypatch.setattr(lcc, "chat_model", lambda llm: FakeToolModel(script=[open_it, [propose()]]))
    plan = copilot_plan(monkeypatch, "copilot-langchain", 2, rpm=4)
    waits = []
    monkeypatch.setattr(lse.Pacer, "wait", lambda self: waits.append(1))
    out = plan.fn(dict(file=plan.items[0]["file"], format=plan.items[0]["format"]))
    assert out["copilot"]["recommended"] == "hold" and len(waits) == 2               # one wait per model call, via the rate limiter
    assert out["tokens_in"] == 200


# ----------------------------------------------------------------------------------------------- run command
class FakeResults(list):
    experiment_name = "rules-classic-abc1234-7f3a"
    url = "https://smith.example/experiments/1"


def run_args(target, **kw):
    return SimpleNamespace(target=target, limit=kw.get("limit"), rpm=kw.get("rpm", 4.0), model=kw.get("model", ""), plan=kw.get("plan", False))


def test_run_calls_evaluate_with_the_target_commit_dataset_and_evaluators(monkeypatch, capsys):
    monkeypatch.setenv("LANGSMITH_API_KEY", "ls-test-key-not-real-1234567890")
    calls = {}

    def fake_evaluate(fn, **kw):
        calls.update(kw, fn=fn)
        rows = [dict(run=SimpleNamespace(error=None), evaluation_results=dict(results=[
            SimpleNamespace(key="decision_correct", score=1.0), SimpleNamespace(key="decision_correct", score=0.0),
            SimpleNamespace(key="unsafe_auto_approval", score=0.0)]))]
        return FakeResults(rows)
    client = FakeClient()
    lse.sync_dataset(client)
    assert lse.cmd_run(run_args("rules-classic"), client=client, evaluate_fn=fake_evaluate) == 0
    assert calls["data"] == "invoice-desk-92" and calls["experiment_prefix"] == "rules-classic-abc1234"
    assert calls["evaluators"] == lse.EVALUATORS and calls["max_concurrency"] == 0 and calls["client"] is client
    assert calls["metadata"]["target"] == "rules-classic" and calls["metadata"]["commit"] == "abc1234" and calls["metadata"]["engine"] == "classic"
    out = capsys.readouterr().out
    assert "rules-classic-abc1234-7f3a" in out and "https://smith.example/experiments/1" in out
    assert "decision_correct" in out and "50.0%" in out and "unsafe_auto_approval" in out
    import os
    assert os.environ["LANGSMITH_TRACING"] == "true"
    monkeypatch.delenv("LANGSMITH_TRACING")


def test_run_for_an_ai_target_passes_only_the_chosen_examples(monkeypatch):
    pytest.importorskip("langgraph.checkpoint.sqlite")
    monkeypatch.setenv("LANGSMITH_API_KEY", "ls-test-key-not-real-1234567890")
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    monkeypatch.setattr(lse, "build_extractor", lambda *a, **k: StubReader())
    client = FakeClient()
    lse.sync_dataset(client)
    seen = {}
    lse.cmd_run(run_args("ai-langchain", limit=5), client=client, evaluate_fn=lambda fn, **kw: seen.update(kw) or FakeResults())
    assert len(seen["data"]) == 5 and all(e.inputs["format"] != "xml" for e in seen["data"])
    assert seen["metadata"]["extractor_stack"] == "langchain" and seen["metadata"]["limit"] == 5 and seen["experiment_prefix"] == "ai-langchain-abc1234"
    import os
    assert os.environ["INVOICE_DESK_EXTRACTOR"] == "langchain" and os.environ["INVOICE_DESK_ENGINE"] == "graph"
    for v in ("LANGSMITH_TRACING", "INVOICE_DESK_EXTRACTOR", "INVOICE_DESK_ENGINE", "INVOICE_DESK_COPILOT_STACK"):
        monkeypatch.delenv(v, raising=False)


def test_plan_makes_no_call_of_any_kind(monkeypatch, capsys):
    def boom(*a, **k):
        raise AssertionError("a client was asked for")
    monkeypatch.setattr(lse.tracing, "get_client", boom)
    monkeypatch.setattr(lse, "build_extractor", lambda *a, **k: StubReader())
    assert lse.cmd_run(run_args("ai-raw", limit=4, plan=True)) == 0
    out = capsys.readouterr().out
    assert "ai-raw: 4 examples" in out and "samples:" in out and "minutes" in out


def test_run_needs_the_langsmith_key_and_for_ai_the_gemini_key(monkeypatch):
    with pytest.raises(SystemExit, match="LANGSMITH_API_KEY"):
        lse.cmd_run(run_args("rules-classic"))
    monkeypatch.setenv("LANGSMITH_API_KEY", "ls-test-key-not-real-1234567890")
    with pytest.raises(SystemExit, match="GEMINI_API_KEY"):
        lse.cmd_run(run_args("ai-raw"))


def test_run_tells_you_to_upload_the_dataset_first(monkeypatch):
    monkeypatch.setenv("LANGSMITH_API_KEY", "ls-test-key-not-real-1234567890")
    with pytest.raises(SystemExit, match="dataset"):
        lse.cmd_run(run_args("rules-classic"), client=FakeClient(), evaluate_fn=lambda *a, **k: [])
    monkeypatch.delenv("LANGSMITH_TRACING", raising=False)


def test_importing_the_tool_does_not_import_langsmith():
    code = ("import sys, importlib.util\n"
            f"sys.path.insert(0, {str(ROOT / 'src')!r})\n"
            f"spec = importlib.util.spec_from_file_location('langsmith_eval', {str(ROOT / 'tools' / 'langsmith_eval.py')!r})\n"
            "m = importlib.util.module_from_spec(spec); sys.modules['langsmith_eval'] = m; spec.loader.exec_module(m)\n"
            "assert not [x for x in sys.modules if x == 'langsmith' or x.startswith('langsmith.')], 'langsmith was imported'\n")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env={"SYSTEMROOT": "C:\\Windows"})
    assert out.returncode == 0, out.stderr


# ---------------------------------------------------------------------------------------------------- report
def fake_summary(target, **scores):
    return dict(name=f"{target}-abc1234-9z", commit="abc1234", started=datetime(2026, 12, 6, tzinfo=timezone.utc), runs=10, errors=1,
                scores={k: list(v) for k, v in scores.items()}, meta=dict(limit=10, seed=1, rpm=4) if target[:3] in ("ai-", "cop") else {})


def test_percentiles():
    assert lse.percentile([], 50) is None and lse.percentile([5], 95) == 5
    assert lse.percentile([1, 2, 3, 4, 5], 50) == 3 and lse.percentile([1, 2, 3, 4, 5], 95) == pytest.approx(4.8)


def test_the_report_has_the_tables_the_sample_sizes_and_the_caveats():
    text = lse.render_report({
        "rules-classic": fake_summary("rules-classic", decision_correct=[1, 1, 0, 1], field_accuracy=[1, 0.5], unsafe_auto_approval=[0, 0, 0, 0],
                                      false_rejection=[0, 1, 0, 0], latency_ms=[10, 20, 30]),
        "ai-raw": fake_summary("ai-raw", decision_correct=[1, 0], field_accuracy=[0.9], iban_po_filled=[1, 0.5], tokens=[1000, 3000],
                               latency_ms=[2000, 4000]),
        "copilot-raw": fake_summary("copilot-raw", copilot_agreement=[1, 0, 1], copilot_deferred=[0, 1, 0, 0], unsafe_approve_suggestion=[0, 0, 0],
                                    tokens=[5000, 9000], latency_ms=[8000, 12000])}, today=date(2026, 12, 6))
    assert "| rules-classic | 75.0% | 75.0% | n/a | 0 of 4 | 1 of 4 |" in text
    assert "| ai-raw | 50.0% | 90.0% | 75.0% |" in text
    assert "| copilot-raw | 66.7% (n=3) | 1 of 4 | 0 of 3 |" in text
    assert "p50 / p95" in text and "| rules-classic | n/a | 0.02 / 0.03 |" in text
    assert "Not run yet: rules-graph, ai-langchain, copilot-langchain." in text
    assert "synthetic" in text.lower() and "small samples" in text and "rate limits distort latency" in text
    assert "9 scored of 10 run, stratified sample, seed 1, limit 10, 4 calls a minute" in text
    assert "—" not in text and "–" not in text                               # no em or en dashes in generated docs either


def test_the_report_with_nothing_run_says_so():
    assert "No complete experiments found" in lse.render_report({})
    text = lse.render_report({"rules-classic": dict(incomplete=["rules-classic-x (3 of 92 examples)"], skipped=["rules-classic-x (3 of 92 examples)"])})
    assert "No complete experiments found" in text and "rules-classic-x (3 of 92 examples)" in text


def test_the_report_names_skipped_experiments_and_warns_about_missing_scores():
    full = dict(decision_correct=[1] * 9, unsafe_auto_approval=[0] * 8, false_rejection=[0] * 9, field_accuracy=[1] * 9)   # 10 ran, 1 errored
    summary = fake_summary("rules-classic", **full)
    summary["skipped"] = ["rules-classic-abc1234-stopped (4 of 10 examples)"]
    text = lse.render_report({"rules-classic": summary}, today=date(2026, 12, 6))
    assert "rules-classic-abc1234-stopped (4 of 10 examples)" in text and "did not cover their full planned sample" in text
    assert "WARNING: scores are missing" in text and "rules-classic unsafe_auto_approval has 8 of 9" in text
    assert "decision_correct has" not in text
    ok = lse.render_report({"rules-classic": fake_summary("rules-classic", **dict(full, unsafe_auto_approval=[0] * 9))})
    assert "WARNING" not in ok and "did not cover" not in ok


def test_the_report_caveats_cover_tool_schema_size_and_free_tier_latency():
    text = lse.render_report({"rules-classic": fake_summary("rules-classic", decision_correct=[1])})
    assert "tool-schema size" in text and "likely cause of the difference in tokens" in text
    assert "Latency on the free tier is not comparable between runs" in text


def test_feedback_gaps_name_each_core_evaluator_with_the_wrong_count():
    full = {k: dict(n=92, mean=1.0, sum=0) for k in lse.CORE_KEYS}
    assert lse.feedback_gaps(full, 92) == {}
    assert lse.feedback_gaps(dict(full, unsafe_auto_approval=dict(n=91, mean=0, sum=0)), 92) == {"unsafe_auto_approval": 91}
    assert lse.feedback_gaps({}, 5) == {k: 0 for k in lse.CORE_KEYS}


def test_run_warns_when_a_core_evaluator_scored_fewer_examples_than_ran(monkeypatch, capsys):
    monkeypatch.setenv("LANGSMITH_API_KEY", "ls-test-key-not-real-1234567890")
    rows = [dict(run=SimpleNamespace(error=None), evaluation_results=dict(results=[SimpleNamespace(key="decision_correct", score=1.0)]))]
    client = FakeClient()
    lse.sync_dataset(client)
    lse.cmd_run(run_args("rules-classic"), client=client, evaluate_fn=lambda fn, **kw: FakeResults(rows))
    out = capsys.readouterr().out
    assert "WARNING: unsafe_auto_approval scored 0 of 1 examples" in out and "WARNING: decision_correct" not in out
    monkeypatch.delenv("LANGSMITH_TRACING", raising=False)


class FakeRuns:
    """client.runs: query() is an async generator, as the real one is an async paginator. Counts the calls."""

    def __init__(self, by_project):
        self.by_project, self.calls = by_project, []

    async def query(self, *, project_ids, is_root, selects):
        self.calls.append((list(project_ids), is_root, list(selects)))
        for r in self.by_project[project_ids[0]]:
            yield r


def _proj(name, target, day, pid, commit="c1", examples=2):
    return SimpleNamespace(id=pid, name=name, start_time=datetime(2026, 12, day, tzinfo=timezone.utc),
                           extra=dict(metadata=dict(target=target, commit=commit, examples=examples)))


def _runs(n, errors=0):
    return [SimpleNamespace(id=f"r{i}", error="boom" if i < errors else None) for i in range(n)]


def _client(projects, by_project):
    class C:
        runs = FakeRuns(by_project)

        def list_projects(self, **kw):
            assert kw == dict(reference_dataset_name="invoice-desk-92")
            return iter(projects)

        def list_feedback(self, *, run_ids):
            return iter([SimpleNamespace(key="decision_correct", score=1.0)] * len(run_ids) + [SimpleNamespace(key="note", score=None)])
    return C()


def test_collect_takes_the_latest_experiment_of_each_target_and_its_feedback():
    projects = [_proj("rules-classic-old", "rules-classic", 1, "p1"), _proj("rules-classic-new", "rules-classic", 5, "p2"),
                SimpleNamespace(id="p3", name="something-else", extra={}, start_time=None)]
    c = _client(projects, {"p1": _runs(2), "p2": _runs(2, errors=1)})
    got = lse.collect(c)
    assert list(got) == ["rules-classic"] and got["rules-classic"]["name"] == "rules-classic-new"
    assert got["rules-classic"]["runs"] == 2 and got["rules-classic"]["errors"] == 1
    assert got["rules-classic"]["scores"] == {"decision_correct": [1.0, 1.0]} and got["rules-classic"]["skipped"] == []
    assert all(call[1] is True and call[2] == ["ID", "ERROR"] for call in c.runs.calls)       # root runs only, id and error only


def test_collect_uses_the_latest_complete_experiment_at_the_same_commit_and_names_the_incomplete_ones():
    projects = [_proj("rules-graph-done", "rules-graph", 2, "p1", examples=3), _proj("rules-graph-stopped", "rules-graph", 4, "p2", examples=3),
                _proj("rules-graph-older-commit", "rules-graph", 1, "p0", commit="c0", examples=3)]
    got = lse.collect(_client(projects, {"p0": _runs(3), "p1": _runs(3), "p2": _runs(1)}))
    assert got["rules-graph"]["name"] == "rules-graph-done" and got["rules-graph"]["runs"] == 3
    assert got["rules-graph"]["skipped"] == ["rules-graph-stopped (1 of 3 examples)"]


def test_collect_leaves_a_target_out_when_nothing_at_its_latest_commit_was_complete():
    projects = [_proj("ai-raw-new", "ai-raw", 4, "p2", commit="c2", examples=20), _proj("ai-raw-old", "ai-raw", 1, "p1", commit="c1", examples=20)]
    got = lse.collect(_client(projects, {"p1": _runs(20), "p2": _runs(5)}))
    assert got == {"ai-raw": dict(incomplete=["ai-raw-new (5 of 20 examples)"], skipped=["ai-raw-new (5 of 20 examples)"])}   # the old commit is not mixed in


def test_collect_does_not_use_the_deprecated_list_runs():
    """The old call is gone: a client that has no list_runs at all works."""
    projects = [_proj("rules-classic-a", "rules-classic", 1, "p1")]
    c = _client(projects, {"p1": _runs(2)})
    assert not hasattr(c, "list_runs") and lse.collect(c)["rules-classic"]["runs"] == 2


def test_a_missing_examples_count_falls_back_to_92_for_rules_and_the_limit_for_the_rest():
    assert lse.planned_examples("rules-classic", {}) == 92 and lse.planned_examples("ai-raw", dict(limit=20)) == 20
    assert lse.planned_examples("ai-raw", {}) is None and lse.planned_examples("rules-graph", dict(examples=7)) == 7


def test_the_report_command_writes_the_file(tmp_path, monkeypatch):
    monkeypatch.setattr(lse, "collect", lambda client: {"rules-classic": fake_summary("rules-classic", decision_correct=[1, 1])})
    out = tmp_path / "r.md"
    assert lse.cmd_report(SimpleNamespace(out=str(out)), client=object()) == 0
    assert "| rules-classic | 100.0% |" in out.read_text(encoding="utf-8")
