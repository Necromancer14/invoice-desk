"""Optional LangSmith tracing. Off unless the owner turns it on; the core app never needs langsmith.

On means both LANGSMITH_TRACING=true and LANGSMITH_API_KEY are set in the environment. Off, `traced` calls the function
and does nothing else: no import, no client, no network. On, it imports langsmith the first time and runs the function
under langsmith.traceable, with metadata (engine, extractor stack, copilot stack, model, git commit) and matching tags.

The project is LANGSMITH_PROJECT, default "invoice-desk".

Secrets. Every traced value goes through `redact` first (process_inputs and process_outputs on every span, and the same
function as hide_inputs, hide_outputs and hide_metadata of the one shared Client). It turns objects into their type
name, bytes into a size, blanks every entry named like a secret ("api_key", "authorization", ... and "key" inside the
`llm` dict only, because a rule result or a metric also has a "key" that is not secret), and replaces the exact value of
any known secret wherever it appears in a string: the request's key, the keys in the environment, and anything shaped
like a Google or LangSmith key. So the Gemini key in the `llm` dict of a traced call never leaves the process.
"""
from __future__ import annotations

import contextlib
import contextvars
import dataclasses
import datetime as _dt
import functools
import logging
import os
import re
import subprocess
import threading
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger("invoice_desk.tracing")

DEFAULT_PROJECT = "invoice-desk"
REDACTED = "[key]"
_TRUE = {"1", "true", "yes", "on"}
# Dict entries whose value is a secret, whatever the value looks like.
SECRET_NAMES = {"key", "api_key", "apikey", "x-llm-key", "x-goog-api-key", "x-api-key", "authorization", "token", "password",
                "secret", "google_api_key", "langsmith_api_key", "access_token"}
# Names that are only a secret inside the llm dict (see _is_secret_entry): elsewhere "key" is a rule key or a metric name.
CONTEXT_NAMES = {"key"}
# Environment variables whose values are secrets.
SECRET_ENV = ("GEMINI_API_KEY", "GOOGLE_API_KEY", "LANGSMITH_API_KEY", "LANGCHAIN_API_KEY", "ANTHROPIC_API_KEY",
              "OPENAI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY")
# What a key looks like even when nobody registered it (Google API keys, LangSmith keys).
_SHAPES = re.compile(r"AIza[0-9A-Za-z_\-]{20,}|lsv2_[A-Za-z0-9_]{16,}|ls__[A-Za-z0-9_]{16,}")
_MIN_SECRET = 8
_MAX_DEPTH = 8

_secrets: set[str] = set()
_overrides: contextvars.ContextVar[dict] = contextvars.ContextVar("invoice_desk_trace_overrides", default={})
_lock = threading.Lock()
_client: Any = None


# ------------------------------------------------------------------------------------------------ switch
def enabled() -> bool:
    """Tracing is on only when LANGSMITH_TRACING is true and LANGSMITH_API_KEY is set."""
    return (os.environ.get("LANGSMITH_TRACING", "").strip().lower() in _TRUE
            and bool(os.environ.get("LANGSMITH_API_KEY", "").strip()))


def refresh() -> None:
    """langsmith (and LangChain, which uses it) cache the environment variables they read. A program that changes
    LANGSMITH_TRACING after langsmith was imported (the evaluation tool does) calls this so they read it again."""
    import sys
    mod = sys.modules.get("langsmith.utils")
    cached = getattr(mod, "get_env_var", None)
    if hasattr(cached, "cache_clear"):
        cached.cache_clear()


def project() -> str:
    return (os.environ.get("LANGSMITH_PROJECT") or "").strip() or DEFAULT_PROJECT


def _langsmith():
    try:
        import langsmith
    except ImportError:
        if not getattr(_langsmith, "warned", False):
            _langsmith.warned = True  # type: ignore[attr-defined]
            log.warning('LANGSMITH_TRACING is on but langsmith is not installed: py -m pip install -e ".[langchain]"')
        return None
    return langsmith


def get_client():
    """The one LangSmith client, with every hide_* hook set to `redact`. Built on first use."""
    global _client
    with _lock:
        if _client is None:
            ls = _langsmith()
            if ls is None:
                raise RuntimeError("langsmith is not installed")
            _client = ls.Client(hide_inputs=_hide, hide_outputs=_hide, hide_metadata=_hide)
        return _client


# ------------------------------------------------------------------------------------------------ redaction
def register_secret(value: Any) -> None:
    """Remember a secret so that it is replaced wherever it shows up in a string, from now on."""
    if isinstance(value, str) and len(value.strip()) >= _MIN_SECRET:
        _secrets.add(value.strip())


def _known_secrets() -> list[str]:
    found = set(_secrets)
    for name in SECRET_ENV:
        v = (os.environ.get(name) or "").strip()
        if len(v) >= _MIN_SECRET:
            found.add(v)
    return sorted(found, key=len, reverse=True)      # longest first, so a key that contains another is replaced whole


