"""Where a field's value is printed on the original, so the portal can point at it.

Only places that can be shown to hold the value are returned, never a guess:
- text invoices: character offsets (UTF-16, as the browser counts them) of the value in the file's text;
- PDFs with a text layer: the boxes of the value's characters on its page, as fractions of the page (top-left origin);
- UBL XML: the field's anchor in the portal's invoice view, when the XML holds that element;
- photos and PDFs without text: nothing, with the reason;
- the QR code itself, in a PDF or an image file: its place as drawn on the page (read from the PDF, or measured by the QR
  reader on an image), so a QR check can show the code and the printed value it disagrees with.
A value is taken after its label on a line (English or Arabic), or without a label only when it occurs exactly once.
Amounts are matched by value, not by spelling: with or without thousands separators, trailing zeros, currency text next to
them, in Western or Arabic digits. Dates, VAT numbers and IBANs are matched as whole tokens, with or without spaces.
"""
from __future__ import annotations

import hashlib
import re
from datetime import date
from functools import lru_cache

from .textnorm import parse_date

# Arabic-Indic and Eastern Arabic digits, and the Arabic decimal and thousands marks, one character for one,
# so offsets in the normalised text are offsets in the original
_DIGITS = {**{chr(0x0660 + i): str(i) for i in range(10)}, **{chr(0x06F0 + i): str(i) for i in range(10)},
           "٫": ".", "٬": ",", "،": ","}
_TRANS = str.maketrans(_DIGITS)

FIELDS = ("invoice_number", "issue_date", "due_date", "seller_name", "seller_vat", "buyer_name", "buyer_vat",
          "currency", "subtotal", "vat_amount", "total", "iban", "po_number", "qr_payload")
AMOUNTS = {"subtotal", "vat_amount", "total"}
DATES = {"issue_date", "due_date"}
DIGIT_RUNS = {"seller_vat", "buyer_vat"}

# labels a value may follow on its line; the longest that fits wins, so "Total excluding VAT" is not read as "Total"
LABELS: dict[str, list[str]] = {
    "invoice_number": ["invoice no", "invoice number", "invoice #", "invoice", "رقم الفاتورة"],
    "issue_date": ["issue date", "invoice date", "date of issue", "date", "تاريخ الإصدار", "تاريخ الفاتورة", "التاريخ"],
    "due_date": ["due date", "payment due", "تاريخ الاستحقاق"],
    "seller_name": ["seller", "supplier", "vendor", "from", "البائع", "المورد"],
    "seller_vat": ["seller vat no", "seller vat number", "seller vat", "vat no", "vat number", "vat registration number",
                   "الرقم الضريبي للبائع", "الرقم الضريبي للمورد", "الرقم الضريبي"],
    "buyer_name": ["buyer", "bill to", "customer", "المشتري", "العميل"],
    "buyer_vat": ["buyer vat no", "buyer vat number", "buyer vat", "الرقم الضريبي للمشتري", "الرقم الضريبي للعميل"],
    "currency": ["currency", "العملة"],
    "subtotal": ["subtotal", "sub-total", "sub total", "total excluding vat", "total before vat", "المجموع الفرعي",
                 "الإجمالي قبل الضريبة", "المجموع قبل الضريبة"],
    "vat_amount": ["vat amount", "vat", "tax", "ضريبة القيمة المضافة", "مبلغ الضريبة", "الضريبة"],
    "total": ["total (including vat)", "total including vat", "total incl. vat", "grand total", "amount due", "total",
              "الإجمالي شامل الضريبة", "المبلغ الإجمالي", "الإجمالي"],
    "iban": ["iban", "رقم الآيبان", "الآيبان", "الايبان"],
    "po_number": ["po number", "po no", "po #", "purchase order", "رقم أمر الشراء", "أمر الشراء"],
    "qr_payload": ["qr", "qr code", "رمز الاستجابة السريعة"],
}

