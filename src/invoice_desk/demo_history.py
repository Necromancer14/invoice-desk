"""The demo's invoice history: made-up invoices spread over the last 90 days at a believable daily volume.

The 60-odd sample files are too few to fill 90 days, and reusing one would make it a duplicate of itself. So the history
is generated: plain-text invoices (English and Arabic) in the format the built-in reader already reads, each for a vendor
in the demo vendor master or for a made-up vendor that is not in it. Everything comes from one seeded generator, so the
same call gives the same invoices, dates and decisions every time.

Volume: 3 to 8 invoices on a working day (Sunday to Thursday), 1 to 3 on Friday and Saturday, with a gentle rise over the
90 days. The welcome set (real samples, last 7 days) counts towards those totals. The mix is what the rules make of each invoice: about half clear without a person, about a third go to review
and are approved by a person, and a few are rejected, by the rules or by a person.
"""
from __future__ import annotations

import csv
import random
from datetime import date, datetime, timedelta

from . import qr
from .evaluation import SAMPLES

BUYERS = [("Mawrid Foods", "موارد للأغذية"), ("Bayan Construction", "بيان للمقاولات"), ("Nakheel Hospitality", "نخيل للضيافة"),
          ("Rawabi Retail Group", "روابي لتجارة التجزئة"), ("Dunes Real Estate", "الكثبان للعقارات"), ("Safa Pharmacies", "صيدليات الصفا")]
ITEMS = [("Software license", "ترخيص برمجيات", (400, 1800)), ("Cleaning service", "خدمة نظافة", (120, 600)),
         ("Medical consumables", "مستلزمات طبية", (90, 700)), ("Vehicle rental", "تأجير مركبات", (250, 1100)),
         ("Catering package", "باقة تموين", (300, 1500)), ("Office supplies", "مستلزمات مكتبية", (40, 380)),
         ("Printing services", "خدمات طباعة", (60, 520)), ("Consulting hours", "ساعات استشارية", (350, 1400)),
         ("Training course", "دورة تدريبية", (500, 1700)), ("Engineering survey", "مسح هندسي", (700, 1800))]
# vendors that are not in the demo vendor master (so their invoices wait for a person)
STRANGERS = [("Marsa Shipping Agency", "وكالة المرسى للشحن"), ("Rimal Interiors", "رمال للديكور"), ("Al Noor Laundry Services", "النور لخدمات الغسيل"),
             ("Wadi Garden Landscaping", "وادي للتشجير"), ("Qimam IT Hardware", "قمم لأجهزة الحاسب"), ("Tihama Water Co.", "تهامة للمياه"),
             ("Sadeem Security", "سديم للأمن"), ("Bayt Al Hikma Books", "بيت الحكمة للكتب")]

# (kind, share of the history). What each one does under the default rules and the demo vendor master:
#   clean           approved automatically
#   high_value      total above 50,000: waits for a person, who approves
#   unknown_vendor  seller not in the vendor master: waits, approved
#   foreign         invoiced in USD: waits, approved
#   iban_changed    IBAN differs from the vendor master: waits; a person approves 3 in 5 and rejects the rest
#   qr_mismatch     QR total is not the printed total: waits; a person rejects 7 in 10
#   bad_vat, vat_rate, totals   rejected by the rules, no person involved
KINDS = [("clean", 54), ("high_value", 5), ("unknown_vendor", 14), ("foreign", 10), ("iban_changed", 5), ("qr_mismatch", 5),
         ("bad_vat", 2), ("vat_rate", 2), ("totals", 3)]
LABEL = {"high_value": "High value invoice", "unknown_vendor": "Vendor not in the vendor master", "foreign": "Foreign currency",
         "iban_changed": "IBAN differs from the vendor master", "qr_mismatch": "QR code disagrees with printed total"}
HUMAN = {"high_value", "unknown_vendor", "foreign", "iban_changed", "qr_mismatch"}
WEEKEND = (4, 5)  # Friday and Saturday (Monday is 0)


