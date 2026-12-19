"""Makes tests/fixtures/guidance_sample.pdf: a small synthetic bilingual document for the guidance tests.

Page 1 English with numbered headings and a list, page 2 Arabic (with tatweel and the lam-alef ligature), page 3 blank,
page 4 English and long enough to be split into several chunks. Every page but the blank one carries the same running header.
Synthetic text only. Needs playwright with chromium, like tools/generate_data.py.   py tools/make_guidance_fixture.py
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "fixtures" / "guidance_sample.pdf"
HEADER = "Sample Guidance Manual (synthetic)"


def long_page() -> str:
    sentences = [f"Retention rule {n}: the seller keeps invoice number {1000 + 7 * n} and its records for six years from the issue date."
                 for n in range(1, 31)]
    sentences[12] = "Retention rule 13: a quokka is not an accepted form of record keeping."
    return "<h2>2 Retention</h2><p>" + " ".join(sentences[:15]) + "</p><p>" + " ".join(sentences[15:]) + "</p>"


def html() -> str:
    # system fonts, not the web fonts used for the sample invoices: those subset fonts give Arabic text that cannot be extracted
    css = ("body{font-family:Arial,sans-serif;font-size:13px;line-height:1.7} .ar{font-family:Tahoma,Arial,sans-serif;direction:rtl;text-align:right;font-size:15px}"
           ".pg{page-break-after:always} h1,h2,h3{margin:14px 0 4px} .hd{font-size:11px;color:#444;margin-bottom:12px}")
    hd = f'<div class="hd">{HEADER}</div>'
    p1 = (f'<section class="pg">{hd}<h1>1 Scope</h1>'
          "<p>This manual explains how invoices are checked. It is made up for tests and is not real guidance. "
          "Each section says what a reviewer should look for, and why the check exists, so that a person who has never seen the rule "
          "can still follow the reasoning behind it.</p>"
          "<h2>1.1 Invoice contents</h2><p>An invoice must show:</p>"
          "<div>- the seller name</div><div>- the seller VAT number</div><div>- the issue date</div>"
          "<p>A missing item sends the invoice to review.</p></section>")
    # (Chrome drops tatweel and Arabic-Indic digits on the way into a PDF, so those are tested on strings, not on this file)
    p2 = (f'<section class="pg ar">{hd}<h1>المادة الأولى</h1>'
          "<p>يجب أن تتضمن الفاتورة الإلكترونية اسم البائع والرقم الضريبي وتاريخ الإصدار. لا يجوز إصدار فاتورة دون رقم ضريبي صحيح. ويجب على البائع الاحتفاظ بنسخة منها وتقديمها للمراجع عند الطلب. وتعد الفاتورة التي لا تستوفي هذه الشروط غير صالحة للاستخدام لدى الجهات المختصة.</p>"
          "<h1>المادة الثانية</h1><p>يلتزم المورد بالاحتفاظ بالفواتير لمدة ستة أعوام من تاريخ الإصدار.</p></section>")
    p3 = '<section class="pg"><div style="height:1px"></div></section>'
    p4 = f"<section>{hd}{long_page()}</section>"
    return f"<!doctype html><html><head><meta charset='utf-8'><style>{css}</style></head><body>{p1}{p2}{p3}{p4}</body></html>"


def main() -> None:
    from playwright.sync_api import sync_playwright

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.set_content(html())
        page.wait_for_timeout(200)
        OUT.write_bytes(page.pdf(format="A4", print_background=False))
        browser.close()
    print("wrote", OUT.relative_to(ROOT), OUT.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
