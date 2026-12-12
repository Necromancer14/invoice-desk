"""Record the portal's motion in Chromium (reduced motion not requested) and check that it is really there.

    py tools/v5_motion_clip.py [base_url]     (default http://127.0.0.1:8000; a running server, any database)

Signs in as admin, loads three samples, records the dashboard standing still for a few seconds (only the ambient light
moves), then a hover on the "Upload invoices" button and on the sidebar's "Upload invoices". Frames taken during the
recording are compared; it exits non-zero if the light or the hover leaves the picture unchanged.
Writes docs/ui/v5-after/motion-dashboard-hover.webm. Then records the review screen (panes settling, Show on
invoice drawing its ring, an approved invoice leaving the queue) to docs/ui/v5-after/motion-review.webm.
Both recordings reset the demo data.
"""
import io
import shutil
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageChops
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
OUT = Path(__file__).resolve().parents[1] / "docs" / "ui" / "v5-after"


def frame(page, clip=None) -> Image.Image:
    im = Image.open(io.BytesIO(page.screenshot(clip=clip))).convert("RGB")
    return im.resize((max(1, im.width // 8), max(1, im.height // 8)), Image.BOX) if clip is None else im


def changed(a, b, level):
    h = ImageChops.difference(a, b).convert("L").histogram()
    return sum(h[level:]) / sum(h), max(k for k, v in enumerate(h) if v)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    problems = []
    with sync_playwright() as pw, tempfile.TemporaryDirectory() as tmp:
        browser = pw.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="no-preference",
                                  record_video_dir=tmp, record_video_size={"width": 1440, "height": 900})
        page = ctx.new_page()
        page.goto(BASE)
        page.evaluate("localStorage.setItem('id-theme', 'light'); localStorage.setItem('id-lang', 'en'); localStorage.removeItem('id-motion')")
        page.goto(BASE)
        page.locator(".roles button").first.click()
        page.wait_for_selector(".nav")
        page.evaluate("""async () => { const h = { 'Content-Type': 'application/json', Authorization: 'Bearer ' + localStorage.getItem('id-token') };
            await fetch('/api/admin/reset', { method: 'POST', headers: h, body: '{}' });
            await fetch('/api/samples/submit', { method: 'POST', headers: h, body: JSON.stringify({ files: ['inv-003.txt', 'inv-016.pdf', 'inv-089.txt'] }) }); }""")
        page.wait_for_timeout(2500)
        page.evaluate("location.hash = '#/dashboard'; location.reload()")
        page.wait_for_selector(".btn.primary")
        page.mouse.move(2, 600)
        page.wait_for_timeout(1200)
        shots = [frame(page)]
        for _ in range(2):
            page.wait_for_timeout(2000)
            shots.append(frame(page))
        for i in (1, 2):
            share, peak = changed(shots[0], shots[i], 3)
            print(f"dashboard, frame 0 against {2 * i} s later: {share:.2%} of the frame changed (largest step {peak}/255)")
            if share < 0.01:
                problems.append(f"ambient light: frame at {2 * i} s barely differs ({share:.2%})")

        for name, loc in (("button", page.locator(".btn.primary", has_text="Upload invoices")),
                          ("sidebar item", page.locator(".nav button", has_text="Upload invoices"))):
            box = loc.bounding_box()
            clip = {"x": box["x"] - 12, "y": box["y"] - 12, "width": box["width"] + 24, "height": box["height"] + 24}
            rest = frame(page, clip)
            page.mouse.move(box["x"] + 24, box["y"] + box["height"] / 2, steps=8)
            page.wait_for_timeout(200)
            hover = frame(page, clip)
            page.mouse.move(box["x"] + box["width"] - 24, box["y"] + box["height"] / 2, steps=20)
            page.wait_for_timeout(900)
            share, peak = changed(rest, hover, 8)
            print(f"hover on the Upload invoices {name}: {share:.2%} of it changed (largest step {peak}/255)")
            if share < 0.05:
                problems.append(f"hover on the {name}: no visible change ({share:.2%})")
            page.mouse.move(2, 600, steps=8)
            page.wait_for_timeout(600)
        page.wait_for_timeout(1500)
        video = page.video.path()
        ctx.close()
        browser.close()
        dest = OUT / "motion-dashboard-hover.webm"
        shutil.move(video, dest)
        print(f"saved {dest.relative_to(OUT.parents[2])}")
    problems += review_clip()
    for p in problems:
        print("FAIL", p)
    return 1 if problems else 0


def review_clip() -> list[str]:
    """The review screen: the panes settle in, Show on invoice draws its ring on the PDF page, and an approved
    invoice leaves the queue with a check mark. Writes docs/ui/v5-after/motion-review.webm."""
    problems = []
    with sync_playwright() as pw, tempfile.TemporaryDirectory() as tmp:
        browser = pw.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="no-preference",
                                  record_video_dir=tmp, record_video_size={"width": 1440, "height": 900})
        page = ctx.new_page()
        page.goto(BASE)
        page.evaluate("localStorage.setItem('id-theme', 'light'); localStorage.setItem('id-lang', 'en'); localStorage.removeItem('id-motion')")
        page.goto(BASE)
        page.locator(".roles button").first.click()
        page.wait_for_selector(".nav")
        page.evaluate("""async () => { const h = { 'Content-Type': 'application/json', Authorization: 'Bearer ' + localStorage.getItem('id-token') };
            await fetch('/api/admin/reset', { method: 'POST', headers: h, body: '{}' });
            await fetch('/api/samples/submit', { method: 'POST', headers: h, body: JSON.stringify({ files: ['inv-090.pdf', 'inv-017.pdf', 'inv-089.txt'] }) }); }""")
        page.wait_for_timeout(3000)
        page.evaluate("location.hash = '#/review'; location.reload()")
        page.wait_for_selector(".rv-decide")
        before = page.locator(".rv-qi").count()
        page.wait_for_timeout(1500)
        show = page.locator(".rv-verdict .rv-show .btn")
        if show.count():
            show.hover()
            page.wait_for_timeout(300)
            show.click()
            page.wait_for_timeout(1800)
            if page.locator(".rv-doc .hl").count() == 0:
                problems.append("review: Show on invoice drew no ring")
        page.locator(".rv-decide .btn.approve").hover()
        page.wait_for_timeout(500)
        page.keyboard.press("a")
        page.wait_for_timeout(1800)
        after = page.locator(".rv-qi").count()
        print(f"review: {before} waiting before approving, {after} after")
        if after != before - 1:
            problems.append(f"review: the approved invoice did not leave the queue ({before} then {after})")
        page.wait_for_timeout(1000)
        video = page.video.path()
        ctx.close()
        browser.close()
        dest = OUT / "motion-review.webm"
        shutil.move(video, dest)
        print(f"saved {dest.relative_to(OUT.parents[2])}")
    return problems


if __name__ == "__main__":
    sys.exit(main())