# what a failed check points at, by rule type; a rule's own "field" parameter wins where it has one
CHECK_FIELD = {"vat_rate": "vat_amount", "totals": "total", "currency": "currency", "qr_match": "qr_payload",
               "qr_present": "qr_payload", "duplicate": "invoice_number", "vendor_known": "seller_name",
               "vendor_blocked": "seller_name", "vendor_vat": "seller_vat", "vendor_iban": "iban", "po_amount": "po_number"}
FIELD_PARAM = {"vat_number": "seller_vat", "regex": None, "date_valid": "issue_date", "amount_limit": "total"}


def check_field(rule: dict) -> str | None:
    """The field a rule's check is about, or None (required fields, confidence, line maths, expressions)."""
    kind, params = rule.get("type"), rule.get("params") or {}
    if kind in FIELD_PARAM:
        f = params.get("field") or FIELD_PARAM[kind]
        return f if f in FIELDS else None
    if kind == "date_order":
        f = params.get("second") or "due_date"
        return f if f in FIELDS else None
    return CHECK_FIELD.get(kind)


def normalise(text: str) -> str:
    return text.translate(_TRANS)


def _num(s: str) -> float | None:
    """A printed number as a float: thousands separators (comma, no-break or thin space, a space) are dropped, and in the
    European form 12.420,66 the comma is the decimal mark."""
    s = s.replace("−", "-").strip()
    try:
        if re.fullmatch(r"-?\d{1,3}(?:\.\d{3})+,\d{1,2}", s):
            s = s.replace(".", "").replace(",", ".")
        return float(re.sub(r"[,    ]", "", s))
    except ValueError:
        return None


# A printed amount, in Western or Arabic digits (normalised before this), however it is written: with or without
# thousands separators (comma, no-break or thin space, European 12.420,66), with any number of decimals (trailing zeros),
# and with currency text touching it (SAR12,420.66, 12,420.66SAR, ١٢٬٤٢٠٫٦٦ر.س). It is not a piece of something longer: not
# inside an id or a date (ACM-2026-0001, 2026-11-05), a longer number or a percentage.
_BEFORE = r"(?:(?<![\w.,/\-])|(?<=SAR)|(?<=USD)|(?<=EUR)|(?<=AED)|(?<=SR)|(?<=ر\.س)|(?<=[﷼$€]))"
_AFTER = r"(?![\d%]|[.,]\d|[/\-]\d)(?=(?:SAR|USD|EUR|AED|SR)\b|ر\.س|[﷼$€]|(?!\w))"
_NUMBER = re.compile(rf"{_BEFORE}(?P<sign>[-−])?(?P<n>\d{{1,3}}(?:[,   ]\d{{3}})+(?:\.\d+)?|\d{{1,3}}(?:\.\d{{3}})+,\d{{1,2}}|\d+(?:\.\d+)?){_AFTER}")
# a plain space as the thousands separator ("12 420.66") is also how a table separates columns ("12 432.91"), so it is only
# read that way when nothing else matched
_SPACED = re.compile(rf"{_BEFORE}(?P<sign>[-−])?(?P<n>\d{{1,3}}(?: \d{{3}})+(?:\.\d+)?){_AFTER}")
_DATE = re.compile(r"(?<![\w/.-])(\d{4})([-/.])(\d{1,2})\2(\d{1,2})(?![\w/.-])|(?<![\w/.-])(\d{1,2})([-/.])(\d{1,2})\6(\d{4})(?![\w/.-])")


def _date_of(m: re.Match) -> date | None:
    try:
        if m.group(1):
            return date(int(m.group(1)), int(m.group(3)), int(m.group(4)))
        return date(int(m.group(8)), int(m.group(7)), int(m.group(5)))   # day first, as printed in Saudi Arabia
    except ValueError:
        return None


def _spaced(value: str) -> str:
    """A pattern for the value's characters with optional spaces between them (IBANs and VAT numbers in groups)."""
    return r"\s?".join(re.escape(c) for c in value)


