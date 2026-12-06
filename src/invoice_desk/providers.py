"""Pick an AI model to read invoices. Free options first; nothing here stores keys."""
from __future__ import annotations

import base64
import email.utils
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable

import httpx

from .extractors import (IMAGE_TYPES, JSON_PROMPT, ClaudeExtractor, Extraction, NeedsVision, _overall, normalise,
                         parse_json_loose, pdf_text)
from .tracing import extractor_meta, model_meta, traced

PROVIDERS: dict[str, dict] = {
    # Google retires model names for new keys without much notice, so the default is only a starting point:
    # the Model box stays editable and alt_models are shown as other names to try.
    "gemini": dict(label="Google Gemini", kind="gemini", free=True, model="gemini-3.1-flash-lite", alt_models=["gemini-3.8-flash"],
                   images=True, pdf=True, key_url="https://aistudio.google.com/apikey",
                   note="Free key from Google AI Studio, no card needed. Reads images and PDFs. Google may use free-tier content to improve its products, so only use made-up invoices."),
    "groq": dict(label="Groq", kind="openai", base="https://api.groq.com/openai/v1", free=True, model="llama-3.3-70b-versatile", images=False, pdf=False,
                 key_url="https://console.groq.com/keys",
                 note="Free plan with rate limits. Text and PDFs with a text layer only; images go to the review queue."),
    "openrouter": dict(label="OpenRouter", kind="openai", base="https://openrouter.ai/api/v1", free=True, model="meta-llama/llama-3.3-70b-instruct:free",
                       images=False, pdf=False, key_url="https://openrouter.ai/keys",
                       note="Has models whose id ends in :free. Free model names change, so check openrouter.ai/models and paste one. Text and text-layer PDFs only."),
    "ollama": dict(label="Ollama (on this computer)", kind="openai", base="http://localhost:11434/v1", free=True, model="llama3.2", images=False, pdf=False,
                   local=True, key_url="https://ollama.com/download",
                   note="Runs a model on your own machine, no key and no cost. Only works when you run invoice-desk locally with INVOICE_DESK_ALLOW_LOCAL=1."),
    "claude": dict(label="Anthropic Claude", kind="anthropic", free=False, model="claude-sonnet-5-5", images=True, pdf=True,
                   key_url="https://console.anthropic.com/settings/keys",
                   note="Paid API key from the Anthropic Console. A Claude Pro chat subscription does not include API credits."),
    "openai": dict(label="OpenAI", kind="openai", base="https://api.openai.com/v1", free=False, model="gpt-4o-mini", images=True, pdf=False,
                   key_url="https://platform.openai.com/api-keys", note="Paid API key. Reads images; PDFs are read as text or as page images."),
}


class ProviderError(Exception):
    pass


class RateLimited(ProviderError):
    """The provider kept answering 429 or 503 after the allowed retries."""


class DailyQuotaReached(ProviderError):
    """The provider says the day's request quota for this key and model is used up. Retrying today will not help."""


@dataclass
class RetryPolicy:
    """How to ride out 429 Too Many Requests and 503 Unavailable. Used by the evaluation; normal intake does not retry."""
    retries: int = 3
    backoff: float = 15.0  # seconds before the first retry when the provider gives no Retry-After; doubles each time
    max_wait: float = 120.0
    sleep: Callable[[float], None] = field(default=time.sleep)


# Gemini names the exhausted quota in the error body, e.g. "GenerateRequestsPerDayPerProjectPerModel-FreeTier".
_DAILY = re.compile(r"per ?day|daily", re.I)


def _retry_after(resp: httpx.Response) -> float | None:
    v = resp.headers.get("retry-after")
    if v:
        try:
            return max(0.0, float(v))
        except ValueError:
            try:
                return max(0.0, (email.utils.parsedate_to_datetime(v) - datetime.now(timezone.utc)).total_seconds())
            except (TypeError, ValueError):
                return None
    try:  # Gemini sends {"error": {"details": [{"retryDelay": "37s"}]}} instead of the header
        for d in resp.json()["error"]["details"]:
            if "retryDelay" in d:
                return max(0.0, float(str(d["retryDelay"]).rstrip("s")))
    except Exception:
        pass
    return None