def _ar(s: str) -> str:
    return s.translate(str.maketrans("0123456789,.", "٠١٢٣٤٥٦٧٨٩٬٫"))


def _iban(rng: random.Random) -> str:
    """A Saudi IBAN with correct check digits (the length is 24: SA, 2 check digits, 2 for the bank, 18 for the account)."""
    bban = rng.choice(["10", "15", "20", "45", "55", "60", "65", "80"]) + f"{rng.randint(0, 10**18 - 1):018d}"
    return f"SA{98 - int(bban + '281000') % 97:02d}{bban}"


def _vat(rng: random.Random) -> str:
    return "3" + f"{rng.randint(0, 10**13 - 1):013d}" + "3"


def vendors(root=SAMPLES) -> list[dict]:
    """The approved vendors of the demo vendor master, as written in data/samples/vendors.csv."""
    with (root / "vendors.csv").open(encoding="utf-8", newline="") as f:
        return [r for r in csv.DictReader(f) if r["status"] == "approved"]


def counts_for(end: date, days: int, rng: random.Random, taken: dict[int, int] | None = None) -> dict[int, int]:
    """{days back from `end`: history invoices that day}. A day's total is 3 to 8 on a working day (a slowly rising level),
    1 to 2 on Friday and 1 to 3 on Saturday, so no day is empty. `taken`: invoices of that day that come from elsewhere
    (the welcome set); the history makes up the rest, so the days they fall on are not taller than the others."""
    taken = taken or {}
    out = {}
    for back in range(days - 1, -1, -1):
        d = end - timedelta(days=back)
        level = 3.5 + 2.0 * (days - 1 - back) / max(1, days - 1)
        if d.weekday() == 4:
            total = rng.choice([1, 1, 2])
        elif d.weekday() == 5:
            total = rng.choice([1, 2, 2, 3])
        else:
            total = max(3, min(8, round(level + rng.gauss(0, 1.1))))
        out[back] = max(0, total - taken.get(back, 0))
    return out


def _wait(rng: random.Random) -> int:
    """Minutes an invoice waits for a person: 6 in 10 are decided within 8 hours, 3 in 10 the next morning or so, 1 in 10 takes
    days. So some are always waiting overnight, and the queue was not empty at the start of the last 7 and 30 days (the
    Waiting tile has an earlier figure to compare with)."""
    r, a, b, c = rng.random(), rng.randint(20, 8 * 60), rng.randint(8 * 60, 26 * 60), rng.randint(26 * 60, 100 * 60)
    return a if r < 0.6 else b if r < 0.9 else c


