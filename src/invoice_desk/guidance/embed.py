"""Embedders: text to unit-length vectors. Three kinds, chosen by INVOICE_DESK_EMBED (off | local | gemini).

  NoEmbedder         "off": there are no vectors; search is BM25 only.
  LocalOnnxEmbedder  multilingual-e5-small, int8, run with onnxruntime and sentencepiece (the optional "rag" extra). Both
                     libraries and the model are loaded on first use, never at import. The model files live outside the
                     repository: INVOICE_DESK_EMBED_MODEL_DIR, or ~/.cache/invoice-desk/multilingual-e5-small.
  GeminiEmbedder     gemini-embedding-001 over HTTPS with a key that arrives with the request. The key is held only by the
                     object, sent in a header, and never stored or logged.

Each embedder has an id. The index records the id of the embedder that built its vectors, and vectors from different
embedders are never mixed.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
import threading
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Sequence

import httpx

from .normalize import embed_passage_text, embed_query_text

MODES = ("off", "local", "gemini")


class EmbedderUnavailable(Exception):
    """The embedder cannot run (extra not installed, model files missing, key refused). The message says what to do."""


def embed_mode() -> str:
    """INVOICE_DESK_EMBED: off (default), local or gemini. Anything else is an error, not a quiet fallback."""
    mode = (os.environ.get("INVOICE_DESK_EMBED") or "off").strip().lower()
    if mode not in MODES:
        raise EmbedderUnavailable(f"INVOICE_DESK_EMBED must be one of {', '.join(MODES)}, not {mode!r}")
    return mode


def unit(vec: Sequence[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in vec))
    return [x / n for x in vec] if n else list(vec)


def fingerprint(text: str) -> str:
    """What is stored next to a vector, to tell whether the text it came from has changed."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


EMBED_TEXT_VERSION = "2"   # change when embed_query_text / embed_passage_text give different text: stored vectors then count as stale


def passage_fingerprint(text_raw: str) -> str:
    """Fingerprint of what a passage is embedded from (the repaired copy plus the text version), so vectors made from older
    text are noticed and made again."""
    return fingerprint(EMBED_TEXT_VERSION + "\n" + embed_passage_text(text_raw))


def passages_to_embed(chunks) -> list[str]:
    """The texts to hand to Embedder.embed_passages for these chunks: the repaired copy of each text_raw, never text_norm."""
    return [embed_passage_text(c.text_raw) for c in chunks]


class Embedder(ABC):
    id: str = ""
    dim: int = 0

    @abstractmethod
    def embed_query(self, text: str) -> list[float]: ...

    @abstractmethod
    def embed_passages(self, texts: list[str]) -> list[list[float]]: ...

    @property
    def ready(self) -> bool:
        """True when a query can be embedded now without loading anything (used for status; never raises)."""
        return True


class NoEmbedder(Embedder):
    id = "none"

    def embed_query(self, text: str) -> list[float]:
        raise EmbedderUnavailable("embeddings are off (INVOICE_DESK_EMBED=off)")

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        raise EmbedderUnavailable("embeddings are off (INVOICE_DESK_EMBED=off)")


# ------------------------------------------------------------------------------------------------ local
E5_ID = "local:multilingual-e5-small-int8"
# Hashes of the two files, as recorded in docs/plans/rag-measurements.md (Xenova/multilingual-e5-small, revision 761b726).
E5_FILES = {
    "model_quantized.onnx": "f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193",
    "sentencepiece.bpe.model": "cfc8146abe2a0488e9e2a0c56de7952f7c11ab059eca145a0a727afce0db2865",
}
MAX_TOKENS = 512


def default_model_dir() -> Path:
    given = (os.environ.get("INVOICE_DESK_EMBED_MODEL_DIR") or "").strip()
    return Path(given) if given else Path.home() / ".cache" / "invoice-desk" / "multilingual-e5-small"


