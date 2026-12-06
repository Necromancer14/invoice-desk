"""Phase 3: optional LangSmith tracing. No network: LangSmith is a mock client that records what would be sent."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import pytest

from invoice_desk import tracing
from invoice_desk.desk import Desk
from invoice_desk.providers import GeminiExtractor
from invoice_desk.rules import Ctx, decide, run_rules

from conftest import GOOD, TODAY

SRC = str(Path(__file__).resolve().parents[1] / "src")
KEY = "plain-secret-key-for-tracing-test-0042"          # deliberately not shaped like a Google key
LS_KEY = "ls-test-key-not-real-1234567890"
LLM = {"provider": "gemini", "key": KEY}
ANSWER = {"invoice_number": "A-1", "issue_date": "2026-10-01", "seller_name": "Acme Trading", "seller_vat": "300000000000003",
          "currency": "SAR", "subtotal": 1000, "vat_amount": 150, "total": 1150, "field_confidence": {"total": 0.9},
          "line_items": [], "notes": []}


def _transport():
    return httpx.MockTransport(lambda req: httpx.Response(200, json={
        "candidates": [{"content": {"parts": [{"text": json.dumps(ANSWER)}]}}],
        "usageMetadata": {"promptTokenCount": 50, "candidatesTokenCount": 20}}))


def _ai_desk() -> Desk:
    """A desk whose AI reader is the raw Gemini extractor on a fake HTTP server, built from the request's key."""
    return Desk(":memory:", today=TODAY, sync=True,
                extractor_factory=lambda mode, llm: GeminiExtractor(llm["key"], "gemini-test", _transport()))


@pytest.fixture(autouse=True)
def quiet_environment(monkeypatch):
    """Nothing here may reach a real LangSmith: no keys, tracing off, and an endpoint nobody listens on."""
    for name in ("LANGSMITH_TRACING", "LANGSMITH_API_KEY", "LANGSMITH_PROJECT", "LANGCHAIN_TRACING_V2", "LANGCHAIN_API_KEY",
                 "INVOICE_DESK_ENGINE", "INVOICE_DESK_EXTRACTOR", "INVOICE_DESK_COPILOT_STACK", "GEMINI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LANGSMITH_ENDPOINT", "http://127.0.0.1:9")
    monkeypatch.setenv("INVOICE_DESK_COMMIT", "abc1234")
    monkeypatch.setattr(tracing, "_client", None)


@pytest.fixture
def mock_client(monkeypatch):
    """Tracing switched on, with a mock in place of the LangSmith client. Whatever the app would send is in its calls."""
    pytest.importorskip("langsmith")
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", LS_KEY)
    client = MagicMock(name="langsmith_client")
    monkeypatch.setattr(tracing, "get_client", lambda: client)
    return client


def sent(client) -> str:
    """Everything the mock client was handed, as one string."""
    return " ".join(repr(c) for c in client.mock_calls)


def span_names(client) -> list[str]:
    names = []
    for c in client.mock_calls:
        if c[0].endswith("create_run"):
            names.append(c.kwargs.get("name"))
    return names


# ------------------------------------------------------------------------------------------------- switch
def test_tracing_is_off_by_default_and_sends_nothing(monkeypatch):
    called = MagicMock()
    monkeypatch.setattr(tracing, "get_client", called)
    d = _ai_desk()
    rid = d.submit("a.txt", GOOD.encode(), "text/plain", "x", mode="ai", llm=LLM)
    assert d.get_run(rid)["status"] in ("approved", "needs_review", "rejected")
    called.assert_not_called()
    assert tracing.enabled() is False


@pytest.mark.parametrize("env", [{"LANGSMITH_TRACING": "true"}, {"LANGSMITH_API_KEY": LS_KEY},
                                 {"LANGSMITH_TRACING": "false", "LANGSMITH_API_KEY": LS_KEY}])
def test_both_the_flag_and_the_key_are_needed(monkeypatch, env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    called = MagicMock()
    monkeypatch.setattr(tracing, "get_client", called)
    assert tracing.enabled() is False
    assert decide([]) == "approved"
    called.assert_not_called()


def test_the_core_app_and_the_classic_engine_never_import_langsmith():
    code = ("import sys\n"
            "from invoice_desk.desk import Desk\n"
            "from invoice_desk.api import create_app\n"
            "from invoice_desk import tracing\n"
            "d = Desk(':memory:', sync=True, engine='classic')\n"
            "rid = d.submit('a.txt', b'Invoice No: 1', 'text/plain', 'x', mode='rules')\n"
            "d.review_queue(); d.reset('x')\n"
            "assert not [m for m in sys.modules if m == 'langsmith' or m.startswith('langsmith.')], 'langsmith was imported'\n")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         env={"PYTHONPATH": SRC, "SYSTEMROOT": "C:\\Windows"})
    assert out.returncode == 0, out.stderr


