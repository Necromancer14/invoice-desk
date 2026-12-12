"""Where a field's value is printed on the original (locate.py), and the two endpoints that serve it."""
import io
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from invoice_desk import locate as L
from invoice_desk import ubl
from invoice_desk.api import create_app
from invoice_desk.desk import Desk
from conftest import GOOD, TODAY

SAMPLES = Path(__file__).resolve().parents[1] / "data" / "samples"


def span_text(text, spot):
    return text[spot["start"]:spot["end"]]


def test_label_wins_over_a_line_item_with_the_same_amount():
    # 1,000.00 is printed twice: as the line total and after "Subtotal:"
    got = L.pick("subtotal", 1000.0, GOOD)
    assert GOOD[got[0]:got[1]] == "1,000.00"
    assert GOOD[:got[0]].rsplit("\n", 1)[1] == "Subtotal: "


def test_longest_label_wins_and_a_rate_may_stand_between():
    vat = L.pick("vat_amount", 150, GOOD)
    total = L.pick("total", 1150, GOOD)
    assert GOOD[vat[0]:vat[1]] == "150.00" and GOOD[total[0]:total[1]] == "1,150.00"
    assert GOOD[:total[0]].endswith("Total (including VAT): ")


def test_unlabelled_value_needs_exactly_one_occurrence():
    assert L.pick("subtotal", 7.5, "a 7.50\nb 3.00") != "ambiguous"
    assert L.pick("subtotal", 7.5, "a 7.50\nb 7.50") == "ambiguous"
    assert L.pick("subtotal", 7.5, "a 17.50") == "not_found"
    assert L.pick("total", 9, "Total: 9.00\nTotal: 9.00") == "ambiguous"


def test_amounts_match_whole_numbers_only():
    # 150 must not be found inside 1,150.00 or 150.5
    assert L.pick("vat_amount", 150, "x 1,150.00 y 150.5") == "not_found"


def test_dates_match_in_either_order():
    text = "Issue date: 05/11/2026\nDue date: 2026-12-05"
    a, b = L.pick("issue_date", "2026-11-05", text)
    c, d = L.pick("due_date", "2026-12-05", text)
    assert text[a:b] == "05/11/2026" and text[c:d] == "2026-12-05"


def test_arabic_digits_and_labels():
    text = "المجموع الفرعي: ١٬٠٠٠٫٠٠ ر.س\nالإجمالي شامل الضريبة: ١٬١٥٠٫٠٠"
    a, b = L.pick("subtotal", 1000, text)
    c, d = L.pick("total", 1150, text)
    assert text[a:b] == "١٬٠٠٠٫٠٠" and text[c:d] == "١٬١٥٠٫٠٠"


def test_arabic_sample_offsets():
    text = (SAMPLES / "inv-013.txt").read_text(encoding="utf-8")
    fields = {"invoice_number": "HCS-2026-0113", "issue_date": "2026-09-16", "total": 41775.38, "subtotal": 36326.42,
              "seller_vat": "377695923130983", "seller_name": "حجاز لخدمات التموين"}
    spots = L.locate(text.encode(), "text/plain", fields, [])["fields"]
    assert span_text(text, spots["total"]) == "41,775.38"
    assert span_text(text, spots["subtotal"]) == "36,326.42"
    assert span_text(text, spots["issue_date"]) == "16/09/2026"
    assert span_text(text, spots["seller_name"]) == "حجاز لخدمات التموين"
    assert spots["iban"] == {"reason": "not_found"}


def test_iban_printed_in_groups():
    text = (SAMPLES / "inv-083.txt").read_text(encoding="utf-8")
    spot = L.locate(text.encode(), "text/plain", {"iban": "SA0905368539564214527756"}, [])["fields"]["iban"]
    assert span_text(text, spot) == "SA09 0536 8539 5642 1452 7756"


def test_offsets_are_utf16():
    text = "\U0001F4C4 Invoice No: A-1\nTotal: 5.00"
    spot = L.locate(text.encode(), "text/plain", {"invoice_number": "A-1", "total": 5}, [])["fields"]
    # the emoji counts as two units in the browser
    assert spot["invoice_number"] == {"start": text.index("A-1") + 1, "end": text.index("A-1") + 4}
    assert L.utf16(text, 3) == 4


def test_checks_map_to_fields():
    rules = [{"key": "t", "type": "totals"}, {"key": "lim", "type": "amount_limit", "params": {"field": "subtotal"}},
             {"key": "lim2", "type": "amount_limit", "params": {}}, {"key": "req", "type": "required"},
             {"key": "due", "type": "date_order", "params": {"first": "issue_date", "second": "due_date"}},
             {"key": "iban", "type": "vendor_iban"}, {"key": "bad", "type": "regex", "params": {"field": "nope"}}]
    checks = L.locate(GOOD.encode(), "text/plain", {}, rules)["checks"]
    assert checks == {"t": "total", "lim": "subtotal", "lim2": "total", "due": "due_date", "iban": "iban"}


