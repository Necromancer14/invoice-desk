"""Render the v5 option mocks to PNG and check the layout rules they promise.

    py -m http.server 8123          (from the repo root, in another terminal)
    py tools/v5_mock_shots.py [base_url]     (default http://127.0.0.1:8123)

For each option (ledger, harbor, nakheel) saves docs/ui/v5-options/<option>/<screen>-<device>-<mode>-<lang>.png:
review and dashboard, desktop 1440x900 and mobile 390x844, light and dark, English and Arabic, plus extra states
(mobile Checks tab, mobile queue drawer, Ctrl+K command bar) and a short motion.webm of the review screen.
Fails if a page logs an error, if a desktop page scrolls, or if a mobile page is wider than the screen.
"""
import shutil
import sys
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

ARGS = [a for a in sys.argv[1:] if not a.startswith("--only=")]
ONLY = [a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--only=")]
BASE = (ARGS[0] if ARGS else "http://127.0.0.1:8123") + "/docs/ui/v5-options/mock/index.html"
OUT = Path("docs/ui/v5-options")
OPTIONS = tuple(o for o in ("ledger", "harbor", "nakheel") if not ONLY or o in ONLY)  # --only=nakheel re-renders one option
SIZES = {"desktop": (1440, 900), "mobile": (390, 844)}
problems: list[str] = []


def url(**kw: str) -> str:
    return BASE + "?" + "&".join(f"{k}={v}" for k, v in kw.items())


def check_layout(page: Page, name: str, device: str) -> None:
    doc = page.evaluate("({ sh: document.scrollingElement.scrollHeight, sw: document.scrollingElement.scrollWidth, h: innerHeight, w: innerWidth })")
    if doc["sh"] > doc["h"] + 1:
        problems.append(f"{name}: the page itself scrolls ({doc['sh']} > {doc['h']})")
    if doc["sw"] > doc["w"] + 1:
        problems.append(f"{name}: wider than the screen ({doc['sw']} > {doc['w']})")


def shoot(page: Page, name: str, device: str, **kw: str) -> None:
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(url(still="1", device=device, **kw))
    page.wait_for_function("document.fonts.status === 'loaded'")
    page.wait_for_timeout(250)
    if "hl:" in kw.get("state", "") and kw.get("state", "").find("tab:checks") < 0:
        page.wait_for_selector(".hl-box")
    check_layout(page, name, device)
    page.screenshot(path=OUT / kw["opt"] / f"{name}.png")
    problems.extend(f"{name}: {e}" for e in errors)


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    for opt in OPTIONS:
        (OUT / opt).mkdir(parents=True, exist_ok=True)
        for device, (w, h) in SIZES.items():
            page = browser.new_page(viewport={"width": w, "height": h}, device_scale_factor=2 if device == "mobile" else 1)
            for mode in ("light", "dark"):
                for lang in ("en", "ar"):
                    tail = f"{device}-{mode}-{lang}"
                    shoot(page, f"review-{tail}", device, opt=opt, mode=mode, lang=lang, screen="review", state="hl:iban")
                    shoot(page, f"dashboard-{tail}", device, opt=opt, mode=mode, lang=lang, screen="dashboard")
            # extra states: Ledger and Harbor in light; Nakheel in both, since light is what customers use daily
            for mode, lang in [(m, lg) for m in (("light", "dark") if opt == "nakheel" else ("light",)) for lg in ("en", "ar")]:
                if device == "mobile":
                    shoot(page, f"review-mobile-checks-{mode}-{lang}", device, opt=opt, mode=mode, lang=lang, screen="review", state="tab:checks,hl:iban")
                    shoot(page, f"review-mobile-drawer-{mode}-{lang}", device, opt=opt, mode=mode, lang=lang, screen="review", state="drawer")
                else:
                    shoot(page, f"dashboard-desktop-cmdk-{mode}-{lang}", device, opt=opt, mode=mode, lang=lang, screen="dashboard", state="cmdk")
                    shoot(page, f"review-desktop-total-{mode}-{lang}", device, opt=opt, mode=mode, lang=lang, screen="review", state="hl:total")
            if device == "desktop":  # how much room the decision leaves, and how much of the queue shows
                page.goto(url(still="1", device=device, opt=opt, mode="light", lang="en", screen="review"))
                page.wait_for_function("document.fonts.status === 'loaded'")
                m = page.evaluate("""() => {
                    const h = (s) => { const e = document.querySelector(s); return e ? Math.round(e.getBoundingClientRect().height) : null; };
                    const pane = document.querySelector('.q .pane, .nk-q .pane').getBoundingClientRect();
                    const rows = [...document.querySelectorAll('.q-item, .nk-qi')].filter((r) => r.getBoundingClientRect().bottom <= pane.bottom).length;
                    return { decision: h('.decide, .nk-decide'), below_tabs: h('.sp-scroll, .nk-scroll'), queue_rows_visible: rows,
                             paper_zoom: document.querySelector('.paper').style.zoom || '1' };
                }""")
                print("measured", opt, m)
            page.close()
            print("saved", opt, device)

        # motion: open the review screen, point at two checks, open and close the command bar, approve
        vid_dir = OUT / opt / "_video"
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, record_video_dir=str(vid_dir), record_video_size={"width": 1440, "height": 900})
        page = ctx.new_page()
        page.goto(url(opt=opt, mode="light", lang="en", screen="review"))
        page.wait_for_timeout(1400)
        page.locator('[data-check="total"]').click(); page.wait_for_timeout(1300)
        page.locator('[data-check="iban"]').first.click(); page.wait_for_timeout(1500)  # Nakheel: the verdict's link
        page.keyboard.press("Control+k"); page.wait_for_timeout(1300)
        page.keyboard.press("Escape"); page.wait_for_timeout(500)
        page.keyboard.press("a"); page.wait_for_timeout(1800)
        video = page.video.path()
        ctx.close()
        shutil.move(video, OUT / opt / "motion.webm")
        shutil.rmtree(vid_dir, ignore_errors=True)

    # one board per option: frames, tokens, type and motion notes on a single page
    page = browser.new_page(viewport={"width": 1600, "height": 1000})
    for opt in OPTIONS:
        page.goto(BASE.replace("index.html", f"board.html?opt={opt}"))
        page.wait_for_selector("body[data-ready='1']")
        page.wait_for_function("[...document.images].every((i) => i.complete && i.naturalWidth > 0)")
        page.wait_for_function("document.fonts.status === 'loaded'")
        page.screenshot(path=OUT / f"board-{opt}.png", full_page=True)
        print("saved board", opt)
    browser.close()

for p in problems:
    print("PROBLEM", p)
print("all mocks pass the layout checks" if not problems else f"{len(problems)} problems")
sys.exit(1 if problems else 0)