def test_switched_on_without_langsmith_installed_the_app_just_runs(monkeypatch):
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", LS_KEY)
    monkeypatch.setattr(tracing, "_langsmith", lambda: None)
    assert decide([]) == "approved"


def test_the_langchain_extra_asks_for_langsmith():
    text = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    assert '"langsmith>=0.16,<1"' in text


# ---------------------------------------------------------------------------------------------- redaction
def test_redact_blanks_keys_objects_and_bytes():
    out = tracing.redact({"llm": {"provider": "gemini", "key": KEY, "model": "m"}, "blob": b"x" * 500, "desk": Desk(":memory:"),
                          "note": f"the key {KEY} is in this text", "headers": {"X-LLM-Key": KEY, "Authorization": "Bearer abc"}})
    assert out["llm"] == {"provider": "gemini", "key": "[key]", "model": "m"}
    assert out["blob"] == "<500 bytes>" and out["desk"] == "<Desk>"
    assert KEY not in json.dumps(out) and out["note"] == "the key [key] is in this text"
    assert out["headers"] == {"X-LLM-Key": "[key]", "Authorization": "[key]"}


def test_redact_finds_a_key_that_comes_before_the_dict_that_holds_it():
    out = tracing.redact({"a": f"first mention of {KEY}", "llm": {"key": KEY}})
    assert KEY not in json.dumps(out)


def test_redact_knows_the_shape_of_google_and_langsmith_keys_and_the_environment(monkeypatch):
    google, ls = "AIza" + "x" * 35, "lsv2_pt_" + "a" * 30
    monkeypatch.setenv("GEMINI_API_KEY", "env-gemini-key-value-777")
    out = json.dumps(tracing.redact([google, ls, "env-gemini-key-value-777 in text"]))
    assert google not in out and ls not in out and "env-gemini-key-value-777" not in out


def test_redact_leaves_rule_keys_metric_names_and_check_fields_alone():
    """Real traces showed "[key]" for a rule key and a metric name: a bare "key" entry is not a secret outside llm."""
    rule_results = [{"key": "vendor-iban", "name": "IBAN matches the vendor", "status": "fail"},
                    {"key": "seller-vat-format", "name": "Seller VAT format", "status": "pass"}]
    reasons = [{"check": "vendor-iban", "effect": "hold", "source": "check"}]
    metric = {"key": "latency_ms", "score": 3043.3}
    outputs = {"latency_ms": 3043.3, "tokens_in": 50, "extract_ms": 12, "confidence": 0.9, "results": rule_results, "reasons": reasons,
               "evaluation": metric, "status": "needs_review", "llm": {"provider": "gemini", "key": KEY, "model": "m"}}
    out = tracing.redact(outputs)
    assert out["results"] == rule_results and out["reasons"] == reasons and out["evaluation"] == metric
    assert {k: out[k] for k in ("latency_ms", "tokens_in", "extract_ms", "confidence", "status")} == \
        {k: outputs[k] for k in ("latency_ms", "tokens_in", "extract_ms", "confidence", "status")}
    assert out["llm"]["key"] == "[key]" and KEY not in json.dumps(out)
    # redacting the rule keys must not turn them into secrets for what comes next, in this process
    again = tracing.redact({"check": "vendor-iban", "latency_ms": 12, "note": "see vendor-iban and latency_ms"})
    assert again == {"check": "vendor-iban", "latency_ms": 12, "note": "see vendor-iban and latency_ms"}


def test_redact_still_blanks_the_key_of_an_llm_shaped_dict_wherever_it_sits():
    out = tracing.redact({"request": {"provider": "gemini", "key": KEY}, "kwargs": {"llm": {"key": KEY}}, "rule": {"key": "vendor-iban"}})
    assert out["request"]["key"] == "[key]" and out["kwargs"]["llm"]["key"] == "[key]" and out["rule"] == {"key": "vendor-iban"}
    assert KEY not in json.dumps(out)