def _is_secret_entry(name: Any, parent: Any, siblings: dict) -> bool:
    """Is the dict entry `name` a secret? A bare "key" is also a rule key ("vendor-iban") and a metric name, so it only
    counts inside the llm dict: the value of an entry called "llm", or any dict that also has a "provider" entry."""
    n = str(name).lower()
    if n not in SECRET_NAMES:
        return False
    if n in CONTEXT_NAMES:
        return str(parent or "").lower() == "llm" or "provider" in siblings
    return True


def _collect(obj: Any, depth: int = 0, parent: Any = None) -> None:
    """Register every value stored under a secret-looking name, before anything is redacted (order must not matter)."""
    if depth > _MAX_DEPTH:
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            if _is_secret_entry(k, parent, obj) and isinstance(v, str):
                register_secret(v)
            else:
                _collect(v, depth + 1, k)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _collect(v, depth + 1)


def _clean_text(s: str, secrets: list[str]) -> str:
    for sec in secrets:
        if sec in s:
            s = s.replace(sec, REDACTED)
    return _SHAPES.sub(REDACTED, s)


def _walk(obj: Any, secrets: list[str], depth: int, parent: Any = None) -> Any:
    if depth > _MAX_DEPTH:
        return "<nested too deep>"
    if obj is None or isinstance(obj, (bool, int, float)):
        return obj
    if isinstance(obj, str):
        return _clean_text(obj, secrets)
    if isinstance(obj, (bytes, bytearray)):
        return f"<{len(obj)} bytes>"
    if isinstance(obj, (_dt.date, _dt.datetime)):
        return obj.isoformat()
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            name = _clean_text(str(k), secrets)
            out[name] = REDACTED if (_is_secret_entry(k, parent, obj) and v) else _walk(v, secrets, depth + 1, k)
        return out
    if isinstance(obj, (list, tuple, set, frozenset)):
        return [_walk(v, secrets, depth + 1) for v in obj]
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: _walk(getattr(obj, f.name, None), secrets, depth + 1) for f in dataclasses.fields(obj)}
    return f"<{type(obj).__name__}>"        # an object (a desk, an extractor, a chat model): its type, never its attributes


def redact(obj: Any) -> Any:
    """A plain, key-free copy of obj, safe to send to a tracing service."""
    try:
        _collect(obj)
        return _walk(obj, _known_secrets(), 0)
    except Exception:  # noqa: BLE001 - tracing must never break the app, and must not leak by failing open
        return "<could not be summarised>"


def _hide(d: dict) -> dict:
    out = redact(d)
    return out if isinstance(out, dict) else {"value": out}


def _process_inputs(inputs: dict) -> dict:
    cleaned = {k: v for k, v in (inputs or {}).items() if k not in ("self", "cls")}
    return _hide(cleaned)


def _process_outputs(outputs: Any) -> dict:
    return _hide(outputs if isinstance(outputs, dict) else {"output": outputs})


def _count(obj: Any, name: str) -> int:
    v = obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)
    return v if isinstance(v, int) and not isinstance(v, bool) else 0


def usage_of(outputs: Any) -> dict | None:
    """The token counts of a model call's result (an object or dict with tokens_in and tokens_out, possibly wrapped as
    {"output": ...}) in LangSmith's usage_metadata shape; None when the call reported none."""
    for obj in (outputs, outputs.get("output") if isinstance(outputs, dict) else None):
        i, o = _count(obj, "tokens_in"), _count(obj, "tokens_out")
        if i or o:
            return dict(input_tokens=i, output_tokens=o, total_tokens=i + o)
    return None


def _process_llm_outputs(outputs: Any) -> dict:
    """Outputs of a span of run_type "llm": as any span, plus usage_metadata so LangSmith shows tokens (and cost)."""
    out = _process_outputs(outputs)
    usage = usage_of(outputs)
    if usage:
        out["usage_metadata"] = usage
    return out


# ------------------------------------------------------------------------------------------------ metadata
@functools.lru_cache(maxsize=1)
def git_commit() -> str:
    """The short commit of the code that is running, with -dirty when tracked files have uncommitted changes.
    INVOICE_DESK_COMMIT overrides it (for a build that has no .git folder); otherwise "unknown"."""
    forced = (os.environ.get("INVOICE_DESK_COMMIT") or "").strip()
    if forced:
        return forced
    here = Path(__file__).resolve().parent
    try:
        head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=5, cwd=here)
        if head.returncode != 0 or not head.stdout.strip():
            return "unknown"
        status = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], capture_output=True, text=True,
                                timeout=5, cwd=here)
        return head.stdout.strip() + ("-dirty" if status.returncode == 0 and status.stdout.strip() else "")
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def base_metadata() -> dict:
    """The settings every trace is labelled with, read from the environment the app runs in."""
    env = lambda name, default: (os.environ.get(name) or default).strip().lower()  # noqa: E731
    return dict(engine=env("INVOICE_DESK_ENGINE", "classic"), extractor_stack=env("INVOICE_DESK_EXTRACTOR", "raw"),
                copilot_stack=env("INVOICE_DESK_COPILOT_STACK", "raw"), model="none", git_commit=git_commit())


