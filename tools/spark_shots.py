"""Screenshots of the four dashboard figure tiles (the sparklines), for before and after comparisons.

    py tools/spark_shots.py OUT_DIR PREFIX [--periods=30,7] [base_url]     (default http://127.0.0.1:8000)

Resets the demo data, loads the sample invoices with their history, then saves OUT_DIR/<PREFIX>-<period>d-<lang>-<theme>.png
of the tile strip, in English and Arabic, light and dark. Animations are off so the lines are fully drawn.
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

args = [a for a in sys.argv[1:] if not a.startswith("--")]
OUT, PREFIX = Path(args[0]), args[1]
BASE = args[2] if len(args) > 2 else "http://127.0.0.1:8000"
PERIODS = next((a.removeprefix("--periods=").split(",") for a in sys.argv[1:] if a.startswith("--periods=")), ["30"])
OUT.mkdir(parents=True, exist_ok=True)
STEADY = """document.addEventListener('DOMContentLoaded', () => { const s = document.createElement('style');
  s.textContent = '*, *::before, *::after { transition: none !important; animation: none !important; } .toast { visibility: hidden !important; }';
  document.head.appendChild(s); });"""


def api(page, method, path, body=None):
    return page.evaluate("""async ([m, p, b]) => {
        const r = await fetch('/api' + p, { method: m, headers: { 'Content-Type': 'application/json',
            Authorization: 'Bearer ' + localStorage.getItem('id-token') }, body: b === null ? undefined : JSON.stringify(b) });
        return await r.json().catch(() => null);
    }""", [method, path, body])


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    ctx = browser.new_context(viewport={"width": 1360, "height": 860}, device_scale_factor=2)
    ctx.add_init_script(STEADY)
    page = ctx.new_page()
    page.goto(BASE)
    page.locator(".roles button").first.click()
    page.wait_for_selector(".nav")
    api(page, "POST", "/admin/reset", {})
    api(page, "POST", "/samples/demo", {})
    for _ in range(240):  # the welcome set and its history are read one invoice at a time
        s = api(page, "GET", "/stats")
        if s and s["total"] > 40 and s["by_status"]["queued"] + s["by_status"]["processing"] == 0:
            break
        page.wait_for_timeout(500)
    for period in PERIODS:
        for lang in ("en", "ar"):
            for theme in ("light", "dark"):
                page.evaluate("([l, t, p]) => { localStorage.setItem('id-lang', l); localStorage.setItem('id-theme', t); localStorage.setItem('id-period', p); location.hash = '#/dashboard'; location.reload(); }",
                              [lang, theme, period])
                page.wait_for_selector(".tiles .tile")
                page.wait_for_function("!document.querySelector('.notice .spinner')")
                page.wait_for_timeout(1200)
                name = f"{PREFIX}-{period}d-{lang}-{theme}.png"
                page.locator(".tiles").screenshot(path=OUT / name)
                print("saved", name)
    browser.close()
