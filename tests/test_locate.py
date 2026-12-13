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
    # a check is listed when it is about something on the document; the rest (required fields, an unknown field) are not
    assert {k: [p["part"] for p in v["targets"]] + [p["part"] for p in v["missing"]] for k, v in checks.items()} == {
        "t": ["total"], "lim": ["subtotal"], "lim2": ["total"], "due": ["issue_date", "due_date"], "iban": ["iban"]}
    assert {k: v["field"] for k, v in checks.items()} == {"t": "total", "lim": "subtotal", "lim2": "total", "due": "issue_date", "iban": "iban"}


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
    assert all(c["field"] in L.FIELDS or c["field"] == L.QR_IMAGE for c in out["checks"].values())
    assert span_text(GOOD, out["checks"]["totals"]["targets"][0]["spot"]) == "1,150.00"


# ---- amounts are matched by value, not by how they are written ---------------------------------------------------------
@pytest.mark.parametrize("printed", [
    "12,420.66", "12420.66", "12 420.66", "12 420.66", "12 420.66", "12.420,66", "12,420.660", "12420.6600",
    "SAR12,420.66", "12,420.66SAR", "12,420.66 SAR", "SAR 12,420.66", "USD12420.66", "$12,420.66", "12,420.66.",
    "١٢٬٤٢٠٫٦٦", "١٢٤٢٠٫٦٦", "١٢٬٤٢٠٫٦٦ر.س", "١٢٬٤٢٠٫٦٦ ر.س", "۱۲٬۴۲۰٫۶۶",
])
def test_a_total_is_found_however_the_amount_is_written(printed):
    text = f"Invoice No: A-1\nSubtotal: 10,800.57 SAR\nTotal (including VAT): {printed}\n"
    got = L.pick("total", 12420.66, text)
    assert not isinstance(got, str), (printed, got)
    assert L._num(L.normalise(text[got[0]:got[1]])) == pytest.approx(12420.66)       # the number itself, not the currency text
    assert text[:got[0]].rsplit("\n", 1)[-1].startswith("Total (including VAT)")     # on the Total line, not the Subtotal line


def test_whole_amounts_and_look_alikes():
    assert L.pick("total", 1150, "Total: 1,150") != "not_found"                  # grouped, no decimals
    assert L.pick("total", 1150, "Total: 1150") != "not_found"                   # a bare whole number, but labelled
    assert L.pick("total", 1150, "Qty 1150 pcs") == "not_found"                  # a bare number with no label is not an amount
    assert L.pick("total", 1.0, "Invoice No: ACM-2026-0001\nTotal: 1.00") != "not_found"
    text = "Invoice No: ACM-2026-0001\nIssue date: 2026-11-05\nTotal: 2,026.00"      # 2026 is in the id and the date too
    a, b = L.pick("total", 2026, text)
    assert text[a:b] == "2,026.00"
    assert L.pick("total", 12420.66, "Total: 12,420.67") == "not_found"          # a cent out is a different amount
    assert L.pick("total", 15, "VAT (15%): 22.50") == "not_found"                # a rate is not an amount
    assert L.pick("total", -150, "Total: -150.00") != "not_found" and L.pick("total", 150, "Total: -150.00") == "not_found"


def test_a_plain_space_groups_thousands_only_when_nothing_else_matches():
    # "12 432.91" in a table row is a quantity and a price: looking for 432.91 finds the price, not a made-up 12,432.91
    text = "Cleaning service 12 432.91 5,194.92\nTotal: 432.91"
    got = L.pick("total", 432.91, text)
    assert text[got[0]:got[1]] == "432.91" and text[:got[0]].endswith("Total: ")
    # a total really printed as "12 420.66" is found, because no other reading of the text gives that amount
    spaced = "Total (including VAT): 12 420.66 SAR"
    got = L.pick("total", 12420.66, spaced)
    assert spaced[got[0]:got[1]] == "12 420.66"


def test_the_line_that_says_total_wins_over_an_earlier_equal_amount():
    text = "Line 1   2   500.00   1,000.00\nSubtotal: 1,000.00\nVAT (0%): 0.00\nTotal (including VAT): 1,000.00\n"
    got = L.pick("total", 1000, text)
    assert text[:got[0]].endswith("Total (including VAT): ")
    sub = L.pick("subtotal", 1000, text)
    assert text[:sub[0]].endswith("Subtotal: ")