def candidates(field: str, value, text: str) -> list[tuple[int, int]]:
    """Every place in the (normalised) text that holds the value as a whole token."""
    if value is None or value == "":
        return []
    if field in AMOUNTS:
        try:
            want = float(value)
        except (TypeError, ValueError):
            return []

        def same(m: re.Match) -> bool:
            v = _num(m.group("n"))
            return v is not None and abs(v - abs(want)) < 0.005 and (want < 0) == bool(m.group("sign"))
        hits = [m for m in _NUMBER.finditer(text) if same(m)] or [m for m in _SPACED.finditer(text) if same(m)]
        return [(m.start("sign") if m.group("sign") else m.start("n"), m.end("n")) for m in hits]
    if field in DATES:
        want = parse_date(value)   # ISO
        return [m.span() for m in _DATE.finditer(text) if (d := _date_of(m)) and d.isoformat() == want] if want else []
    s = normalise(str(value)).strip()
    if field in DIGIT_RUNS or field == "iban":
        s = re.sub(r"\s+", "", s)
        pat = rf"(?<![A-Za-z0-9]){_spaced(s)}(?![A-Za-z0-9])"
        return [m.span() for m in re.finditer(pat, text, re.I)]
    if field == "qr_payload":
        # base64 may be wrapped over lines by whoever printed it
        pat = r"\s*".join(re.escape(c) for c in s)
        return [m.span() for m in re.finditer(rf"(?<![A-Za-z0-9+/=]){pat}(?![A-Za-z0-9+/=])", text)]
    pat = r"\s+".join(re.escape(w) for w in s.split())
    return [m.span() for m in re.finditer(rf"(?<![\w]){pat}(?![\w])", text, re.I)]


def _label_score(field: str, text: str, start: int) -> int:
    """How strongly the line before the value says it is this field: the length of the longest label that starts the
    line (after numbering or bullets) and is followed only by punctuation or spaces up to the value; 0 if none.
    A value alone on the line after a line that is only a label (\"QR:\" then the payload) counts too."""
    line_start = text.rfind("\n", 0, start) + 1
    before = text[line_start:start]
    if not before.strip():   # the value starts its line: look at the line above
        prev_end = line_start - 1
        if prev_end <= 0:
            return 0
        prev_start = text.rfind("\n", 0, prev_end) + 1
        before = text[prev_start:prev_end].rstrip("\r")
        if not re.search(r"[:：]\s*$", before):
            return 0
    lead = re.sub(r"^[\s\d.)\-•*·]*", "", before).lower()
    return max((len(label) for label in LABELS.get(field, []) if lead.startswith(label) and _LABEL_REST.fullmatch(lead[len(label):])),
               default=0)


# what may stand between a label and its value: punctuation, a rate such as (15%), and a few words ("No", a currency)
_LABEL_REST = re.compile(r"[^\w]*(?:(?:(?:no|number|vat|sar|usd|eur|aed)\b|\d+(?:\.\d+)?%?)[^\w]*)*")


def _usable(field: str, text: str, span: tuple[int, int]) -> int | None:
    """The label score of a candidate, or None when it should not count: a bare whole number ("500", no separator, no
    decimals) with no label before it could be a quantity, a day or part of an id, so it is only taken where the line says
    which field it is."""
    score = _label_score(field, text, span[0])
    if score == 0 and field in AMOUNTS and text[span[0]:span[1]].lstrip("-−").isdigit():
        return None
    return score


def pick(field: str, value, text: str) -> tuple[int, int] | str:
    """The one place the value is printed, or why there is none: "not_found" or "ambiguous"."""
    norm = normalise(text)
    found = [span for span in candidates(field, value, norm) if _usable(field, norm, span) is not None]
    if not found:
        return "not_found"
    scored = [(s, span) for span in found if (s := _label_score(field, norm, span[0])) > 0]
    if scored:
        top = max(s for s, _ in scored)
        best = [span for s, span in scored if s == top]
        return best[0] if len(best) == 1 else "ambiguous"
    return found[0] if len(found) == 1 else "ambiguous"


def utf16(text: str, i: int) -> int:
    """A code point offset as the browser counts it (characters outside the BMP take two)."""
    return i + sum(1 for c in text[:i] if ord(c) > 0xFFFF)