def _find(model_dir: Path, name: str) -> Path | None:
    for p in (model_dir / name, model_dir / "onnx" / name):
        if p.is_file():
            return p
    return None


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


class LocalOnnxEmbedder(Embedder):
    """multilingual-e5-small (MIT) int8 through onnxruntime. Queries are prefixed "query: " and passages "passage: ", as the
    model expects. One thread, to keep the memory and CPU of the host predictable."""
    id = E5_ID
    dim = 384

    def __init__(self, model_dir: str | Path | None = None, *, verify: bool = True):
        self.model_dir = Path(model_dir) if model_dir else default_model_dir()
        self.verify = verify
        self._lock = threading.Lock()
        self._session = None
        self._sp = None
        self._inputs: list[str] = []

    @property
    def ready(self) -> bool:
        return self._session is not None

    def available(self) -> str | None:
        """None when this embedder can run; otherwise the reason, without loading anything."""
        import importlib.util
        for mod in ("onnxruntime", "sentencepiece", "numpy"):
            if importlib.util.find_spec(mod) is None:
                return f'{mod} is not installed: py -m pip install -e ".[rag]"'
        for name in E5_FILES:
            if _find(self.model_dir, name) is None:
                return f"{name} not found in {self.model_dir} (set INVOICE_DESK_EMBED_MODEL_DIR; the files are listed in docs/plans/rag-measurements.md)"
        return None

    def _load(self) -> None:
        with self._lock:
            if self._session is not None:
                return
            why = self.available()
            if why:
                raise EmbedderUnavailable(why)
            paths = {name: _find(self.model_dir, name) for name in E5_FILES}
            if self.verify:
                for name, want in E5_FILES.items():
                    if _sha256(paths[name]) != want:
                        raise EmbedderUnavailable(f"{name} in {self.model_dir} is not the file this version expects (sha256 differs)")
            import onnxruntime as ort
            import sentencepiece as spm
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 1
            opts.inter_op_num_threads = 1
            sess = ort.InferenceSession(str(paths["model_quantized.onnx"]), opts, providers=["CPUExecutionProvider"])
            self._sp = spm.SentencePieceProcessor(model_file=str(paths["sentencepiece.bpe.model"]))
            self._inputs = [i.name for i in sess.get_inputs()]
            self._session = sess

    def _ids(self, text: str) -> list[int]:
        # XLM-R numbering: sentencepiece ids shifted by one, with <s>=0, <pad>=1, </s>=2, <unk>=3.
        ids = [3 if i == 0 else i + 1 for i in self._sp.encode(text)][: MAX_TOKENS - 2]
        return [0, *ids, 2]

    def _embed(self, texts: list[str], prefix: str) -> list[list[float]]:
        self._load()
        import numpy as np
        out: list[list[float]] = []
        for start in range(0, len(texts), 8):
            batch = [self._ids(prefix + t) for t in texts[start:start + 8]]
            width = max(len(b) for b in batch)
            ids = np.full((len(batch), width), 1, dtype=np.int64)
            mask = np.zeros((len(batch), width), dtype=np.int64)
            for r, b in enumerate(batch):
                ids[r, :len(b)] = b
                mask[r, :len(b)] = 1
            feed = {"input_ids": ids, "attention_mask": mask}
            if "token_type_ids" in self._inputs:
                feed["token_type_ids"] = np.zeros_like(ids)
            hidden = self._session.run(None, {k: v for k, v in feed.items() if k in self._inputs})[0]   # (batch, width, 384)
            m = mask[:, :, None].astype(hidden.dtype)
            pooled = (hidden * m).sum(axis=1) / np.maximum(m.sum(axis=1), 1e-9)
            pooled = pooled / np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-12)
            out.extend(pooled.astype("float32").tolist())
        return out

    def embed_query(self, text: str) -> list[float]:
        return self._embed([text], "query: ")[0]

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        return self._embed(texts, "passage: ")