def test_every_field_a_check_can_show_is_found_in_a_pdf_text_layer():
    """The audit: totals, subtotal, VAT, VAT number, dates, invoice number, IBAN and PO number, each with a check that offers
    Show on invoice, found on a real PDF page (inv-090 has all but the IBAN and PO)."""
    blob = (SAMPLES / "inv-090.pdf").read_bytes()
    from invoice_desk.extractors import RuleBasedExtractor
    fields = RuleBasedExtractor().extract(blob, "application/pdf", "inv-090.pdf").fields
    spots = L.locate(blob, "application/pdf", fields, [])["fields"]
    for f in ("invoice_number", "issue_date", "due_date", "seller_name", "seller_vat", "subtotal", "vat_amount", "total"):
        assert "rects" in spots[f], (f, spots[f])
    # the same fields with an IBAN and a PO number added to the text layer's values: found when printed, honest when not
    out = L.locate(blob, "application/pdf", {**fields, "iban": "SA0905368539564214527756", "po_number": "PO-1"}, [])["fields"]
    assert out["iban"] == {"reason": "not_found"} and out["po_number"] == {"reason": "not_found"}


# ---- the QR code as a picture ------------------------------------------------------------------------------------------
def qr_png(canvas=(800, 600), at=(120, 80), box=6, border=4, payload="ARdIZWpheiBDYXRlcmluZyBTZXJ2aWNlcw=="):
    """A white page with a QR code pasted at a known place. Returns (PNG bytes, the code's own edge in pixels)."""
    import qrcode
    from PIL import Image
    code = qrcode.make(payload, box_size=box, border=border).get_image().convert("RGB")
    page = Image.new("RGB", canvas, "white")
    page.paste(code, at)
    buf = io.BytesIO()
    page.save(buf, "PNG")
    inner = (at[0] + border * box, at[1] + border * box, at[0] + code.width - border * box, at[1] + code.height - border * box)
    return buf.getvalue(), inner


def test_the_qr_reader_reports_where_the_code_is_in_an_image():
    from invoice_desk import qrscan
    png, inner = qr_png()
    found = qrscan.boxes(png, "image/png")
    assert len(found) == 1 and found[0]["page"] == 1 and found[0]["text"] == "ARdIZWpheiBDYXRlcmluZyBTZXJ2aWNlcw=="
    x0, y0, x1, y1 = found[0]["box"]
    for got, want, size in ((x0, inner[0], 800), (y0, inner[1], 600), (x1, inner[2], 800), (y1, inner[3], 600)):
        assert abs(got * size - want) <= 6, (got * size, want)        # within one module of the code's real edge
    assert qrscan.read_image_box is not None and qrscan.find_in_file(png, "image/png") == found[0]["text"]
    assert qrscan.boxes(b"not an image", "text/plain") == []


def test_a_photo_gets_the_qr_box_and_says_the_printed_value_is_not_on_it():
    png, _ = qr_png()
    fields = {"qr_payload": "ARdIZWpheiBDYXRlcmluZyBTZXJ2aWNlcw==", "total": 12420.66}
    rules = [{"key": "qr-agrees", "type": "qr_match", "params": {}}, {"key": "qr-present", "type": "qr_present"}, {"key": "t", "type": "totals"}]
    out = L.locate(png, "image/png", fields, rules)
    assert out["kind"] == "image"
    present = out["checks"]["qr-present"]
    assert [t["part"] for t in present["targets"]] == [L.QR_IMAGE] and present["targets"][0]["spot"]["page"] == 1
    # the totals check has nothing on a photo: no target, and the reason
    assert out["checks"]["t"]["targets"] == [] and out["checks"]["t"]["missing"] == [{"part": "total", "reason": "image"}]