def test_pdf_with_text_gives_boxes_on_the_page():
    blob = (SAMPLES / "inv-090.pdf").read_bytes()
    from invoice_desk.extractors import RuleBasedExtractor
    fields = RuleBasedExtractor().extract(blob, "application/pdf", "inv-090.pdf").fields
    out = L.locate(blob, "application/pdf", fields, [])
    assert out["kind"] == "pdf" and out["pages"] >= 1
    spot = out["fields"]["total"]
    assert spot["page"] == 1 and spot["rects"]
    for x0, y0, x1, y1 in spot["rects"]:
        assert 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1
    # the invoice number sits above the total on the page
    assert out["fields"]["invoice_number"]["rects"][0][1] < spot["rects"][0][1]


def blank_pdf():
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument.new()
    pdf.new_page(595, 842)
    buf = io.BytesIO()
    pdf.save(buf)
    return buf.getvalue()


def test_pdf_without_text_and_images_are_never_guessed():
    out = L.locate(blank_pdf(), "application/pdf", {"total": 5}, [])
    assert out["kind"] == "pdf_no_text" and out["pages"] == 1
    assert set(s["reason"] for s in out["fields"].values()) == {"no_text"}
    img = L.locate(b"\x89PNG", "image/png", {"total": 5}, [])
    assert img["kind"] == "image" and set(s["reason"] for s in img["fields"].values()) == {"image"}
    broken = L.locate(b"%PDF-broken", "application/pdf", {"total": 5}, [])
    assert broken["kind"] == "pdf_no_text"


def test_xml_points_at_the_view_anchor():
    blob = (SAMPLES / "inv-084.xml").read_bytes()
    out = L.locate(blob, "application/xml", {}, [], ubl.view)
    assert out["kind"] == "xml"
    assert out["fields"]["total"] == {"anchor": "total"} and out["fields"]["seller_vat"] == {"anchor": "seller_vat"}
    bad = L.locate(b"<x/>", "application/xml", {}, [], ubl.view)
    assert set(s.get("reason") for s in bad["fields"].values()) == {"not_found"}


def test_render_page():
    png = L.render_page(blank_pdf(), 1, max_width=300)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    with pytest.raises(ValueError):
        L.render_page(blank_pdf(), 2)


def test_desk_locate_uses_corrected_fields_and_the_checked_rules(desk):
    rid = desk.submit("a.txt", GOOD.encode(), "text/plain", "t")
    out = desk.locate(rid)
    assert out["kind"] == "text" and span_text(GOOD, out["fields"]["total"]) == "1,150.00"
    assert out["checks"]  # the default rules point at fields
    assert all(f in L.FIELDS for f in out["checks"].values())


WEB = Path(__file__).resolve().parents[1] / "web" / "src"


def test_portal_explains_every_reason_and_draws_only_real_spots():
    panel = (WEB / "views" / "ReviewPanel.tsx").read_text(encoding="utf-8")
    block = panel.split("const NOT_LOCATED", 1)[1].split("};", 1)[0]
    import inspect
    reasons = set(re.findall(r'"reason": "(\w+)"|reason": "(\w+)"', inspect.getsource(L)))
    reasons = {a or b for a, b in reasons} | {"not_found", "ambiguous"}
    for r in reasons:
        assert re.search(rf"\b{r}:", block), f"no message for reason {r}"
    doc = (WEB / "views" / "RunDetail.tsx").read_text(encoding="utf-8")
    # a ring is drawn only from a spot that has offsets, boxes or an anchor
    assert '"start" in spot' in doc and '"rects" in spot' in doc and '"anchor" in spot' in doc


def test_endpoints(auth):
    c = TestClient(create_app(Desk(":memory:", today=TODAY, sync=True), auth, rate_limit=1000))
    h = {"Authorization": "Bearer " + c.post("/api/auth/demo", json={"role": "viewer"}).json()["token"]}
    r = {"Authorization": "Bearer " + c.post("/api/auth/demo", json={"role": "reviewer"}).json()["token"]}
    tid = c.post("/api/runs", files={"files": ("a.txt", GOOD, "text/plain")}, headers=r).json()["ids"][0]
    pid = c.post("/api/runs", files={"files": ("b.pdf", blank_pdf(), "application/pdf")}, headers=r).json()["ids"][0]
    assert c.get(f"/api/runs/{tid}/locate").status_code == 401
    got = c.get(f"/api/runs/{tid}/locate", headers=h).json()
    assert got["kind"] == "text" and "start" in got["fields"]["total"]
    assert c.get("/api/runs/999/locate", headers=h).status_code == 404
    page = c.get(f"/api/runs/{pid}/pages/1", headers=h)
    assert page.status_code == 200 and page.headers["content-type"] == "image/png"
    assert c.get(f"/api/runs/{pid}/pages/2", headers=h).status_code == 404
    assert c.get(f"/api/runs/{tid}/pages/1", headers=h).status_code == 404