# ------------------------------------------------------------------------------------------------ gemini
GEMINI_MODEL = "gemini-embedding-001"
GEMINI_DIM = 768
GEMINI_ID = f"gemini:{GEMINI_MODEL}:{GEMINI_DIM}"


def embedder_id_for(mode: str) -> str:
    """The id an index must carry for this INVOICE_DESK_EMBED mode."""
    return {"off": "none", "local": E5_ID, "gemini": GEMINI_ID}[mode]
_BASE = "https://generativelanguage.googleapis.com/v1beta/models"


class GeminiEmbedder(Embedder):
    """gemini-embedding-001, reduced to 768 dimensions and re-normalised, with the document and query task types.
    Tests give it a fake httpx transport; no real call is made by the test suite or by this repository's tools."""
    dim = GEMINI_DIM

    def __init__(self, api_key: str, model: str = GEMINI_MODEL, transport: httpx.BaseTransport | None = None):
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", model or ""):
            raise EmbedderUnavailable("model name has characters that are not allowed")
        if not (api_key or "").strip():
            raise EmbedderUnavailable("Gemini embeddings need an API key")
        self._key, self.model = api_key.strip(), model
        self.id = f"gemini:{model}:{GEMINI_DIM}"
        self.http = httpx.Client(timeout=60, transport=transport)

    def _post(self, action: str, body: dict) -> dict:
        try:
            r = self.http.post(f"{_BASE}/{self.model}:{action}", headers={"x-goog-api-key": self._key}, json=body)
        except httpx.HTTPError as exc:
            raise EmbedderUnavailable(f"Gemini could not be reached ({type(exc).__name__})") from None
        if r.status_code >= 400:
            hint = {401: "the key was not accepted", 403: "the key is not allowed to use this model", 404: "that model name was not found",
                    429: "rate limit or quota reached"}.get(r.status_code, "")
            raise EmbedderUnavailable(f"Gemini returned {r.status_code}" + (f" ({hint})" if hint else ""))
        try:
            return r.json()
        except ValueError:
            raise EmbedderUnavailable("Gemini returned something that is not JSON") from None

    def _request(self, text: str, task: str) -> dict:
        return {"model": f"models/{self.model}", "content": {"parts": [{"text": text}]}, "taskType": task,
                "outputDimensionality": GEMINI_DIM}

    def _values(self, item: dict) -> list[float]:
        try:
            vec = [float(x) for x in item["values"]]
        except (KeyError, TypeError, ValueError):
            raise EmbedderUnavailable("Gemini returned no embedding") from None
        if len(vec) != GEMINI_DIM:
            raise EmbedderUnavailable(f"Gemini returned {len(vec)} numbers, expected {GEMINI_DIM}")
        return unit(vec)

    def embed_query(self, text: str) -> list[float]:
        j = self._post("embedContent", self._request(text, "RETRIEVAL_QUERY"))
        return self._values(j.get("embedding") or {})

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for start in range(0, len(texts), 50):
            part = texts[start:start + 50]
            j = self._post("batchEmbedContents", {"requests": [self._request(t, "RETRIEVAL_DOCUMENT") for t in part]})
            items = j.get("embeddings") or []
            if len(items) != len(part):
                raise EmbedderUnavailable("Gemini returned a different number of embeddings than passages sent")
            out.extend(self._values(i) for i in items)
        return out


def build_embedder(mode: str | None = None, *, key: str | None = None, model_dir: str | Path | None = None,
                   transport: httpx.BaseTransport | None = None) -> Embedder:
    """The embedder for a mode. gemini needs the key; without one the caller should use BM25 only."""
    mode = mode or embed_mode()
    if mode == "off":
        return NoEmbedder()
    if mode == "local":
        return LocalOnnxEmbedder(model_dir)
    if mode == "gemini":
        return GeminiEmbedder(key or "", transport=transport)
    raise EmbedderUnavailable(f"unknown embedding mode {mode!r}")