def test_a_pdf_gets_the_qr_picture_where_the_pdf_draws_it():
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw
    blob = (SAMPLES / "inv-092.pdf").read_bytes()
    page = pdfium.PdfDocument(blob)[0]
    w, h = page.get_size()
    (picture,) = list(page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE]))
    left, bottom, right, top = picture.get_bounds()
    spot = L.qr_spot(blob, "application/pdf", None)
    (x0, y0, x1, y1), = spot["rects"]
    assert spot["page"] == 1
    assert (x0, y0, x1, y1) == pytest.approx((left / w, 1 - top / h, right / w, 1 - bottom / h), abs=1e-4)
    assert 0 < x0 < x1 < 0.5 and 0.5 < y0 < y1 < 1     # the code sits at the lower left of this invoice


def test_a_qr_inside_a_bigger_picture_is_placed_inside_that_picture():
    """A scan: the whole page is one picture and the code is a part of it. The box is the code's own place on the page."""
    from PIL import Image
    png, inner = qr_png()
    pdf = io.BytesIO()
    Image.open(io.BytesIO(png)).save(pdf, "PDF", resolution=72.0)     # one page the size of the picture, the picture on all of it
    spot = L.qr_spot(pdf.getvalue(), "application/pdf", "ARdIZWpheiBDYXRlcmluZyBTZXJ2aWNlcw==")
    (x0, y0, x1, y1), = spot["rects"]
    for got, want, size in ((x0, inner[0], 800), (y0, inner[1], 600), (x1, inner[2], 800), (y1, inner[3], 600)):
        assert abs(got * size - want) <= 8, (got * size, want)


def test_no_code_no_box_and_the_part_is_reported_missing():
    out = L.locate(blank_pdf(), "application/pdf", {"qr_payload": "x", "total": 5}, [{"key": "q", "type": "qr_present"}])
    assert out["checks"]["q"]["targets"] == [] and out["checks"]["q"]["missing"] == [{"part": L.QR_IMAGE, "reason": "not_found"}]


def test_inv_092_end_to_end_the_qr_check_shows_the_code_and_the_printed_total(auth):
    """Hejaz Catering Services: "QR code agrees with printed values" fails (QR total 12670.66, printed 12420.66). Both Show on
    invoice buttons used to say "Not found on the invoice": the check was about the QR payload, which a PDF does not print."""
    d = Desk(":memory:", today=TODAY, sync=True, seed_vendors=True)
    c = TestClient(create_app(d, auth, rate_limit=1000))
    r = {"Authorization": "Bearer " + c.post("/api/auth/demo", json={"role": "reviewer"}).json()["token"]}
    blob = (SAMPLES / "inv-092.pdf").read_bytes()
    rid = c.post("/api/runs", files={"files": ("inv-092.pdf", blob, "application/pdf")}, headers=r).json()["ids"][0]
    run = c.get(f"/api/runs/{rid}", headers=r).json()
    qr = next(x for x in run["results"] if x["type"] == "qr_match")
    assert qr["status"] == "fail" and "12670.66" in qr["detail"] and "12420.66" in qr["detail"]
    got = c.get(f"/api/runs/{rid}/locate", headers=r).json()
    check = got["checks"][qr["key"]]
    assert [t["part"] for t in check["targets"]] == [L.QR_IMAGE, "total"] and check["missing"] == []
    image, total = (t["spot"] for t in check["targets"])
    assert image["page"] == total["page"] == 1 and len(image["rects"]) == 1 and len(total["rects"]) == 1
    (ix0, iy0, ix1, iy1), (tx0, ty0, tx1, ty1) = image["rects"][0], total["rects"][0]
    assert 0 <= ix0 < ix1 <= 1 and 0 <= iy0 < iy1 <= 1 and 0 <= tx0 < tx1 <= 1 and 0 <= ty0 < ty1 <= 1
    assert tx0 > ix1 and abs((tx1 - tx0) - 0.0963) < 0.01     # the printed total is to the right of the code, "12,420.66" wide
    # the other checks of the same invoice that point at a field are located too, from the same single call
    assert all(c["targets"] for k, c in got["checks"].items() if c["field"] in ("total", "vat_amount", "subtotal"))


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
    assert '"start" in g.spot' in doc and '"rects" in g.spot' in doc and '"anchor" in g.spot' in doc
    # the portal marks only the targets locate found, and offers the button only for a check that has some
    assert "loc.checks[mark.check]?.targets" in doc and "c.targets.length" in panel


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