def test_redact_replaces_only_the_exact_secret_in_text():
    out = tracing.redact({"llm": {"key": KEY}, "text": f"prefix {KEY} suffix, but {KEY[:-4]} is only a part"})
    assert out["text"].startswith("prefix [key] suffix") and KEY not in json.dumps(out)


def test_redact_handles_a_rules_context_and_dates():
    out = tracing.redact({"ctx": Ctx(today=TODAY), "when": TODAY})
    assert out["when"] == "2026-11-05" and out["ctx"]["today"] == "2026-11-05" and out["ctx"]["vendors"] is None


# --------------------------------------------------------------------------------- what a traced run sends
def test_a_traced_ai_run_sends_the_pipeline_and_never_the_key(mock_client):
    d = _ai_desk()
    rid = d.submit("a.txt", GOOD.encode(), "text/plain", "x", mode="ai", llm=LLM)
    assert d.get_run(rid)["status"] in ("approved", "needs_review", "rejected")
    out = sent(mock_client)
    assert out, "nothing was sent: the mock client was not used"
    assert KEY not in out
    assert "[key]" in out                                            # the llm dict reached the root span, redacted
    names = span_names(mock_client)
    assert {"process_invoice", "extract_invoice", "run_rules", "decide"} <= set(names)


def test_every_span_carries_the_engine_stacks_model_and_commit(mock_client, monkeypatch):
    monkeypatch.setenv("INVOICE_DESK_COPILOT_STACK", "langchain")
    d = _ai_desk()
    d.submit("a.txt", GOOD.encode(), "text/plain", "x", mode="ai", llm=LLM)
    created = [c for c in mock_client.mock_calls if c[0].endswith("create_run")]
    assert created
    for c in created:
        extra = c.kwargs.get("extra") or {}
        md = extra.get("metadata") or {}
        assert md.get("engine") == "classic" and md.get("copilot_stack") == "langchain" and md.get("git_commit") == "abc1234", c.kwargs
        assert md.get("extractor_stack") in ("raw", "rule-based") and md.get("model")
        tags = c.kwargs.get("tags") or []
        assert "engine:classic" in tags and "copilot_stack:langchain" in tags
    by_name = {c.kwargs["name"]: c.kwargs["extra"]["metadata"] for c in created}
    assert by_name["extract_invoice"]["model"] == "gemini-test" and by_name["extract_invoice"]["extractor_stack"] == "raw"


def _calls(client, suffix: str) -> list:
    return [c for c in client.mock_calls if c[0].endswith(suffix)]


def _usage_sent(client) -> list[dict]:
    """Every usage_metadata the mock client was handed, wherever the SDK put it (create_run or update_run)."""
    found: list[dict] = []

    def look(o):
        if isinstance(o, dict):
            if isinstance(o.get("usage_metadata"), dict):
                found.append(o["usage_metadata"])
            for v in o.values():
                look(v)
        elif isinstance(o, (list, tuple)):
            for v in o:
                look(v)
    for c in client.mock_calls:
        look(c.kwargs)
    return found


def test_the_raw_extractor_is_an_llm_span_with_the_model_and_its_tokens(mock_client):
    d = _ai_desk()
    d.submit("a.txt", GOOD.encode(), "text/plain", "x", mode="ai", llm=LLM)
    span = next(c for c in _calls(mock_client, "create_run") if c.kwargs["name"] == "extract_invoice")
    assert span.kwargs["run_type"] == "llm"
    md = span.kwargs["extra"]["metadata"]
    assert md["ls_model_name"] == "gemini-test" and md["ls_provider"] == "google_genai"
    assert {"input_tokens": 50, "output_tokens": 20, "total_tokens": 70} in _usage_sent(mock_client)
    assert KEY not in sent(mock_client)
    other = next(c for c in _calls(mock_client, "create_run") if c.kwargs["name"] == "run_rules")
    assert other.kwargs["run_type"] == "tool" and "ls_model_name" not in other.kwargs["extra"]["metadata"]


def test_the_rule_based_extractor_stays_a_chain_with_no_usage(mock_client):
    Desk(":memory:", today=TODAY, sync=True).submit("a.txt", GOOD.encode(), "text/plain", "x", mode="rules")
    span = next(c for c in _calls(mock_client, "create_run") if c.kwargs["name"] == "extract_invoice")
    assert span.kwargs["run_type"] == "chain" and not _usage_sent(mock_client)