def _text_spots(text: str, fields: dict) -> dict:
    out = {}
    for f in FIELDS:
        got = pick(f, fields.get(f), text)
        out[f] = {"reason": got} if isinstance(got, str) else {"start": utf16(text, got[0]), "end": utf16(text, got[1])}
    return out


def _pdf_pages(blob: bytes) -> tuple[list[dict], int]:
    """Each page's text and character boxes (fractions of the page, top-left origin), and the page count."""
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(blob)
    pages = []
    for n in range(len(pdf)):
        page = pdf[n]
        w, h = page.get_size()
        tp = page.get_textpage()
        count = tp.count_chars()
        text = tp.get_text_range() if count else ""
        boxes = []
        for i in range(min(count, len(text))):
            left, bottom, right, top = tp.get_charbox(i)
            boxes.append((left / w, 1 - top / h, right / w, 1 - bottom / h))
        pages.append(dict(text=text, boxes=boxes))
    return pages, len(pdf)


def _rects(boxes: list[tuple[float, float, float, float]]) -> list[list[float]]:
    """Character boxes joined into one rectangle per printed line (a QR payload may wrap), empty boxes skipped."""
    lines: list[list[float]] = []
    for x0, y0, x1, y1 in boxes:
        if x1 - x0 <= 0 or y1 - y0 <= 0:
            continue
        for r in lines:
            if not (y1 < r[1] or y0 > r[3]):   # overlaps this line vertically
                r[0], r[1], r[2], r[3] = min(r[0], x0), min(r[1], y0), max(r[2], x1), max(r[3], y1)
                break
        else:
            lines.append([x0, y0, x1, y1])
    return [[round(v, 5) for v in r] for r in lines]


def _pdf_spots(pages: list[dict], fields: dict) -> dict:
    out = {}
    for f in FIELDS:
        value = fields.get(f)
        found = []   # (label score, page, span) over all pages; the same rules as a text file across the document
        for n, p in enumerate(pages):
            norm = normalise(p["text"])
            for span in candidates(f, value, norm):
                if (score := _usable(f, norm, span)) is not None:
                    found.append((score, n, span))
        if not found:
            out[f] = {"reason": "not_found"}
            continue
        top = max(s for s, _, _ in found)
        best = [(n, span) for s, n, span in found if s == top]
        if len(best) != 1:
            out[f] = {"reason": "ambiguous"}
            continue
        n, (a, b) = best[0]
        rects = _rects(pages[n]["boxes"][a:b])
        out[f] = {"page": n + 1, "rects": rects} if rects else {"reason": "not_found"}
    return out


# the UBL view's fields; the portal puts a data-field anchor on each one it shows
_UBL = {"invoice_number": ("invoice_number",), "issue_date": ("issue_date",), "due_date": ("due_date",),
        "currency": ("currency",), "seller_name": ("seller", "name"), "seller_vat": ("seller", "vat"),
        "buyer_name": ("buyer", "name"), "buyer_vat": ("buyer", "vat"), "subtotal": ("subtotal",),
        "vat_amount": ("vat_amount",), "total": ("total",), "iban": ("iban",), "po_number": ("po_number",),
        "qr_payload": ("qr_payload",)}


def _xml_spots(view: dict) -> dict:
    out = {}
    for f, path in _UBL.items():
        v = view
        for k in path:
            v = (v or {}).get(k)
        out[f] = {"anchor": f} if v not in (None, "") else {"reason": "not_found"}
    return out


QR_IMAGE = "qr_image"   # the part of a check that is the QR code itself, as a picture on the page
QR_RULES = ("qr_match", "qr_present")


@lru_cache(maxsize=32)
def _qr_boxes(digest: str, content_type: str, blob: bytes) -> tuple:
    from . import qrscan
    try:
        return tuple(qrscan.boxes(blob, content_type))
    except Exception:  # noqa: BLE001 - an image or PDF that cannot be read has no code to point at
        return ()


def qr_spot(blob: bytes, content_type: str, payload: str | None) -> dict:
    """Where the QR code is drawn: {page, rects: [box]} from the file itself (see qrscan.boxes), or {reason}. With several
    codes in the file the one that holds this payload; with one, that one."""
    found = list(_qr_boxes(hashlib.sha1(blob).hexdigest(), content_type, blob))
    same = [f for f in found if payload and f["text"] == payload]
    one = same[0] if same else found[0] if len(found) == 1 else None
    return {"page": one["page"], "rects": [list(one["box"])]} if one else {"reason": "not_found"}


