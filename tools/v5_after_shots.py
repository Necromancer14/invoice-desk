"""Screenshots of the built v5 portal, to set beside the approved mock.

    py tools/v5_after_shots.py [OUT_DIR] [base_url]   (default docs/ui/v5-after, http://127.0.0.1:8000)

Needs a running server; it resets the demo data and loads the demo samples (the reset clears everything). Saves
<screen>-<size>-<theme>-<lang>.png for the dashboard, review, runs and settings pages at 1440x900 (desktop) and
390x844 (phone), English and Arabic, light and dark, plus the phone review's Checks tab and queue drawer. Motion is
stopped for the shots so they are steady; tools/v5_motion_clip.py records the motion.
"""
import sys
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "docs/ui/v5-after")
BASE = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000"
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


def load_demo(browser) -> str:
    """Reset, load the demo history, wait until nothing is queued; returns an admin token."""
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    page = ctx.new_page()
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
    ctx.close()
    return token


def shoot(page: Page, name: str) -> None:
    page.wait_for_timeout(700)
    page.screenshot(path=OUT / f"{name}.png")
    print("saved", name)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        token = load_demo(browser)
        for size, (w, h) in SIZES.items():
            for theme in ("light", "dark"):
                ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=1)
                ctx.add_init_script(STEADY)
                ctx.add_init_script(f"localStorage.setItem('id-token', {token!r}); localStorage.setItem('id-theme', '{theme}');")
                page = ctx.new_page()
                for lang in ("en", "ar"):
                    tag = f"{size}-{theme}-{lang}"
                    page.goto(BASE)
                    page.evaluate(f"localStorage.setItem('id-lang', '{lang}')")
                    page.goto(BASE + "/#/dashboard")
                    page.reload()
                    page.wait_for_selector(".oc-cols")
                    shoot(page, f"dashboard-{tag}")
                    page.evaluate("location.hash = '#/review'")
                    page.wait_for_selector(".rv-decide")
                    page.wait_for_selector(".rv pre, .rv .pg img, .rv .inv, .rv iframe", state="attached")
                    shoot(page, f"review-{tag}")
                    if size == "mobile":
                        page.locator("#rv-tab-checks").click()
                        shoot(page, f"review-checks-{tag}")
                        page.locator(".rvm-top button[aria-controls=rv-queue]").click()
                        shoot(page, f"review-drawer-{tag}")
                        page.keyboard.press("Escape")
                    page.evaluate("location.hash = '#/runs'")
                    page.wait_for_selector("table tbody tr")
                    shoot(page, f"runs-{tag}")
                    page.evaluate("location.hash = '#/settings'")
                    page.wait_for_selector("main h1, main h2")
                    shoot(page, f"settings-{tag}")
                ctx.close()
        browser.close()


if __name__ == "__main__":
    main()