def _post(http: httpx.Client, label: str, retry: RetryPolicy | None, url: str, **kw) -> httpx.Response:
    """POST, and with a retry policy wait out 429/503: Retry-After when given, otherwise back off and double."""
    attempt = 0
    while True:
        r = http.post(url, **kw)
        if retry is None or r.status_code not in (429, 503):
            return r
        if r.status_code == 429 and _DAILY.search(r.text):
            raise DailyQuotaReached(f"{label}: the daily request quota for this model is used up. "
                                    "Continue tomorrow, or switch to another model or provider.")
        if attempt >= retry.retries:
            raise RateLimited(f"{_clean_error(r, label)} (still refused after {retry.retries} retries)")
        wait = _retry_after(r)
        retry.sleep(min(retry.backoff * 2 ** attempt if wait is None else wait, retry.max_wait))
        attempt += 1


def public_providers() -> list[dict]:
    allow_local = os.environ.get("INVOICE_DESK_ALLOW_LOCAL") == "1"
    out = []
    for pid, p in PROVIDERS.items():
        if p.get("local") and not allow_local:
            continue
        out.append(dict(id=pid, label=p["label"], free=p["free"], model=p["model"], alt_models=p.get("alt_models", []),
                        images=p["images"], key_url=p["key_url"], note=p["note"], needs_key=not p.get("local")))
    return out


def _clean_error(resp: httpx.Response, label: str) -> str:
    try:
        j = resp.json()
        msg = (j.get("error") or {}).get("message") if isinstance(j.get("error"), dict) else j.get("error") or j.get("message")
    except Exception:
        msg = resp.text
    hint = {401: "the key was not accepted", 403: "the key is not allowed to use this model", 404: "that model name was not found",
            429: "rate limit or quota reached, wait a minute or use another provider"}.get(resp.status_code, "")
    return f"{label} returned {resp.status_code}" + (f" ({hint})" if hint else "") + (f": {str(msg)[:160]}" if msg else "")


def _pdf_pages_png(blob: bytes, limit: int = 3) -> list[bytes]:
    import io

    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(blob)
    out = []
    for i in range(min(len(pdf), limit)):
        buf = io.BytesIO()
        pdf[i].render(scale=1.6).to_pil().save(buf, "PNG")
        out.append(buf.getvalue())
    return out


GEMINI_MODEL_NOT_FOUND = ("That model name isn't available. Type a current model name, as listed at aistudio.google.com, "
                          "in the Model box.")


class GeminiExtractor:
    name = "gemini"

    def __init__(self, api_key: str, model: str, transport: httpx.BaseTransport | None = None, retry: RetryPolicy | None = None):
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", model or ""):
            raise ProviderError("model name has characters that are not allowed")
        self.key, self.model, self.retry = api_key, model, retry
        self.http = httpx.Client(timeout=90, transport=transport)

    @traced("extract_invoice", run_type="llm", meta=extractor_meta("raw"), provider="google_genai")
    def extract(self, blob: bytes, content_type: str, filename: str = "") -> Extraction:
        t0 = time.time()
        if content_type in IMAGE_TYPES or content_type == "application/pdf":
            part = {"inline_data": {"mime_type": content_type, "data": base64.b64encode(blob).decode()}}
        else:
            part = {"text": "<invoice>\n" + blob.decode("utf-8", "replace") + "\n</invoice>"}
        body = {"systemInstruction": {"parts": [{"text": JSON_PROMPT}]},
                "contents": [{"role": "user", "parts": [part, {"text": "Extract this invoice and reply with the JSON object."}]}],
                "generationConfig": {"temperature": 0, "responseMimeType": "application/json"}}
        r = _post(self.http, "Gemini", self.retry, f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
                  headers={"x-goog-api-key": self.key}, json=body)
        if r.status_code == 404:
            # Google retires model names; say what to do rather than echo its long message.
            raise ProviderError(GEMINI_MODEL_NOT_FOUND)
        if r.status_code >= 400:
            raise ProviderError(_clean_error(r, "Gemini"))
        j = r.json()
        try:
            text = "".join(p.get("text", "") for p in j["candidates"][0]["content"]["parts"])
        except (KeyError, IndexError, TypeError):
            raise ProviderError("Gemini returned no answer (the document may have been blocked)") from None
        fields, fc, notes = normalise(parse_json_loose(text))
        u = j.get("usageMetadata") or {}
        return Extraction(fields, _overall(fields, fc), fc, notes, "gemini", self.model, u.get("promptTokenCount", 0) or 0,
                          u.get("candidatesTokenCount", 0) or 0, int((time.time() - t0) * 1000))


