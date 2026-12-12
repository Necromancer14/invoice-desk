"""Dashboard chart screenshots at common screen sizes, light and dark, with the chart's geometry.

    py tools/chart_shots.py OUT_DIR PREFIX [base_url]     e.g. docs/ui/v5-after/chart-fix before

Loads the sample set, opens the dashboard at 1920x940 and 1536x730 (viewport only, no scrolling) and saves
OUT_DIR/PREFIX-<width>x<height>-<theme>.png. Prints where the last x-axis label sits against the viewport and the chart.
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(sys.argv[1])
PREFIX = sys.argv[2]
BASE = sys.argv[3] if len(sys.argv) > 3 else "http://127.0.0.1:8000"
OUT.mkdir(parents=True, exist_ok=True)
SIZES = [(1920, 940), (1536, 730)]
GEOM = """() => { const r = e => { const b = e.getBoundingClientRect(); return [Math.round(b.left), Math.round(b.top), Math.round(b.right), Math.round(b.bottom)]; };
  const ax = document.querySelectorAll('.oc .dc-axis span'); const plot = document.querySelector('.oc-plot');
  return { label: ax.length ? r(ax[ax.length - 1]) : null, chart: r(document.querySelector('.oc')), plotHeight: Math.round(plot.getBoundingClientRect().height),
           viewport: [innerWidth, innerHeight] }; }"""

with sync_playwright() as pw:
    browser = pw.chromium.launch()
    for w, h in SIZES:
        for theme in ("light", "dark"):
            ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=1)
            page = ctx.new_page()
            page.goto(BASE)
            page.evaluate("([t]) => { localStorage.setItem('id-lang', 'en'); localStorage.setItem('id-theme', t); }", [theme])
            page.goto(BASE)
            page.locator(".roles button").first.click()
            page.wait_for_selector(".nav")
            page.wait_for_selector(".oc-plot")
            page.wait_for_function("!document.querySelector('.notice .spinner')", timeout=60000)  # the samples are read
            page.wait_for_timeout(2500)  # count-ups and the bar draw-in finish
            page.mouse.move(2, h - 2)
            page.screenshot(path=OUT / f"{PREFIX}-{w}x{h}-{theme}.png")
            print(w, h, theme, page.evaluate(GEOM))
            ctx.close()
    browser.close()
