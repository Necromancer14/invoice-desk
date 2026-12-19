"""PDF to pages to sections to chunks, and the rules corpus.

The chunker keeps three things with every chunk: the document, the page, and the section (heading path). Chunks do not
cross pages, with one exception: a tail of fewer than MIN_TAIL words at the bottom of a page is carried forward into the
next page's first chunk, and that chunk then records page (where it began) and page_end.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .normalize import clean_raw, detect_lang, normalize, tokenize

CHUNKER_VERSION = "1"
TARGET_WORDS = 220   # a chunk is closed once it reaches about this size
MAX_WORDS = 280      # and never grows past this (one long paragraph is cut on sentence boundaries)
OVERLAP_WORDS = 30   # words repeated at the start of a chunk that continues a section after a size split
MIN_TAIL = 40        # a page-end tail smaller than this joins the next page's first chunk
MIN_SPLIT = 30       # a heading closes the current chunk only when it already holds this many words of content

RULES_DOC = "Invoice Desk rules"
RULES_AR_FILE = Path(__file__).with_name("rules_ar.json")


@dataclass
class Chunk:
    chunk_id: str
    corpus: str                 # "pdf" or "rules"
    doc: str                    # file stem, or RULES_DOC
    title: str                  # a readable name for the document
    page: int | None            # first page (1-based); None for rules
    page_end: int | None
    section: str                # heading path, or the rule type for rules
    lang: str                   # "en" or "ar"
    text_raw: str               # what is quoted back
    text_norm: str              # what is indexed
    source_sha256: str
    chunker_version: str = CHUNKER_VERSION
    flagged: str | None = None  # text that reads like an instruction to an AI (the chunk is still indexed; it is data)


@dataclass
class IngestReport:
    doc: str
    pages: int = 0
    empty_pages: list[int] = field(default_factory=list)   # pages with no extractable text (scanned or blank), skipped
    chunks: int = 0
    words: int = 0
    flagged: int = 0
    not_indexed: str | None = None                         # why the whole file was left out


def _words(text: str) -> int:
    return len(text.split())


# ------------------------------------------------------------------------------------------------ headings
_NUMBERED = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){0,4})[.)]?\s+(?=[^\W\d_])(.{2,})$")
_ARABIC_NUMBERED = re.compile(r"^\.\s*([؀-ۿ][^\d]{1,90}?)\s*(\d{1,2}(?:\.\d{1,2}){0,4})$")
_KEYWORD_EN = re.compile(r"^(article|section|chapter|part|annex|appendix|schedule)\b", re.I)
_KEYWORD_AR = {"الماده", "الفصل", "الباب", "البند", "القسم", "الملحق", "الجزء"}
_ITEM = re.compile(r"^(?:[-•●▪◦*–]|\(?[A-Za-z0-9]{1,3}[.)]|\(\d{1,2}\))\s+\S")
_SENTENCE_END = re.compile(r"[.!?؟:;]$")
_SMALL_WORDS = {"a", "an", "and", "as", "at", "by", "for", "in", "of", "on", "or", "the", "to", "with"}


def heading_of(line: str, next_line: str | None = None) -> tuple[int, str] | None:
    """(level, text) when a line looks like a heading: numbered (3, 3.2), Article/Section/Chapter and the Arabic
    equivalents (level 1), or, only when the next line is a real sentence of 8 words or more, an all capitals line (level 1)
    or a short Title Case line (level 2). The sentence test keeps labels in diagrams and tables from becoming headings."""
    s = line.strip()
    words = s.split()
    if not s or len(s) > 110 or len(words) > 12 or re.search(r"\.{3,}", s):
        return None
    m = _NUMBERED.match(s)
    if m and not s.endswith((".", ":", ";", ",")):
        # "1. Phase 1 (Generation Phase): Generation of ..." is a list item, not a heading
        return (m.group(1).count(".") + 1, s) if len(words) <= 10 and ": " not in s and ", " not in s else None
    ar = _ARABIC_NUMBERED.match(s)
    if ar:  # an Arabic heading comes out with its number at the end of the line: ". المقدمة1" or ". الهيئة1.4"
        return ar.group(2).count(".") + 1, f"{ar.group(2)} {ar.group(1).strip()}"
    if re.search(r"[؀-ۿ]", s):
        first = normalize(words[0])
        return (1, s) if first in _KEYWORD_AR and not s.endswith((".", ";", ",")) and len(words) <= 10 else None
    if _KEYWORD_EN.match(s):
        return (1, s) if not s.endswith((".", ";", ",")) and len(words) <= 10 else None
    if _SENTENCE_END.search(s) or _ITEM.match(s) or len(words) > 8:
        return None
    if next_line is None or len(next_line.split()) < 8 or _NUMBERED.match(next_line.strip()):
        return None
    letters = re.sub(r"[^A-Za-z]", "", s)
    if len(letters) >= 3 and letters.isupper():
        return 1, s
    if len(words) >= 2 and all(w[:1].isupper() or w.lower() in _SMALL_WORDS or not w[:1].isalpha() for w in words) and words[0][:1].isupper():
        return 2, s
    return None


# ------------------------------------------------------------------------------------------------ chunking
def _drop_running_lines(pages: list[list[str]]) -> list[list[str]]:
    """Remove page numbers and headers or footers that repeat on many pages (only the first and last 3 lines of a page)."""
    def key(line: str) -> str:
        return re.sub(r"\d+", "#", normalize(line))

    counts: dict[str, int] = {}
    non_empty = [p for p in pages if p]
    for p in non_empty:
        for k in {key(line) for line in p[:3] + p[-3:] if len(line) <= 300}:   # once per page
            counts[k] = counts.get(k, 0) + 1
    limit = max(3, len(non_empty) // 4)
    repeated = {k for k, n in counts.items() if n >= limit}
    out = []
    for p in pages:
        last = len(p) - 3
        kept = [line for i, line in enumerate(p)
                if not ((i < 3 or i >= last) and (key(line) in repeated or re.fullmatch(r"(page\s*)?\d{1,3}(\s*(of|/)\s*\d{1,3})?", normalize(line))))]
        out.append(kept)
    return out


def _join_lines(lines: list[str]) -> str:
    out = ""
    for line in lines:
        if not out:
            out = line
        elif out.endswith("-") and line[:1].islower() and out[-2:-1].isalpha():
            out = out[:-1] + line
        else:
            out += " " + line
    return out


def _split_long(text: str) -> list[str]:
    """A unit above MAX_WORDS, cut on sentence ends and then, if still needed, on words."""
    pieces, cur = [], []
    for sentence in re.split(r"(?<=[.!?؟؛])\s+", text):
        sw = sentence.split()
        while len(sw) > TARGET_WORDS:
            if cur:
                pieces.append(" ".join(cur))
                cur = []
            pieces.append(" ".join(sw[:TARGET_WORDS]))
            sw = sw[TARGET_WORDS:]
        if len(cur) + len(sw) > TARGET_WORDS and cur:
            pieces.append(" ".join(cur))
            cur = []
        cur += sw
    if cur:
        pieces.append(" ".join(cur))
    return pieces


@dataclass
class _Buf:
    parts: list[str] = field(default_factory=list)   # units (and headings) in order
    content: int = 0                                  # words of real content, not counting headings or overlap
    words: int = 0
    page: int | None = None
    page_end: int | None = None
    section: str = ""
    seeded: bool = False                              # starts with overlap text from the previous chunk

    def add(self, text: str, page: int, section: str, content: bool) -> None:
        if not self.parts:
            self.page = page
        if content and not self.content:
            self.section = section                    # the section in force where the real content starts
        elif not self.parts:
            self.section = section
        self.parts.append(text)
        self.page_end = page
        self.words += _words(text)
        if content:
            self.content += _words(text)


def chunk_pages(doc: str, pages: list[str], *, source_sha256: str = "", title: str | None = None) -> list[Chunk]:
    """Chunks for a document given as one text per page. Empty pages produce nothing."""
    lines_by_page = _drop_running_lines([[ln.strip() for ln in p.splitlines() if ln.strip()] for p in pages])
    chunks: list[Chunk] = []
    buf = _Buf()
    stack: list[tuple[int, str]] = []
    title = title or doc

    def path() -> str:
        return " > ".join(t for _l, t in stack)[:200]

    def flush(overlap: bool = False) -> None:
        nonlocal buf
        if buf.content:
            raw = clean_raw("\n".join(buf.parts))
            chunks.append(Chunk(
                chunk_id=f"{doc}-{len(chunks) + 1:04d}", corpus="pdf", doc=doc, title=title, page=buf.page, page_end=buf.page_end,
                section=buf.section, lang=detect_lang(raw), text_raw=raw, text_norm=normalize(raw), source_sha256=source_sha256))
            tail = " ".join(raw.split()[-OVERLAP_WORDS:]) if overlap else ""
            nxt = _Buf()
            if tail:
                nxt.add(tail, buf.page_end, buf.section, content=False)
                nxt.seeded = True
            buf = nxt

    for number, lines in enumerate(lines_by_page, 1):
        units: list[tuple[str, str, bool, int, str]] = []   # (kind, text, is_item, heading level, heading label)
        cur: list[str] = []                                 # kind is "heading" or "text"

        def close() -> None:
            if cur:
                units.append(("text", _join_lines(cur), bool(_ITEM.match(cur[0])), 0, ""))
                cur.clear()

        for i, line in enumerate(lines):
            h = heading_of(line, lines[i + 1] if i + 1 < len(lines) else None)
            if h:
                close()
                units.append(("heading", line, False, h[0], h[1]))
                continue
            if _ITEM.match(line):
                close()
            cur.append(line)
            if _SENTENCE_END.search(line):
                close()
        close()
        # list items stay with the line that leads into them
        merged: list[tuple[str, str, bool, int, str]] = []
        for kind, text, item, level, label in units:
            if item and merged and merged[-1][0] == "text" and _words(merged[-1][1]) + _words(text) <= MAX_WORDS:
                merged[-1] = ("text", merged[-1][1] + "\n" + text, True, 0, "")
            else:
                merged.append((kind, text, item, level, label))
        for kind, text, _item, level, label in merged:
            if kind == "heading":
                if buf.content >= MIN_SPLIT or (buf.content and buf.page_end != number):
                    flush()                      # a heading starts a new chunk (a bare heading waits for its content)
                if buf.seeded and not buf.content:
                    buf = _Buf()                 # no overlap into a new section
                while stack and stack[-1][0] >= level:
                    stack.pop()
                stack.append((level, clean_raw(label)))
                buf.add(text, number, path(), content=False)
                continue
            for piece in (_split_long(text) if _words(text) > MAX_WORDS else [text]):
                w = _words(piece)
                if buf.content and buf.words + w > MAX_WORDS:
                    flush(overlap=True)
                buf.add(piece, number, path(), content=True)
                if buf.content >= TARGET_WORDS:
                    flush(overlap=True)
        if buf.content >= MIN_TAIL:
            flush()
        elif not buf.content and buf.seeded:
            buf = _Buf()                         # chunks do not cross pages: drop an overlap seed with nothing after it
        # a smaller tail stays in buf and joins the first chunk of the next page
    flush()
    return chunks


# ------------------------------------------------------------------------------------------------ PDFs
_AR_FORWARD = ["في", "من", "على", "الى", "عن", "هذا", "التي", "الذي", "ان", "او"]


def looks_reversed(text: str) -> bool:
    """True when Arabic text comes out in visual (reversed) order: common words appear spelled backwards more often than forwards."""
    toks = tokenize(text)
    ar = [t for t in toks if re.search(r"[ء-ي]", t)]
    if len(ar) < 50:
        return False
    fwd = {normalize(w) for w in _AR_FORWARD}
    back = {w[::-1] for w in fwd} - fwd
    f, b = sum(t in fwd for t in ar), sum(t in back for t in ar)
    return b >= 5 and b > 2 * f


def pdf_pages(blob: bytes) -> list[str]:
    """One text per page, from pypdf (the extractor that keeps Arabic in logical order; see docs/plans/rag-measurements.md)."""
    import io

    from pypdf import PdfReader

    out = []
    for page in PdfReader(io.BytesIO(blob)).pages:
        try:
            text = page.extract_text() or ""
        except Exception:  # noqa: BLE001 - one unreadable page is reported as empty, not fatal
            text = ""
        out.append(re.sub(r"[ \t]{2,}", " ", text))
    return out


def _title(pages: list[str], stem: str) -> str:
    """The first short line of page 1 that reads like a title; the file name when none does."""
    for line in [ln.strip() for ln in (pages[0].splitlines() if pages else [])][:8]:
        w = line.split()
        if 2 <= len(w) <= 14 and not _SENTENCE_END.search(line) and re.search(r"[^\W\d_]{3}", line) and not re.search(r"\d{4}", line):
            return clean_raw(line)
    return stem


def ingest_pdf(path: str | Path) -> tuple[list[Chunk], IngestReport]:
    """Chunks for one PDF and a report of what was skipped. Never raises for a bad file; the report says why nothing was indexed."""
    path = Path(path)
    report = IngestReport(doc=path.stem)
    try:
        blob = path.read_bytes()
        pages = pdf_pages(blob)
    except Exception as exc:  # noqa: BLE001
        report.not_indexed = f"could not be read as a PDF ({type(exc).__name__})"
        return [], report
    report.pages = len(pages)
    report.empty_pages = [i for i, p in enumerate(pages, 1) if not p.strip()]
    if report.empty_pages and len(report.empty_pages) == len(pages):
        report.not_indexed = "no page has extractable text (scanned?); OCR is not supported"
        return [], report
    if looks_reversed("\n".join(pages)):
        report.not_indexed = "Arabic text is extracted in reverse order"
        return [], report
    sha = hashlib.sha256(blob).hexdigest()
    chunks = chunk_pages(path.stem, pages, source_sha256=sha, title=_title(pages, path.stem))
    _flag(chunks)
    report.chunks, report.words = len(chunks), sum(_words(c.text_raw) for c in chunks)
    report.flagged = sum(1 for c in chunks if c.flagged)
    return chunks, report


def _flag(chunks: list[Chunk]) -> None:
    """Mark chunks whose text reads like an instruction to an AI. They stay searchable; callers treat the text as data."""
    from ..agent import hidden_instructions

    for c in chunks:
        c.flagged = hidden_instructions(c.text_raw)


# ------------------------------------------------------------------------------------------------ rules corpus
SEVERITY_PHRASE = {"reject": "Rejects the invoice", "review": "Sends it to review", "info": "Informational only"}
FRAME = ["What it checks", "Settings", "Rule", "If it fails", "Message shown to reviewers when it fails", *SEVERITY_PHRASE.values()]


def _param_name(name: str) -> str:
    return name.replace("_", " ")


def rule_text_keys() -> list[str]:
    """Every English string the rules corpus uses that needs an Arabic counterpart (looked up in web/src/locales/ar.json)."""
    from ..default_rules import DEFAULT_RULES
    from ..rules import RULE_TYPES

    keys = list(FRAME)
    for spec in RULE_TYPES.values():
        keys += [spec["label"], spec["description"]]
        for p in spec["params"]:
            keys += [_param_name(p["name"]), p.get("help", "")]
    for r in DEFAULT_RULES:
        keys += [r["name"], r.get("message", "")]
    return sorted({k for k in keys if k})


def _value(v) -> str | None:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, list):
        return ", ".join(str(x) for x in v)
    return str(v)


def rules_chunks(arabic: dict[str, str] | None = None) -> list[Chunk]:
    """One chunk per rule type per language: label, what it checks, its settings, and what the default rules of that type do on failure.
    Arabic comes from rules_ar.json, a copy of the Arabic strings in the portal made by tools/build_guidance_rules_ar.py."""
    from ..default_rules import DEFAULT_RULES
    from ..rules import RULE_TYPES

    if arabic is None:
        arabic = json.loads(RULES_AR_FILE.read_text(encoding="utf-8"))
    out: list[Chunk] = []
    for lang, tr in (("en", lambda s: s), ("ar", lambda s: arabic[s])):
        for type_key, spec in RULE_TYPES.items():
            lines = [tr(spec["label"]), f"{tr('What it checks')}: {tr(spec['description'])}"]
            settings = []
            for p in spec["params"]:
                part, val = tr(_param_name(p["name"])), _value(p["default"])
                part = f"{part} = {val}" if val is not None else part
                settings.append(f"{part} ({tr(p['help'])})" if p.get("help") else part)
            if settings:
                lines.append(f"{tr('Settings')}: " + "; ".join(settings))
            for r in DEFAULT_RULES:
                if r["type"] != type_key:
                    continue
                line = f"{tr('Rule')}: {tr(r['name'])}. {tr('If it fails')}: {tr(SEVERITY_PHRASE[r['severity']])}"
                if r.get("message"):
                    line += f". {tr('Message shown to reviewers when it fails')}: {tr(r['message'])}"
                lines.append(line)
            raw = "\n".join(lines)
            out.append(Chunk(
                chunk_id=f"rules:{type_key}:{lang}", corpus="rules", doc=RULES_DOC, title=RULES_DOC, page=None, page_end=None,
                section=type_key, lang=lang, text_raw=raw, text_norm=normalize(raw),
                source_sha256=hashlib.sha256(raw.encode("utf-8")).hexdigest()))
    return out