def _lines(rng: random.Random, big: bool) -> list[dict]:
    if big:
        d_en, d_ar, _ = rng.choice(ITEMS)
        qty, unit = rng.randint(5, 8), round(rng.uniform(9500, 14000), 2)
        return [dict(en=d_en, ar=d_ar, qty=qty, unit=unit, total=round(qty * unit, 2))]
    out = []
    for _ in range(rng.randint(1, 3)):
        d_en, d_ar, (lo, hi) = rng.choice(ITEMS)
        qty, unit = rng.randint(1, 10), round(rng.uniform(lo, hi), 2)
        out.append(dict(en=d_en, ar=d_ar, qty=qty, unit=unit, total=round(qty * unit, 2)))
    while sum(x["total"] for x in out) * 1.15 > 45000:   # a clean invoice stays under the 50,000 limit
        top = max(out, key=lambda x: x["total"])
        top["qty"] = max(1, top["qty"] // 2)
        top["total"] = round(top["qty"] * top["unit"], 2)
        if top["qty"] == 1 and sum(x["total"] for x in out) * 1.15 > 45000:
            top["unit"] = round(top["unit"] / 2, 2)
            top["total"] = round(top["qty"] * top["unit"], 2)
    return out


def invoice(rng: random.Random, kind: str, vendor: dict, number: str, issue: date, arabic: bool) -> str:
    """The text of one invoice. `vendor`: name_en, name_ar, vat_number, iban."""
    return render(draft(rng, kind, vendor, number, arabic), issue)


def draft(rng: random.Random, kind: str, vendor: dict, number: str, arabic: bool) -> dict:
    """Every random choice behind one invoice, as plain JSON, without its dates. render(draft, issue) writes the text for
    any issue date, so the demo snapshot can move an invoice to another day and get exactly what the generator would have
    written for that day."""
    lines = _lines(rng, kind == "high_value")
    sub = round(sum(x["total"] for x in lines), 2)
    vat = round(sub * 0.15, 2)
    total = round(sub + vat, 2)
    vat_no, cur, printed_iban = vendor["vat_number"], "USD" if kind == "foreign" else "SAR", None
    if kind == "bad_vat":
        vat_no = rng.choice(["4" + vat_no[1:], vat_no[:-1], "3" + vat_no[1:-1] + "7"])
    elif kind == "vat_rate":
        vat = round(sub * rng.choice([0.05, 0.10, 0.12]), 2)
        total = round(sub + vat, 2)
    elif kind == "totals":
        total = round(total + rng.choice([-120.0, 85.5, 300.0, -42.25]), 2)
    if kind == "iban_changed":
        printed_iban = _iban(rng)
    elif kind != "unknown_vendor" and rng.random() < 0.5:
        printed_iban = vendor["iban"]
    seller = vendor["name_ar"] if arabic else vendor["name_en"]
    buyer_en, buyer_ar = rng.choice(BUYERS)
    buyer_vat = _vat(rng) if rng.random() < 0.6 else None
    q_total = total + 250.0 if kind == "qr_mismatch" else total
    return dict(number=number, arabic=arabic, lines=lines, sub=sub, vat=vat, total=total, vat_no=vat_no, cur=cur,
                iban=printed_iban, seller=seller, buyer_en=buyer_en, buyer_ar=buyer_ar, buyer_vat=buyer_vat, q_total=q_total,
                arabic_digits=bool(arabic and rng.random() < 0.5))


def render(d: dict, issue: date) -> str:
    """The text of the invoice a draft describes, issued on `issue` and due 30 days later."""
    number, arabic, lines, sub, vat, total = d["number"], d["arabic"], d["lines"], d["sub"], d["vat"], d["total"]
    vat_no, cur, printed_iban, seller = d["vat_no"], d["cur"], d["iban"], d["seller"]
    buyer_en, buyer_ar, buyer_vat = d["buyer_en"], d["buyer_ar"], d["buyer_vat"]
    due = issue + timedelta(days=30)
    payload = qr.encode(seller, vat_no, f"{issue.isoformat()}T09:30:00Z", d["q_total"], vat)
    if arabic:
        n = _ar if d["arabic_digits"] else (lambda s: s)
        dmy = lambda d: n(f"{d.day:02d}/{d.month:02d}/{d.year}")  # noqa: E731
        money = lambda x: n(f"{x:,.2f}")  # noqa: E731
        cur_ar = "ر.س" if cur == "SAR" else cur
        out = ["فاتورة ضريبية", f"رقم الفاتورة: {number}", f"تاريخ الإصدار: {dmy(issue)}", f"تاريخ الاستحقاق: {dmy(due)}",
               f"البائع: {seller}", f"الرقم الضريبي للبائع: {n(vat_no)}", f"المشتري: {buyer_ar}"]
        if buyer_vat:
            out.append(f"الرقم الضريبي للمشتري: {n(buyer_vat)}")
        if printed_iban:
            out.append(f"رقم الآيبان: {printed_iban}")
        out += [f"العملة: {cur_ar}", "", "البيان  الكمية  سعر الوحدة  الإجمالي"]
        out += [f"{i}. {x['ar']}  {n(str(x['qty']))}  {money(x['unit'])}  {money(x['total'])}" for i, x in enumerate(lines, 1)]
        out += ["", f"المجموع الفرعي: {money(sub)} {cur_ar}", f"ضريبة القيمة المضافة (15%): {money(vat)} {cur_ar}",
                f"الإجمالي شامل الضريبة: {money(total)} {cur_ar}", f"QR: {payload}"]
    else:
        money = lambda x: f"{x:,.2f}"  # noqa: E731
        out = ["TAX INVOICE", f"Invoice No: {number}", f"Issue Date: {issue.isoformat()}", f"Due Date: {due.isoformat()}",
               f"Seller: {seller}", f"Seller VAT No: {vat_no}", f"Buyer: {buyer_en}"]
        if buyer_vat:
            out.append(f"Buyer VAT No: {buyer_vat}")
        if printed_iban:
            out.append("IBAN: " + " ".join(printed_iban[i:i + 4] for i in range(0, len(printed_iban), 4)))
        out += [f"Currency: {cur}", "", "Description   Qty   Unit price   Total"]
        out += [f"{i}. {x['en']}   {x['qty']}   {money(x['unit'])}   {money(x['total'])}" for i, x in enumerate(lines, 1)]
        out += ["", f"Subtotal: {money(sub)} {cur}", f"VAT (15%): {money(vat)} {cur}", f"Total (including VAT): {money(total)} {cur}",
                f"QR: {payload}"]
    return "\n".join(out) + "\n"


def history(end: datetime, rng: random.Random, days: int, at, taken: dict[int, int] | None = None, root=SAMPLES) -> list[dict]:
    """The history items for the `days` days ending at `end` (oldest first): file, blob, kind, at, and the decision a demo
    reviewer takes if the invoice lands in review. `at(days_back)` gives the moment an invoice of that day arrives.
    `taken`: see counts_for."""
    known = vendors(root)
    vrng = random.Random(20261108)   # the made-up vendors' tax numbers do not move when anything else does
    strangers = [dict(name_en=en, name_ar=ar, vat_number=_vat(vrng), iban="") for en, ar in STRANGERS]
    seq: dict[str, int] = {}
    reviewers = ("noura", "faisal")
    kinds, weights = [k for k, _ in KINDS], [w for _, w in KINDS]
    out: list[dict] = []
    for back, count in counts_for(end.date(), days, rng, taken).items():
        issue = end.date() - timedelta(days=back)
        for _ in range(count):
            kind = rng.choices(kinds, weights)[0]
            vendor = rng.choice(strangers if kind == "unknown_vendor" else known)
            prefix = "".join(w[0] for w in vendor["name_en"].split()[:3]).upper()
            seq[prefix] = seq.get(prefix, 2000) + 1
            number = f"{prefix}-{issue.year}-{seq[prefix]:04d}"
            arabic = rng.random() < 0.25
            n = len(out)
            if kind == "iban_changed":
                approve = rng.random() < 0.6
            elif kind == "qr_mismatch":
                approve = rng.random() < 0.3
            else:
                approve = True
            dr = draft(rng, kind, vendor, number, arabic)
            out.append(dict(
                file=f"{number}.txt", blob=render(dr, issue).encode("utf-8"), draft=dr, issue=issue.isoformat(), kind=kind, at=at(back),
                decide=dict(decision="approve" if approve else "reject", actor=reviewers[n % 2],
                            note="" if approve else f"Rejected: {LABEL.get(kind, kind)}",
                            unreadable_note="Rejected: could not be read. Asked the vendor for a clearer copy.",
                            after=timedelta(minutes=_wait(rng)))))
    # whatever the dates fall on, something is waiting for a person when the 7-day and the 30-day windows begin: the last
    # invoice that needs a person on the day before each window is decided the next morning, at 09:00 in Riyadh
    for window in (7, 30):
        start = end + timedelta(days=-(window - 1))
        for back in range(window, window + 3):
            need = [p for p in out if p["kind"] in HUMAN and (end.date() - p["at"].date()).days == back]
            if need:
                last = max(need, key=lambda p: p["at"])
                last["decide"]["after"] = max(last["decide"]["after"], start + timedelta(hours=6) - last["at"])
                break
    return out
