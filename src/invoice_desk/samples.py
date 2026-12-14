from __future__ import annotations

import random
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import demo_history
from .evaluation import SAMPLES, load_answers

LABELS = {"clean": "Clean invoice", "prompt_injection": "Hidden instruction inside the invoice", "bad_vat": "Malformed seller VAT number",
          "vat_rate": "Wrong VAT rate", "totals": "Totals do not add up", "future_date": "Issue date in the future",
          "duplicate": "Duplicate of an earlier invoice", "qr_mismatch": "QR code disagrees with printed total",
          "non_sar": "Foreign currency", "over_limit": "High value invoice", "missing_vat": "Seller VAT number missing",
          "due_before_issue": "Due date before issue date",
          # checks against ZATCA e-invoicing fields
          "vat_digits_spaced": "VAT number in Arabic digits, grouped with spaces",
          "arabic_decimals": "Arabic-Indic digits and decimal separators",
          "zero_rated": "Zero-rated line, VAT on the rest only",
          "exempt": "Exempt line, VAT on the rest only",
          "zero_rated_wrong": "VAT charged on a zero-rated line",
          "hijri_date": "Hijri issue date",
          "hijri_future": "Hijri issue date in the future",
          "qr_missing": "No QR code on the invoice",
          "simplified": "Simplified tax invoice",
          # vendor master and purchase orders
          "vendor_ok": "Known vendor, IBAN and PO agree", "vendor_fuzzy": "Vendor name written differently",
          "iban_changed": "IBAN differs from the vendor master", "blocked_vendor": "Blocked vendor",
          "unknown_vendor": "Vendor not in the vendor master", "vendor_vat_mismatch": "VAT number differs from the vendor master",
          "po_over": "Invoice above its purchase order"}


# The welcome set for a first visit: samples the built-in reader reads as the answer key expects, so the dashboard shows
# 11 approved, 6 sent to review and 3 rejected across text, PDF and XML, English and Arabic. No duplicates, no images.
DEMO_SET = ["inv-003.txt", "inv-004.pdf", "inv-016.pdf", "inv-017.pdf", "inv-022.pdf", "inv-035.pdf", "inv-061.txt", "inv-062.txt",
            "inv-063.txt", "inv-064.txt", "inv-067.txt", "inv-071.pdf", "inv-074.xml", "inv-091.pdf", "inv-092.pdf", "inv-078.xml",
            "inv-081.xml", "inv-082.txt", "inv-090.pdf", "inv-089.txt"]


# Made-up reviewers who decide the history invoices that went to review.
DEMO_REVIEWERS = ("noura", "faisal")
HISTORY_DAYS = 90  # the demo's history reaches back this many days, so 7 and 30 days both have a period before them


def demo_plan(end: datetime, now: datetime, history: bool = True, seed: int = 7, root: Path = SAMPLES,
              days: int = HISTORY_DAYS) -> list[dict]:
    """The demo load in date order: a generated history of 3 to 8 invoices a working day over the 90 days ending at `end`
    (see demo_history.py; each item carries its own `blob`), and the welcome set of real samples over the last 7 days with
    the invoices that go to review in the last 2. Each item: file, at (UTC), and for history a decision a demo reviewer
    takes if the invoice lands in review (an invoice the reader could not read is never approved).
    Nothing is later than `now`."""
    rng = random.Random(seed)
    answers = {i["file"]: i for i in load_answers(root)["invoices"]}
    midnight = datetime.combine(end.date(), datetime.min.time(), tzinfo=timezone.utc)

    def at(days_back: int) -> datetime:
        # working hours in Riyadh, 08:00 to 17:00 (05:00 to 14:00 UTC)
        t = midnight - timedelta(days=days_back) + timedelta(hours=5, minutes=rng.randint(0, 9 * 60))
        return min(t, now - timedelta(minutes=rng.randint(5, 90)))

    # the welcome set, evenly: the six that wait for a person on the last two days, the rest across the last seven. They
    # count towards each day's total, so those days are not taller than the days around them.
    waiting = [n for n in DEMO_SET if answers[n]["expected_status"] == "needs_review"]
    rest = [n for n in DEMO_SET if n not in waiting]
    welcome = {**{n: i % 2 for i, n in enumerate(waiting)}, **{n: i % 7 for i, n in enumerate(rest)}}
    plan: list[dict] = []
    if history:
        # day 89 before today is the first day of a 90-day window that ends today
        plan += demo_history.history(end, rng, days, at, Counter(welcome.values()), root)
    for name in DEMO_SET:
        plan.append(dict(file=name, at=at(welcome[name]), decide=None))
    plan.sort(key=lambda p: p["at"])
    return plan


def list_samples(root: Path = SAMPLES) -> list[dict]:
    out = []
    for it in load_answers(root)["invoices"]:
        out.append(dict(id=it["id"], file=it["file"], format=it["format"], lang=it["lang"], scenario=it["scenario"],
                        label=LABELS.get(it["scenario"], it["scenario"]), vision_only=it["vision_only"]))
    return out


def sample_bytes(file: str, root: Path = SAMPLES) -> bytes:
    p = (root / file).resolve()
    if root.resolve() not in p.parents or not p.is_file():
        raise FileNotFoundError(file)
    return p.read_bytes()