@dataclass
class ToolTurn:
    """One model reply in a tool-calling conversation. content goes back into the conversation unchanged (Gemini
    needs its thought signatures returned); calls are the functions it asked for, as (name, args)."""
    content: dict
    calls: list[tuple[str, dict]]
    text: str
    tokens_in: int
    tokens_out: int


class GeminiToolChat:
    """Gemini function calling for the review copilot. One request per turn; the caller keeps the conversation.
    The key goes in a header, never in the URL, and is kept only for the life of this object."""
    name = "gemini"

    def __init__(self, api_key: str, model: str, transport: httpx.BaseTransport | None = None):
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", model or ""):
            raise ProviderError("model name has characters that are not allowed")
        self.key, self.model = api_key, model
        self.http = httpx.Client(timeout=90, transport=transport)

    @traced("gemini_turn", run_type="llm", meta=model_meta, provider="google_genai")
    def turn(self, system: str, contents: list[dict], tools: list[dict]) -> ToolTurn:
        body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": contents,
                "tools": [{"functionDeclarations": tools}], "toolConfig": {"functionCallingConfig": {"mode": "AUTO"}},
                "generationConfig": {"temperature": 0}}
        r = self.http.post(f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
                           headers={"x-goog-api-key": self.key}, json=body)
        if r.status_code == 404:
            raise ProviderError(GEMINI_MODEL_NOT_FOUND)
        if r.status_code >= 400:
            raise ProviderError(_clean_error(r, "Gemini"))
        j = r.json()
        try:
            content = j["candidates"][0]["content"]
            parts = content.get("parts") or []
        except (KeyError, IndexError, TypeError):
            raise ProviderError("Gemini returned no answer (the request may have been blocked)") from None
        calls = [(p["functionCall"].get("name", ""), p["functionCall"].get("args") or {}) for p in parts if isinstance(p.get("functionCall"), dict)]
        u = j.get("usageMetadata") or {}
        return ToolTurn(dict(role="model", parts=parts), calls, "".join(p.get("text", "") for p in parts if "text" in p),
                        u.get("promptTokenCount", 0) or 0, u.get("candidatesTokenCount", 0) or 0)


def build_tool_chat(llm: dict, transport: httpx.BaseTransport | None = None) -> GeminiToolChat:
    """A tool-calling model for the copilot. Gemini only for now; anything else gets a message a person can act on."""
    pid = (llm or {}).get("provider") or ""
    p = PROVIDERS.get(pid)
    if not p:
        raise ProviderError("choose an AI provider in Settings")
    if p["kind"] != "gemini":
        raise ProviderError(f"The copilot's AI mode works with Google Gemini only for now, not {p['label']}. "
                            "Pick Gemini in Settings, or use the rule-based copilot.")
    key = (llm.get("key") or "").strip()
    if not key:
        raise ProviderError(f"{p['label']} needs an API key (add it in Settings)")
    return GeminiToolChat(key, (llm.get("model") or "").strip() or p["model"], transport)