def check_parts(rule: dict, fields: dict, kind: str) -> list[str]:
    """What a check points at on the original, as parts: field names, and QR_IMAGE for the code as a picture. The QR checks
    point at the code and, for qr_match, at every printed value it disagrees with (so a wrong total shows the code and the
    printed total). In a text or XML invoice the code is the printed payload, so the part is the qr_payload field."""
    qr_part = "qr_payload" if kind in ("text", "xml") else QR_IMAGE
    if rule.get("type") == "qr_present":
        return [qr_part]
    if rule.get("type") == "qr_match":
        from .rules import qr_differences
        return [qr_part, *dict.fromkeys(f for f, _ in qr_differences(fields)[1])]
    if rule.get("type") == "date_order":
        params = rule.get("params") or {}
        return [f for f in (params.get("first") or "issue_date", params.get("second") or "due_date") if f in FIELDS]
    f = check_field(rule)
    return [f] if f else []


def locate(blob: bytes, content_type: str, fields: dict | None, rules: list[dict], ubl_view=None) -> dict:
    """One answer for a whole run, so the portal asks once when an invoice opens:
    {kind, pages, fields: {field: spot | {reason}},
     checks: {rule key: {field, targets: [{part, spot}], missing: [{part, reason}]}}}.
    A check's targets are the places on the original it can point at (only real places, never a guess); `missing` are the
    parts of it that could not be placed, with why. A check with no target has nothing to show."""
    fields = fields or {}
    pages = 0
    if content_type == "text/plain":
        text = blob.decode("utf-8-sig", errors="replace")
        kind, spots = "text", _text_spots(text, fields)
    elif content_type == "application/pdf":
        try:
            pdf_pages, pages = _pdf_pages(blob)
        except Exception:  # noqa: BLE001 - a PDF that cannot be opened has nothing to point at
            pdf_pages, pages = [], 0
        if any(p["text"].strip() for p in pdf_pages):
            kind, spots = "pdf", _pdf_spots(pdf_pages, fields)
        else:
            kind, spots = "pdf_no_text", {f: {"reason": "no_text"} for f in FIELDS}
    elif content_type == "application/xml":
        kind = "xml"
        try:
            spots = _xml_spots(ubl_view(blob) if ubl_view else {})
        except Exception:  # noqa: BLE001 - unreadable XML: the portal shows its source, nothing to point at
            spots = {f: {"reason": "not_found"} for f in FIELDS}
    else:
        kind, spots = "image", {f: {"reason": "image"} for f in FIELDS}
    checks = {}
    qr_here = None   # the code's place, looked for once and only if a check is about it
    for rule in rules:
        parts = check_parts(rule, fields, kind)
        if not parts:
            continue
        targets, missing = [], []
        for part in parts:
            if part == QR_IMAGE:
                if qr_here is None:
                    qr_here = qr_spot(blob, content_type, fields.get("qr_payload"))
                spot = qr_here
            else:
                spot = spots.get(part, {"reason": "not_found"})
            if "reason" in spot:
                missing.append(dict(part=part, reason=spot["reason"]))
            else:
                targets.append(dict(part=part, spot=spot))
        checks[rule["key"]] = dict(field=parts[0], targets=targets, missing=missing)
    return dict(kind=kind, pages=pages, fields=spots, checks=checks)


def render_page(blob: bytes, n: int, max_width: int = 1400) -> bytes:
    """Page n (1-based) of a PDF as a PNG at most max_width pixels wide. ValueError if there is no such page."""
    import io

    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(blob)
    if not 1 <= n <= len(pdf):
        raise ValueError("no such page")
    page = pdf[n - 1]
    w, _ = page.get_size()
    buf = io.BytesIO()
    page.render(scale=min(3.0, max_width / w)).to_pil().save(buf, "PNG")
    return buf.getvalue()