def test_each_raw_copilot_model_call_is_an_llm_span_with_its_tokens(mock_client):
    from invoice_desk.agent import investigate_gemini
    from invoice_desk.providers import GeminiToolChat
    from test_agent import call, fake_gemini, propose
    d = Desk(":memory:", today=TODAY, sync=True, seed_vendors=True)
    rid = _review_run(d)
    chat = GeminiToolChat(KEY, "gemini-test", fake_gemini([[call("get_invoice", id=rid)], [propose()]], []))
    investigate_gemini(d, rid, "rev", {"provider": "gemini", "key": KEY, "model": "gemini-test"}, chat=chat)
    turns = [c for c in _calls(mock_client, "create_run") if c.kwargs["name"] == "gemini_turn"]
    assert len(turns) == 2 and all(c.kwargs["run_type"] == "llm" for c in turns)
    assert all(c.kwargs["extra"]["metadata"]["ls_model_name"] == "gemini-test" for c in turns)
    assert _usage_sent(mock_client).count({"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}) >= 2   # one per turn, the SDK may repeat it
    top = next(c for c in _calls(mock_client, "create_run") if c.kwargs["name"] == "copilot_investigate")
    assert top.kwargs["run_type"] == "chain"            # the loop itself is no model call: tokens are counted once, on the turns
    assert KEY not in sent(mock_client)


def test_usage_of_reads_objects_dicts_and_wrapped_results():
    class R:
        tokens_in, tokens_out = 7, 3
    want = {"input_tokens": 7, "output_tokens": 3, "total_tokens": 10}
    assert tracing.usage_of(R()) == want and tracing.usage_of({"output": R()}) == want
    assert tracing.usage_of({"tokens_in": 7, "tokens_out": 3}) == want
    assert tracing.usage_of({"tokens_in": 0, "tokens_out": 0}) is None and tracing.usage_of("text") is None


def test_the_rule_based_path_is_traced_too_without_a_key(mock_client):
    d = Desk(":memory:", today=TODAY, sync=True)
    d.submit("a.txt", GOOD.encode(), "text/plain", "x", mode="rules")
    assert {"process_invoice", "extract_invoice", "run_rules", "decide"} <= set(span_names(mock_client))
    assert KEY not in sent(mock_client)


def test_a_traced_function_still_returns_its_value_and_raises_its_errors(mock_client):
    @tracing.traced("boom")
    def boom(x):
        raise ValueError("no good: " + x)

    with pytest.raises(ValueError, match="no good: 1"):
        boom("1")

    @tracing.traced("twice")
    def twice(x, llm=None):
        return x * 2

    assert twice(4, llm={"key": KEY}) == 8
    assert KEY not in sent(mock_client)


def test_a_broken_metadata_hook_does_not_break_the_call(mock_client):
    @tracing.traced("labelled", meta=lambda a, k: 1 / 0)
    def f():
        return "fine"

    assert f() == "fine"


def test_annotate_adds_metadata_to_the_spans_inside(mock_client):
    with tracing.annotate(target="ai-raw"):
        decide([])
    created = [c for c in mock_client.mock_calls if c[0].endswith("create_run")]
    assert created and created[0].kwargs["extra"]["metadata"]["target"] == "ai-raw"
    decide([])
    assert "target" not in [c for c in mock_client.mock_calls if c[0].endswith("create_run")][-1].kwargs["extra"]["metadata"]


def test_the_default_project_is_invoice_desk_and_the_environment_wins(mock_client, monkeypatch):
    assert tracing.project() == "invoice-desk"
    decide([])
    import os
    assert os.environ["LANGSMITH_PROJECT"] == "invoice-desk"
    monkeypatch.setenv("LANGSMITH_PROJECT", "my-own")
    assert tracing.project() == "my-own"
    decide([])
    assert os.environ["LANGSMITH_PROJECT"] == "my-own"


def test_the_shared_client_hides_inputs_outputs_and_metadata(monkeypatch):
    ls = pytest.importorskip("langsmith")
    monkeypatch.setenv("LANGSMITH_API_KEY", LS_KEY)
    seen = {}

    class Spy:
        def __init__(self, **kw):
            seen.update(kw)

    monkeypatch.setattr(ls, "Client", Spy)
    tracing.get_client()
    for hook in ("hide_inputs", "hide_outputs", "hide_metadata"):
        assert seen[hook]({"llm": {"key": KEY}}) == {"llm": {"key": "[key]"}}


def test_run_rules_and_decide_work_the_same_traced_or_not(mock_client):
    results = run_rules([], {}, Ctx(today=TODAY))
    assert results == [] and decide(results) == "approved"
    assert "run_rules" in span_names(mock_client)


# ------------------------------------------------------------------------------------ the two copilot stacks
def _review_run(d: Desk) -> int:
    from invoice_desk.samples import sample_bytes
    rid = d.submit("inv-083.txt", sample_bytes("inv-083.txt"), None, "rev")          # a changed IBAN: review
    assert d.get_run(rid)["status"] == "needs_review"
    return rid


def test_the_raw_copilot_loop_is_one_span_with_its_stack_and_never_sends_the_key(mock_client):
    from invoice_desk.agent import investigate_gemini
    from invoice_desk.providers import GeminiToolChat
    from test_agent import call, fake_gemini, propose
    d = Desk(":memory:", today=TODAY, sync=True, seed_vendors=True)
    rid = _review_run(d)
    seen: list = []
    chat = GeminiToolChat(KEY, "gemini-test", fake_gemini([[call("get_invoice", id=rid)], [propose()]], seen))
    p = investigate_gemini(d, rid, "rev", {"provider": "gemini", "key": KEY, "model": "gemini-test"}, chat=chat)
    assert p["recommendation"] == "hold"
    created = {c.kwargs["name"]: c.kwargs["extra"]["metadata"] for c in mock_client.mock_calls if c[0].endswith("create_run")}
    assert created["copilot_investigate"]["copilot_stack"] == "raw" and created["copilot_investigate"]["model"] == "gemini-test"
    assert KEY not in sent(mock_client)


def test_the_langchain_copilot_is_the_same_span_with_the_other_stack_and_never_sends_the_key(mock_client):
    pytest.importorskip("langgraph.prebuilt")
    pytest.importorskip("langchain_google_genai")
    from invoice_desk.lc.copilot import investigate_langchain
    from test_lc_copilot import FakeToolModel, open_it, propose
    d = Desk(":memory:", today=TODAY, sync=True, seed_vendors=True)
    rid = _review_run(d)
    model = FakeToolModel(script=[open_it, [propose()]])
    p = investigate_langchain(d, rid, "rev", {"provider": "gemini", "key": KEY, "model": "gemini-test"}, model=model)
    assert p["recommendation"] == "hold"
    created = {c.kwargs["name"]: c.kwargs["extra"]["metadata"] for c in mock_client.mock_calls if c[0].endswith("create_run")}
    assert created["copilot_investigate"]["copilot_stack"] == "langchain"
    assert KEY not in sent(mock_client)


def test_a_langchain_chat_model_serialises_without_its_key():
    """What LangChain's own tracer would record about the chat model: the key is a secret placeholder, never the value."""
    pytest.importorskip("langchain_google_genai")
    from langchain_core.load import dumpd
    from langchain_google_genai import ChatGoogleGenerativeAI
    chat = ChatGoogleGenerativeAI(model="gemini-test", api_key=KEY, temperature=0)
    assert KEY not in json.dumps(dumpd(chat), default=str)
    assert KEY not in repr(chat)


def test_a_span_does_not_depend_on_langsmiths_cached_reading_of_the_environment(mock_client):
    """langsmith caches the variables it reads. Tracing switched on after it read "off" must still trace our spans."""
    ls_utils = pytest.importorskip("langsmith.utils")
    ls_utils.get_env_var.cache_clear()
    ls_utils.get_env_var("TRACING_V2", default=ls_utils.get_env_var("TRACING", default=""))     # cached as off, as in a long run
    decide([])
    assert "decide" in span_names(mock_client)


def test_refresh_makes_langsmith_read_the_environment_again(monkeypatch):
    ls_utils = pytest.importorskip("langsmith.utils")
    monkeypatch.delenv("LANGSMITH_TRACING", raising=False)
    ls_utils.get_env_var.cache_clear()
    assert ls_utils.get_env_var("TRACING", default="") == ""
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    assert ls_utils.get_env_var("TRACING", default="") == ""                                    # still the cached answer
    tracing.refresh()
    assert ls_utils.get_env_var("TRACING", default="") == "true"
    ls_utils.get_env_var.cache_clear()


def test_git_commit_comes_from_the_environment_first():
    tracing.git_commit.cache_clear()
    assert tracing.git_commit() == "abc1234"
    tracing.git_commit.cache_clear()