class OpenAICompatExtractor:
    """Groq, OpenRouter, OpenAI and Ollama all speak this chat-completions format."""

    def __init__(self, provider: str, api_key: str | None, model: str, transport: httpx.BaseTransport | None = None,
                 retry: RetryPolicy | None = None):
        p = PROVIDERS[provider]
        self.retry = retry
        if not re.fullmatch(r"[A-Za-z0-9._:/-]{1,100}", model or ""):
            raise ProviderError("model name has characters that are not allowed")
        self.name, self.label, self.base, self.key, self.model = provider, p["label"], p["base"], api_key, model
        self.vision = p["images"] or (provider == "ollama" and any(w in model.lower() for w in ("vision", "llava", "gemma3", "qwen2.5vl")))
        self.http = httpx.Client(timeout=120, transport=transport)

    def _user_content(self, blob: bytes, ct: str):
        if ct in IMAGE_TYPES:
            if not self.vision:
                raise NeedsVision(f"{self.label} with this model cannot read images")
            return [self._img(blob, ct)]
        if ct == "application/pdf":
            text = pdf_text(blob)
            if len(text.strip()) >= 20:
                return "<invoice>\n" + text + "\n</invoice>"
            if not self.vision:
                raise NeedsVision("PDF has no text layer and this model cannot read images")
            return [self._img(b, "image/png") for b in _pdf_pages_png(blob)]
        return "<invoice>\n" + blob.decode("utf-8", "replace") + "\n</invoice>"

    @staticmethod
    def _img(b: bytes, ct: str) -> dict:
        return {"type": "image_url", "image_url": {"url": f"data:{ct};base64,{base64.b64encode(b).decode()}"}}

    @traced("extract_invoice", run_type="llm", meta=extractor_meta("raw"))
    def extract(self, blob: bytes, content_type: str, filename: str = "") -> Extraction:
        t0 = time.time()
        content = self._user_content(blob, content_type)
        if isinstance(content, list):
            content = content + [{"type": "text", "text": "Extract this invoice and reply with the JSON object."}]
        else:
            content += "\n\nExtract this invoice and reply with the JSON object."
        body = {"model": self.model, "temperature": 0, "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": JSON_PROMPT}, {"role": "user", "content": content}]}
        headers = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        r = _post(self.http, self.label, self.retry, f"{self.base}/chat/completions", headers=headers, json=body)
        if r.status_code == 400 and "response_format" in r.text.lower():  # some hosts do not support JSON mode
            body.pop("response_format")
            r = _post(self.http, self.label, self.retry, f"{self.base}/chat/completions", headers=headers, json=body)
        if r.status_code >= 400:
            raise ProviderError(_clean_error(r, self.label))
        j = r.json()
        try:
            text = j["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise ProviderError(f"{self.label} returned no answer") from None
        fields, fc, notes = normalise(parse_json_loose(text))
        u = j.get("usage") or {}
        return Extraction(fields, _overall(fields, fc), fc, notes, self.name, self.model, u.get("prompt_tokens", 0) or 0,
                          u.get("completion_tokens", 0) or 0, int((time.time() - t0) * 1000))


EXTRACTOR_STACKS = ("raw", "langchain")


def extractor_stack(stack: str | None = None) -> str:
    """Which way of calling the model: "raw" (the hand-built adapters in this file, the default) or "langchain"
    (lc/extract.py). Explicit argument first, then INVOICE_DESK_EXTRACTOR."""
    s = (stack or os.environ.get("INVOICE_DESK_EXTRACTOR") or "raw").strip().lower()
    if s not in EXTRACTOR_STACKS:
        raise ProviderError(f"INVOICE_DESK_EXTRACTOR must be one of {', '.join(EXTRACTOR_STACKS)}, not {s!r}")
    return s


def build_extractor(llm: dict, transport: httpx.BaseTransport | None = None, retry: RetryPolicy | None = None,
                    stack: str | None = None):
    """llm = {provider, key, model?}. Raises ProviderError with a message a person can act on.
    retry: wait out 429/503 (the evaluation uses this; Claude's SDK does its own retrying).
    stack: "raw" or "langchain"; when omitted, INVOICE_DESK_EXTRACTOR, else raw. The langchain stack reads Gemini only
    and ignores transport and retry (LangChain makes its own calls)."""
    pid = (llm or {}).get("provider") or ""
    p = PROVIDERS.get(pid)
    if not p or (p.get("local") and os.environ.get("INVOICE_DESK_ALLOW_LOCAL") != "1"):
        raise ProviderError("choose an AI provider in Settings")
    key = (llm.get("key") or "").strip()
    if not key and not p.get("local"):
        raise ProviderError(f"{p['label']} needs an API key (add it in Settings)")
    if extractor_stack(stack) == "langchain":
        if p["kind"] != "gemini":
            raise ProviderError(f"The LangChain extractor works with Google Gemini only for now, not {p['label']}. "
                                "Pick Gemini in Settings, or unset INVOICE_DESK_EXTRACTOR.")
        try:
            from .lc.extract import LangChainGeminiExtractor
        except ImportError:
            raise ProviderError('the LangChain extractor needs the "langchain" extra: py -m pip install -e ".[langchain]"') from None
        return LangChainGeminiExtractor(llm)
    model = (llm.get("model") or "").strip() or p["model"]
    if p["kind"] == "anthropic":
        return ClaudeExtractor(api_key=key, model=model)
    if p["kind"] == "gemini":
        return GeminiExtractor(key, model, transport, retry)
    return OpenAICompatExtractor(pid, key or None, model, transport, retry)
