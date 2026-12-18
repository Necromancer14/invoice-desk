"""Cross-check our QR reader against rtlprint's ZATCA decoder (dev only, never a runtime dependency).

rtlprint (github.com/ahsanishaq721/rtlprint, MIT) is not in pyproject.toml and must not be added there. Install it
by hand into a throwaway virtual environment, then run this file with that environment's Python:

    py -m venv <somewhere outside the repo>
    <that venv>/Scripts/python -m pip install <path to a clone of rtlprint>
    <that venv>/Scripts/python tools/qr_crosscheck.py

It decodes every QR payload in data/samples/answers.json, plus a few built-in edge cases (Phase 2 tags, letters
counted instead of bytes, tags out of order), with both decoders and prints every disagreement. Differences in what
each side chooses to accept are listed as they are: this tool does not say which side is right.

Compared: whether the payload is accepted, the text of tags 1 to 5, and which of tags 6 to 9 are present.
Exit code 1 when a bundled sample disagrees (the built-in edge cases are expected to differ in places).
"""
from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from invoice_desk import qr  # noqa: E402

try:
    from rtlprint import zatca  # noqa: E402
except ImportError:
    sys.exit("rtlprint is not installed in this Python. See the top of tools/qr_crosscheck.py.")

# rtlprint's names for tags 1 to 5, and for tags 6 to 9, as ours
TEXT = {"seller": "seller_name", "vat_number": "seller_vat", "timestamp": "timestamp", "total": "total", "vat": "vat_amount"}
PHASE2 = {"invoice_hash": 6, "signature": 7, "public_key": 8, "ca_signature": 9}

NAME, VAT, STAMP = "مقهى النخلة", "300000000000003", "2026-12-07T10:30:00Z"


def tlv(entries) -> bytes:
    """(tag, bytes, optional stated length) entries as raw TLV."""
    out = bytearray()
    for e in entries:
        tag, value, length = (*e, None)[:3] if len(e) == 2 else e
        out += bytes([tag, len(value) if length is None else length]) + value
    return bytes(out)


def b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def phase1(name=NAME):
    return [(1, name.encode()), (2, VAT.encode()), (3, STAMP.encode()), (4, b"115.00"), (5, b"15.00")]


RAW = {6: b"\xff\xfe\xfd", 7: b"\x30\x45\x02\x21\x00\x80", 8: b"\xc3", 9: b"\xff" * 70}  # not valid UTF-8
EXTRA = {
    "extra: tags 1 to 5": b64(tlv(phase1())),
    "extra: tags 1 to 8": b64(tlv(phase1() + [(t, RAW[t]) for t in (6, 7, 8)])),
    "extra: tags 1 to 9, bytes not UTF-8": b64(tlv(phase1() + [(t, RAW[t]) for t in (6, 7, 8, 9)])),
    "extra: Arabic length counts letters (11), name is 21 bytes": b64(tlv([(1, NAME.encode(), len(NAME))] + phase1()[1:])),
    "extra: letters counted, with tags 6 to 9 present": b64(tlv([(1, NAME.encode(), len(NAME))] + phase1()[1:] + [(t, RAW[t]) for t in (6, 7, 8, 9)])),
    "extra: tag 10 after tag 5": b64(tlv(phase1() + [(10, b"x")])),
    "extra: tags 7 then 6": b64(tlv(phase1() + [(7, RAW[7]), (6, RAW[6])])),
    "extra: tag 7 twice": b64(tlv(phase1() + [(7, RAW[7]), (7, RAW[7])])),
    "extra: tag 6 before tag 5": b64(tlv(phase1()[:4] + [(6, RAW[6]), (5, b"15.00")])),
    "extra: no total (tag 4)": b64(tlv([e for e in phase1() if e[0] != 4])),
    "extra: tag 3 not UTF-8": b64(tlv(phase1()[:2] + [(3, b"\xff\xfe")] + phase1()[3:])),
    "extra: newline inside the base64": b64(tlv(phase1()))[:20] + "\n" + b64(tlv(phase1()))[20:],
    "extra: cut short": b64(tlv(phase1())[:-3]),
    "extra: empty text": "",
}


def ours(payload: str) -> dict:
    info = qr.inspect(payload)
    return {"ok": not info["problems"], "why": "; ".join(info["problems"]), "text": info["values"] or {}, "phase2": info["phase2"]}


def theirs(payload: str) -> dict:
    try:
        got = zatca.decode(payload)
    except zatca.ZatcaError as e:
        return {"ok": False, "why": str(e), "text": {}, "phase2": []}
    text = {TEXT[k]: v for k, v in got.items() if k in TEXT}
    other = [k for k in got if k not in TEXT and k not in PHASE2]
    return {"ok": True, "why": ("tags outside 1 to 9 accepted: " + ", ".join(other)) if other else "", "text": text,
            "phase2": sorted(PHASE2[k] for k in got if k in PHASE2), "other": other, "missing": [k for k in TEXT if k not in got]}


def differences(a: dict, b: dict) -> list[str]:
    """What differs between our reading (a) and rtlprint's (b)."""
    if a["ok"] != b["ok"]:
        return [f"accepted by {'us' if a['ok'] else 'rtlprint'} only"]
    if not a["ok"]:
        return []  # both refuse it; the wording of the reason is not compared
    out = []
    if a["text"] != b["text"]:
        out.append(f"text of tags 1 to 5: ours {a['text']} vs rtlprint {b['text']}")
    if a["phase2"] != b["phase2"]:
        out.append(f"tags 6 to 9: ours {a['phase2']} vs rtlprint {b['phase2']}")
    return out


def main() -> int:
    answers = json.loads((ROOT / "data" / "samples" / "answers.json").read_text(encoding="utf-8"))
    samples = {f"{it['id']}": it["truth"].get("qr_payload") for it in answers["invoices"] if it["truth"].get("qr_payload")}
    print(f"rtlprint {getattr(__import__('rtlprint'), '__version__', '?')}; {len(samples)} sample QR payloads, {len(EXTRA)} built-in cases")
    bad_samples = 0
    for label, payload in {**samples, **EXTRA}.items():
        a, b = ours(payload), theirs(payload)
        diff = differences(a, b)
        if not diff and a["ok"] and b.get("other"):
            diff = [f"rtlprint accepts a tag outside 1 to 9 ({', '.join(b['other'])}), we do not"]
        if not diff and b["ok"] and b.get("missing"):
            diff = [f"rtlprint accepts a payload with no {', '.join(b['missing'])}"]
        if diff:
            bad_samples += 0 if label.startswith("extra:") else 1
            print(f"DIFFERENT {label}")
            for d in diff:
                print(f"    {d}")
            print(f"    ours: {'ok' if a['ok'] else 'refused: ' + a['why']}")
            print(f"    rtlprint: {'ok' + (' (' + b['why'] + ')' if b['why'] else '') if b['ok'] else 'refused: ' + b['why']}")
    print(f"{bad_samples} bundled samples differ")
    return 1 if bad_samples else 0


if __name__ == "__main__":
    sys.exit(main())
