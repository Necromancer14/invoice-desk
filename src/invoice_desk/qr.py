"""The TLV payload that Saudi simplified tax invoices carry in their QR code.

Tags 1 to 5: seller name, VAT number, timestamp, total with VAT, VAT amount.
Each entry is tag (1 byte), length (1 byte), value (UTF-8). The whole thing is base64.
Phase 2 adds tags 6 to 9 (raw bytes: hash, signatures, key). They are accepted but never decoded or verified.
The length is a count of bytes, not letters: an Arabic letter takes 2 bytes. Some suppliers count letters.
"""
from __future__ import annotations

import base64

TAGS = {1: "seller_name", 2: "seller_vat", 3: "timestamp", 4: "total", 5: "vat_amount"}
# how a tag is named in a sentence (the portal translates these)
TAG_WORDS = {1: "seller name", 2: "VAT number", 3: "time stamp", 4: "total", 5: "VAT amount"}
# Phase 2 tags (invoice hash, signature and key material): kept as raw bytes, never decoded, never verified
PHASE2_TAGS = (6, 7, 8, 9)
PHASE2_NOTE = "Phase 2 fields present (not verified)"


def encode(seller_name: str, vat: str, timestamp: str, total: float, vat_amount: float) -> str:
    out = bytearray()
    for tag, value in enumerate([seller_name, vat, timestamp, f"{total:.2f}", f"{vat_amount:.2f}"], start=1):
        raw = value.encode("utf-8")
        if len(raw) > 255:
            raise ValueError("TLV value too long")
        out += bytes([tag, len(raw)]) + raw
    return base64.b64encode(bytes(out)).decode("ascii")


def _entries_by_bytes(raw: bytes):
    """[(tag, stated length, value bytes)], or None when an entry runs past the end."""
    out, i = [], 0
    while i < len(raw):
        if i + 2 > len(raw):
            return None
        tag, n = raw[i], raw[i + 1]
        if i + 2 + n > len(raw):
            return None
        out.append((tag, n, raw[i + 2 : i + 2 + n]))
        i += 2 + n
    return out


def _entries_by_letters(raw: bytes):
    """The same, but each length of tags 1 to 5 counts UTF-8 letters (code points), as some suppliers wrongly do.
    Other tags (6 to 9 and beyond) are raw bytes, so their length always counts bytes."""
    out, i = [], 0
    while i < len(raw):
        if i + 2 > len(raw):
            return None
        tag, n = raw[i], raw[i + 1]
        i += 2
        start = i
        if tag not in TAGS:
            i += n
            if i > len(raw):
                return None
            out.append((tag, n, raw[start:i]))
            continue
        for _ in range(n):
            if i >= len(raw):
                return None
            b = raw[i]
            step = 1 if b < 0x80 else 2 if b >> 5 == 0b110 else 3 if b >> 4 == 0b1110 else 4 if b >> 3 == 0b11110 else 0
            if not step:
                return None
            i += step
        if i > len(raw):
            return None
        out.append((tag, n, raw[start:i]))
    return out


def _clean(entries) -> bool:
    """Tags 1 to 5 in order, then any of the Phase 2 tags 6 to 9 in ascending order."""
    tags = [e[0] for e in entries]
    rest = tags[5:]
    return tags[:5] == [1, 2, 3, 4, 5] and all(t in PHASE2_TAGS for t in rest) and rest == sorted(set(rest))


def _structure(entries) -> list[str]:
    """What is wrong with a parsed payload: it must have tags 1 to 5, each once, in order, then at most the Phase 2
    tags 6 to 9, each once, ascending, and nothing else."""
    problems, seen, last = [], set(), 0
    for tag, _n, _v in entries:
        if tag not in TAG_WORDS and tag not in PHASE2_TAGS:
            problems.append(f"QR has an unknown tag ({tag})")
        elif tag in seen:
            problems.append(f"QR repeats the {TAG_WORDS[tag]} tag" if tag in TAG_WORDS else f"QR repeats Phase 2 tag {tag}")
        else:
            if tag < last:
                problems.append("QR tags are out of order")
            last = max(last, tag)
        seen.add(tag)
    problems += [f"QR has no {word}" for tag, word in TAG_WORDS.items() if tag not in seen]
    return list(dict.fromkeys(problems))


def _values(entries, errors: str = "replace") -> dict:
    """The text of tags 1 to 5. Other tags are opaque bytes and are never decoded."""
    return {TAGS[tag]: v.decode("utf-8", errors) for tag, _n, v in entries if tag in TAGS}


def _bad_text(entries) -> list[str]:
    """Sentences for tags 1 to 5 whose bytes are not valid UTF-8 (they would otherwise decode with replacement characters)."""
    out = []
    for tag, _n, v in entries:
        if tag in TAGS:
            try:
                v.decode("utf-8")
            except UnicodeDecodeError:
                out.append(f"QR {TAG_WORDS[tag]} is not valid UTF-8 text")
    return list(dict.fromkeys(out))


def _phase2(entries) -> list[int]:
    return sorted({tag for tag, _n, _v in entries if tag in PHASE2_TAGS})


def inspect(payload: str | None) -> dict:
    """Read a payload and check its structure.

    Returns {"values": dict | None, "problems": [sentences], "recovered": bool, "phase2": [tags 6 to 9 present]}.
    No problems means a well built payload. When the lengths count letters instead of bytes and the tags then line up, "values" holds what was
    read that way and "recovered" is True; the problem sentence says which tag and by how much.
    """
    if not payload or not payload.strip():
        return {"values": None, "problems": ["QR payload is not valid base64"], "recovered": False, "phase2": []}
    try:
        raw = base64.b64decode(payload.strip(), validate=True)
    except Exception:
        return {"values": None, "problems": ["QR payload is not valid base64"], "recovered": False, "phase2": []}
    by_bytes = _entries_by_bytes(raw)
    if by_bytes is not None and _clean(by_bytes):
        bad = _bad_text(by_bytes)
        if bad:
            return {"values": None, "problems": bad, "recovered": False, "phase2": _phase2(by_bytes)}
        return {"values": _values(by_bytes), "problems": [], "recovered": False, "phase2": _phase2(by_bytes)}
    by_letters = _entries_by_letters(raw)
    if by_letters is not None and _clean(by_letters):
        bad = _bad_text(by_letters)
        if bad:
            return {"values": None, "problems": bad, "recovered": False, "phase2": _phase2(by_letters)}
        wrong = [(t, n, len(v)) for t, n, v in by_letters if t in TAG_WORDS and n != len(v)]
        if wrong:
            return {"values": _values(by_letters, "strict"), "recovered": True, "phase2": _phase2(by_letters), "problems": [
                f"QR length counts letters, not bytes: {TAG_WORDS[t]}: length says {n}, the value is {size} bytes" for t, n, size in wrong]}
    if by_bytes is None:
        return {"values": None, "problems": ["QR payload is cut short: an entry runs past the end"], "recovered": False, "phase2": []}
    bad = _bad_text(by_bytes)
    values = None if bad else _values(by_bytes) or None
    return {"values": values, "problems": list(dict.fromkeys(_structure(by_bytes) + bad)), "recovered": False, "phase2": _phase2(by_bytes)}


def decode(payload: str | None) -> dict | None:
    """The values in a payload, or None when it cannot be read. Check inspect() for whether it is well built."""
    return inspect(payload)["values"]
