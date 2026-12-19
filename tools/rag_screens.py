"""Screenshots of the "Ask the rules" panel (English and Arabic) into docs/ui/rag/.

    py tools/rag_screens.py [base_url]     (default http://127.0.0.1:8000, a running server in demo mode)

Asks about a rule of the desk, so the pictures show the committed rules corpus and need no PDFs.
"""
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
OUT = Path(__file__).resolve().parent.parent / "docs" / "ui" / "rag"


def shot(browser, lang: str, question: str, name: str) -> None:
    ctx = browser.new_context(viewport={"width": 1200, "height": 900})
    page = ctx.new_page()
    page.goto(BASE)
    page.evaluate("([l]) => { localStorage.setItem('id-lang', l); localStorage.setItem('id-theme', 'light'); }", [lang])
    page.goto(BASE)
    page.locator(".roles button").nth(1).click()
    expect(page.locator(".nav")).to_be_visible()
    page.evaluate("location.hash = '#/rules/ask'")
    box = page.locator(".ask input[type=search]")
    expect(box).to_be_focused()
    box.fill(question)
    box.press("Enter")
    expect(page.locator(".ask-card").first).to_be_visible()
    page.wait_for_timeout(400)
    OUT.mkdir(parents=True, exist_ok=True)
    page.locator(".ask").screenshot(path=str(OUT / name))
    ctx.close()


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    shot(browser, "en", "What does the VAT rate check do?", "ask-the-rules-en.png")
    shot(browser, "ar", "ماذا يفعل فحص نسبة الضريبة؟", "ask-the-rules-ar.png")
    browser.close()
print("saved to", OUT)