def model_of(llm: dict | None) -> str:
    """The model an AI request will use (its own, or the provider's default); "none" when the request is not AI."""
    llm = llm or {}
    if not llm.get("provider"):
        return "none"
    name = (llm.get("model") or "").strip()
    if name:
        return name
    from .providers import PROVIDERS
    return (PROVIDERS.get(llm["provider"]) or {}).get("model") or "unknown"


def tags_for(meta: dict) -> list[str]:
    return [f"{k}:{meta[k]}" for k in ("engine", "extractor_stack", "copilot_stack", "model") if meta.get(k)]


@contextlib.contextmanager
def annotate(**values):
    """Add to the metadata of every span made inside the block (a target's name, say). Cheap when tracing is off."""
    token = _overrides.set({**_overrides.get(), **{k: v for k, v in values.items() if v is not None}})
    try:
        yield
    finally:
        _overrides.reset(token)


def extractor_meta(stack: str) -> Callable[[tuple, dict], dict]:
    """meta for an extractor's extract(self, ...): its model, and which stack it belongs to (raw, langchain, rule-based)."""
    return lambda args, kwargs: dict(extractor_stack=stack, model=getattr(args[0], "model", None) or "none")


def model_meta(args: tuple, kwargs: dict) -> dict:
    """meta for a method of a model client (self.model): just the model, no stack."""
    return dict(model=getattr(args[0], "model", None) or "none")


def copilot_meta(stack: str) -> Callable[[tuple, dict], dict]:
    """meta for investigate_*(desk, rid, actor, llm, ...): the copilot stack and the model the request names."""
    def meta(args: tuple, kwargs: dict) -> dict:
        llm = kwargs.get("llm") if "llm" in kwargs else (args[3] if len(args) > 3 else None)
        return dict(copilot_stack=stack, model=model_of(llm))
    return meta


# ------------------------------------------------------------------------------------------------ the wrapper
def traced(name: str | None = None, run_type: str = "chain", meta: Callable[[tuple, dict], dict] | None = None,
           provider: str | None = None):
    """Decorator: run the function as a LangSmith span when tracing is on, and plainly when it is off.

    meta(args, kwargs) may return extra metadata for this span (for example the model of an extractor). It is merged over
    the environment's settings, and applies to the spans made inside this one too.

    run_type="llm" is for a call to a model made by our own code (LangChain's own model spans already report their
    tokens): the span gets ls_model_name (the model from meta) and ls_provider, and its output gets usage_metadata
    (input_tokens, output_tokens, total_tokens) from the result's tokens_in and tokens_out, so LangSmith shows tokens."""
    def decorate(fn):
        label = name or fn.__name__

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            if not enabled():
                return fn(*args, **kwargs)
            ls = _langsmith()
            if ls is None:
                return fn(*args, **kwargs)
            if not (os.environ.get("LANGSMITH_PROJECT") or "").strip():
                os.environ["LANGSMITH_PROJECT"] = DEFAULT_PROJECT     # an experiment sets its own project; this is only the default
            client = get_client()
            extra: dict = {}
            if meta is not None:
                try:
                    extra = {k: v for k, v in (meta(args, kwargs) or {}).items() if v is not None}
                except Exception:  # noqa: BLE001 - a label must never break the call
                    extra = {}
            merged = {**base_metadata(), **_overrides.get(), **extra}
            is_llm = run_type == "llm"
            if is_llm:
                shown = {**merged}
                if merged.get("model") and merged["model"] != "none":
                    shown["ls_model_name"] = merged["model"]
                if provider:
                    shown["ls_provider"] = provider
            else:
                shown = merged
            # Built per call, because the metadata is passed to traceable() itself: LangSmith lets a parent's context
            # metadata win over a child's langsmith_extra, but applies the decorator's own metadata last, so a span's
            # own model and stack are the ones that show.
            # enabled=True: our own switch (enabled() above) decided, so a span does not depend on langsmith's own reading of
            # the environment, which it caches for the life of the process.
            call = ls.traceable(name=label, run_type=run_type, client=client, metadata=shown, tags=tags_for(merged), enabled=True,
                                process_inputs=_process_inputs,
                                process_outputs=_process_llm_outputs if is_llm else _process_outputs)(fn)
            token = _overrides.set({**_overrides.get(), **extra})
            try:
                return call(*args, **kwargs)
            finally:
                _overrides.reset(token)
        return wrapper
    return decorate
