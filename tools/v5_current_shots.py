"""Screenshots of the current dashboard and review screen for the v5 design review.

    py tools/v5_current_shots.py [OUT_DIR] [base_url]   (default docs/ui/v5-options/current, http://127.0.0.1:8000)

Start the server with an empty database first. Resets the demo data and loads the sample invoices, then saves
<screen>-<width>-<lang>.png at 1440 wide (desktop) and 390 wide (mobile), English and Arabic, light theme.
Desktop shots show the first screen; mobile shots show the whole page so the broken layout is visible.
"""
import sys
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "docs/ui/v5-options/current")
BASE = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000"
OUT.mkdir(parents=True, exist_ok=True)
SIZES = {"desktop": (1440, 900), "mobile": (390, 844)}
STEADY = """document.addEventListener('DOMContentLoaded', () => { const s = document.createElement('style');
  s.textContent = '*, *::before, *::after { transition: none !important; animation: none !important; caret-color: transparent !important; } .toast { visibility: hidden !important; }';
  document.head.appendChild(s); });"""


def api(page: Page, method: str, path: str, body=None):
    return page.evaluate("""async ([m, p, b]) => {
        const r = await fetch('/api' + p, { method: m, headers: { 'Content-Type': 'application/json',
            Authorization: 'Bearer ' + localStorage.getItem('id-token') }, body: b === null ? undefined : JSON.stringify(b) });
        return await r.json().catch(() => null);
    }""", [method, path, body])


def prefs(page: Page, lang: str) -> None:
    page.evaluate("l => { localStorage.setItem('id-lang', l); localStorage.setItem('id-theme', 'light'); }", lang)


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    setup = browser.new_context(viewport={"width": 1440, "height": 900})
    page = setup.new_page()
    page.goto(BASE)
    page.wait_for_selector(".roles")
    page.locator(".roles button").first.click()  # admin: the reset needs it
    page.wait_for_selector(".nav")
    api(page, "POST", "/admin/reset", {})
    api(page, "POST", "/samples/demo", {})
    for _ in range(240):
        s = api(page, "GET", "/stats", None)
        if s["total"] > 0 and s["by_status"]["queued"] + s["by_status"]["processing"] == 0:
            break
        page.wait_for_timeout(500)
    token = page.evaluate("localStorage.getItem('id-token')")
    setup.close()

    for size, (w, h) in SIZES.items():
        ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=1)
        ctx.add_init_script(STEADY)
        ctx.add_init_script(f"localStorage.setItem('id-token', {token!r});")
        page = ctx.new_page()
        page.goto(BASE)
        for lang in ("en", "ar"):
            prefs(page, lang)
            page.goto(BASE + "/#/dashboard")
            page.reload()
            page.wait_for_selector(".oc-plot")
            page.wait_for_timeout(1200)
            page.screenshot(path=OUT / f"dashboard-{size}-{lang}.png", full_page=size == "mobile")
            page.goto(BASE + "/#/review")
            page.wait_for_selector(".rq-item")
            if size == "mobile":  # on a phone the list shows first; open the first invoice as a reviewer would
                page.locator(".rq-item").first.click()
            page.wait_for_selector(".checks")
            page.wait_for_timeout(1200)
            page.screenshot(path=OUT / f"review-{size}-{lang}.png", full_page=True)
            print("saved", size, lang)
        ctx.close()
    browser.close()
