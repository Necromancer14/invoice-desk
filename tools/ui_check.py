"""Behaviour checks for the portal in a real browser, against a running server. No screenshots.

    py tools/ui_check.py [base_url] [--only=name,name]   (default http://127.0.0.1:8000; start the server with an empty database)

Exits non-zero with the failing checks listed. tools/e2e.py is the walk-through that also takes screenshots.
"""
import io
import re
import sys
import time

from PIL import Image, ImageChops
from playwright.sync_api import Page, expect, sync_playwright

ARGS = [a for a in sys.argv[1:] if not a.startswith("--only=")]
ONLY = {n for a in sys.argv[1:] if a.startswith("--only=") for n in a.removeprefix("--only=").split(",")}
BASE = ARGS[0] if ARGS else "http://127.0.0.1:8000"
failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(("ok   " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        failures.append(name)


def sign_in(page: Page, role: str = "admin", lang: str = "en") -> None:
    page.goto(BASE)
    page.evaluate("([l]) => { localStorage.setItem('id-lang', l); localStorage.setItem('id-theme', 'light'); }", [lang])
    page.goto(BASE)
    page.locator(".roles button").nth({"admin": 0, "reviewer": 1, "viewer": 2}[role]).click()
    expect(page.locator(".nav")).to_be_visible()


def api(page: Page, method: str, path: str, body=None):
    """Call the API with the signed-in token, from inside the page."""
    return page.evaluate("""async ([m, p, b]) => {
        const r = await fetch('/api' + p, { method: m, headers: { 'Content-Type': 'application/json',
            Authorization: 'Bearer ' + localStorage.getItem('id-token') }, body: b === null ? undefined : JSON.stringify(b) });
        return { status: r.status, body: await r.json().catch(() => null) };
    }""", [method, path, body])


def server_engine(page: Page) -> str:
    """The engine the server under test runs, from /api/health."""
    return page.evaluate("fetch('/api/health').then(r => r.json()).then(h => h.engine)")


def investigate_rule_based(page: Page) -> None:
    """Ask the rule-based copilot on the open review panel. Under the graph engine one suggestion is already there, made
    in the graph as actor 'graph', so the button reads 'Investigate again'; the press adds the person's own (agent:rules)."""
    label = "Investigate again" if server_engine(page) == "graph" else "Investigate"
    page.locator(".copilot").get_by_role("button", name=label, exact=True).click()


def load_samples(page: Page, files: list[str]) -> None:
    api(page, "POST", "/admin/reset", {})
    api(page, "POST", "/samples/submit", {"files": files})
    # polled from here: wait_for_function treats the promise an async predicate returns as true and would not wait
    for _ in range(80):
        s = api(page, "GET", "/stats")["body"]
        if s and s["total"] >= len(files) and s["by_status"]["queued"] + s["by_status"]["processing"] == 0:
            return
        page.wait_for_timeout(250)


def mixed_direction(page: Page) -> None:
    """An Arabic seller name in the English Runs table keeps right-to-left text but lines up with its column."""
    sign_in(page)
    load_samples(page, ["inv-013.txt", "inv-003.txt"])  # inv-013 has an Arabic seller name
    page.evaluate("location.hash = '#/runs'")
    page.wait_for_selector("tbody tr")
    cells = page.evaluate("""() => [...document.querySelectorAll('tbody tr td:nth-child(4) .cell-text')].map(e => {
        const td = e.closest('td').getBoundingClientRect(), r = e.getBoundingClientRect();
        const range = document.createRange(); range.selectNodeContents(e); const text = range.getBoundingClientRect();
        return { name: e.textContent, dir: getComputedStyle(e).direction, align: getComputedStyle(e).textAlign,
                 gapStart: Math.round(text.left - td.left) };
    })""")
    arabic = [c for c in cells if any("؀" <= ch <= "ۿ" for ch in c["name"])]
    check("Runs table has an Arabic seller name to test with", bool(arabic), str(cells))
    for c in arabic:
        check(f"Arabic name reads right-to-left in the English table ({c['name']})", c["dir"] == "rtl", str(c))
        check("Arabic name starts at the column's left edge, like the heading", c["align"] == "left" and c["gapStart"] <= 20, str(c))
    page.evaluate("localStorage.setItem('id-lang', 'ar'); location.reload()")
    page.wait_for_selector("tbody tr")
    english = page.evaluate("""() => [...document.querySelectorAll('tbody tr td:nth-child(4) .cell-text')]
        .filter(e => /[A-Za-z]/.test(e.textContent)).map(e => ({ dir: getComputedStyle(e).direction, align: getComputedStyle(e).textAlign }))""")
    check("English name reads left-to-right in the Arabic table, aligned right", bool(english) and all(e["dir"] == "ltr" and e["align"] == "right" for e in english), str(english))


def open_tab(page: Page, name: str) -> None:
    """Open one of the review panel's tabs: checks, copilot, fields or timeline."""
    page.locator(f"#rv-tab-{name}").click()
    expect(page.locator(f"#rv-pane-{name}")).to_be_visible()


def review_badge(page: Page) -> None:
    """The sidebar count drops as soon as an invoice is decided, even when the server is slow to report it."""
    sign_in(page)
    load_samples(page, ["inv-006.txt", "inv-012.txt", "inv-019.txt", "inv-009.txt"])
    page.evaluate("location.hash = '#/review'")
    page.wait_for_selector(".rv-decide .btn.approve")
    badge = "document.querySelector('.nav .count')?.textContent || '0'"
    listed = page.locator(".rv-qi").count()
    page.wait_for_function(f"({badge}) === '{listed}'", timeout=5000)
    check("badge matches the review list", page.evaluate(badge) == str(listed), f"badge {page.evaluate(badge)}, list {listed}")

    def slow(route):  # every stats answer now takes 2 s
        time.sleep(2)
        route.continue_()
    page.route("**/api/stats", slow)
    page.keyboard.press("a")
    page.wait_for_selector(".toast")
    after = page.evaluate(badge)
    check("badge drops at once after approving, before the slow server answers", after == str(listed - 1), f"was {listed}, now {after}")
    page.wait_for_timeout(2500)
    check("badge still right once the server answers", page.evaluate(badge) == str(listed - 1), page.evaluate(badge))
    page.unroute("**/api/stats")


def settled(page: Page) -> None:
    """Wait until the review panes have finished settling in, so their positions can be measured."""
    page.wait_for_function("!document.getAnimations().some(a => a.animationName === 'settle' && a.playState === 'running')", timeout=5000)


def review_layout(page: Page) -> None:
    """Review: three panes side by side in reading order (mirrored in Arabic), a page that does not scroll, the verdict
    from the most important failed check, the decision on screen, failed checks first, filter chips, tabs that follow
    the arrow keys, and Reject that asks for a note before it sends. Run detail: the document beside the checks."""
    sign_in(page)
    load_samples(page, ["inv-016.pdf", "inv-089.txt", "inv-084.xml", "inv-003.txt"])  # inv-084 has a changed IBAN: high risk
    for lang in ("en", "ar"):
        page.evaluate(f"localStorage.setItem('id-lang', '{lang}'); location.hash = '#/review'; location.reload()")
        page.wait_for_selector(".rv-ck")
        settled(page)
        box = page.evaluate("""() => ['.rv-q', '.rv-doc', '.rv-panel'].map(s => { const r = document.querySelector(s).getBoundingClientRect();
            return [Math.round(r.left), Math.round(r.right), Math.round(r.top)]; })""")
        (ql, qr_, qt), (dl, dr, dt), (pl, pr, pt) = box
        order = qr_ <= dl + 1 and dr <= pl + 1 if lang == "en" else pr <= dl + 1 and dr <= ql + 1
        check(f"review: queue, original and decision side by side in reading order ({lang})", order and len({qt, dt, pt}) == 1, str(box))
        check(f"review: the page itself does not scroll ({lang})",
              page.evaluate("document.scrollingElement.scrollHeight <= innerHeight + 1"))
        on_screen = page.evaluate("""() => [...document.querySelectorAll('.rv-btns .btn')].slice(0, 2).every(b => {
            const r = b.getBoundingClientRect(); return r.top >= 0 && r.bottom <= innerHeight; })""")
        check(f"review: Approve and Reject on screen ({lang})", on_screen)
        check(f"review: the verdict is one sentence above the total ({lang})", len(page.locator(".rv-verdict").inner_text().strip()) > 20
              and page.locator(".rv-verdict").bounding_box()["y"] < page.locator(".rv-amt").bounding_box()["y"])
        check(f"review: failed checks come first ({lang})", "st-fail" in page.locator(".rv-ck").first.get_attribute("class"))
        check(f"review: shortcuts shown under the decision ({lang})", page.locator(".rv-keys kbd").count() == 6)
        rows = page.evaluate("""() => [...document.querySelectorAll('.rv-qi')].map(b => ({
            top: b.querySelector('.r1').getBoundingClientRect().height, sub: b.querySelector('.r2').getBoundingClientRect().height, end: Math.round(document.dir === 'rtl' ? b.querySelector('.amt').getBoundingClientRect().left
                : b.querySelector('.amt').getBoundingClientRect().right) }))""")
        check(f"queue: every invoice takes two lines, neither wraps ({lang})", bool(rows) and all(r["top"] <= 26 and r["sub"] <= 22 for r in rows), str(rows))
        check(f"queue: amounts line up at the row end ({lang})", len({r["end"] for r in rows}) == 1, str(rows))
        check(f"queue: the high-risk invoice is marked in the list ({lang})", page.locator(".rv-qi .rv-risk").count() >= 1)
    # back in English: the high-risk invoice's verdict, the filter chips, the tabs and the note before Reject
    page.evaluate("localStorage.setItem('id-lang', 'en'); location.reload()")
    page.wait_for_selector(".rv-ck")
    page.locator(".chips .chip").nth(1).click()
    check("queue: High risk shows only the high-risk invoice", page.locator(".rv-qi").count() == 1 and page.locator(".rv-qi .rv-risk").count() == 1)
    page.locator(".rv-qi").first.click()
    expect(page.locator(".rv-verdict.risk")).to_be_visible()
    check("review: a changed IBAN leads the verdict as high risk", "bank account" in page.locator(".rv-verdict").inner_text(), page.locator(".rv-verdict").inner_text())
    page.locator(".chips .chip").first.click()
    page.locator("#rv-tab-checks").focus()
    page.keyboard.press("ArrowRight")
    check("review: arrow keys move between the tabs", page.evaluate("document.activeElement.id") == "rv-tab-copilot"
          and page.locator("#rv-tab-copilot").get_attribute("aria-selected") == "true")
    reviews = []
    page.on("request", lambda r: reviews.append(r.url) if r.url.endswith("/review") and r.method == "POST" else None)
    page.locator(".rv-btns .rv-reject").click()
    expect(page.locator("#reject-note")).to_be_focused()
    check("review: Reject without a note opens the note and sends nothing", not reviews and page.locator(".rv-hint").count() == 1)
    page.evaluate("localStorage.setItem('id-lang', 'en'); location.hash = '#/runs'; location.reload()")
    page.locator("tbody tr", has=page.locator(".s-needs_review")).first.click()
    page.wait_for_selector(".modal .ck")
    check("run detail: document beside the checks", page.locator(".modal.wide .run-split .doc-pane").count() == 1)
    check("run detail: failed checks come first", "ck-fail" in page.locator(".modal .ck").first.get_attribute("class"))
    page.keyboard.press("Escape")
    page.locator("tbody tr", has_text="inv-016.pdf").first.click()
    frame = page.locator(".modal .doc iframe")
    expect(frame).to_be_visible()
    check("run detail: a PDF opens at the pane width, without the page sidebar",
          frame.get_attribute("src").endswith("#navpanes=0&view=FitH"), frame.get_attribute("src"))


def reasons_in_arabic(page: Page) -> None:
    """The reasons under failed checks and the vendor match explanation are in Arabic when the portal is, with
    numbers, IBANs and names kept in their own direction; in English they are shown exactly as the server wrote them."""
    sign_in(page)
    load_samples(page, ["inv-084.xml", "inv-003.txt", "inv-016.pdf", "inv-089.txt"])
    for lang in ("ar", "en"):
        page.evaluate(f"localStorage.setItem('id-lang', '{lang}'); location.hash = '#/review'; location.reload()")
        page.wait_for_selector(".rv-ck")
        texts = []
        for i in range(page.locator(".rv-qi").count()):
            page.locator(".rv-qi").nth(i).click()
            page.wait_for_timeout(300)
            texts += page.evaluate("() => [...document.querySelectorAll('.rv-why')].map(e => e.textContent)")
            open_tab(page, "timeline")   # the vendor match sentence sits with the vendor and PO
            texts += page.evaluate("() => [...document.querySelectorAll('.vm-why')].map(e => e.textContent)")
        arabic = [t for t in texts if re.search("[؀-ۿ]", t)]
        if lang == "ar":
            check("reasons: every reason in the review queue is in Arabic (ar)", bool(texts) and len(arabic) == len(texts),
                  str([t for t in texts if t not in arabic]))
            check("reasons: values inside an Arabic reason keep their own direction (ar)", any("⁨" in t for t in texts))
        else:
            check("reasons: shown as the server wrote them (en)", bool(texts) and not any("⁨" in t for t in texts), str(texts[:3]))


def dashboard_layout(page: Page) -> None:
    """Dashboard: a greeting that says what needs a person; four figures; the headline share before the status bar;
    invoices per day as stacked areas whose legend hides a series and whose columns show a day; a single busy day on a
    scale with a whole-number halfway mark; the period switch changes the window and is remembered."""
    sign_in(page)
    load_samples(page, ["inv-003.txt", "inv-016.pdf", "inv-089.txt"])
    page.evaluate("localStorage.setItem('id-period', '7'); location.hash = '#/dashboard'; location.reload()")
    page.wait_for_selector(".oc-plot")
    check("dashboard: greeting names the signed-in user", "demo-admin" in page.locator(".greet h1").inner_text())
    line = page.locator(".greet-line").inner_text()
    check("dashboard: greeting says what needs a person", "need" in line or "Nothing is waiting" in line, line)
    check("dashboard: four figure tiles", page.locator(".tile").count() == 4)
    order = page.evaluate("""() => { const h = document.querySelector('.headline'), s = document.querySelector('.strip');
        return !!h && !!s && (h.compareDocumentPosition(s) & Node.DOCUMENT_POSITION_FOLLOWING) > 0; }""")
    check("dashboard: headline figure comes before the status bar", order)
    check("dashboard: a legend key per outcome", page.locator(".oc-key").count() == 4)
    # stacked bars: one bar for today, its parts separated by a gap, approved in emerald and waiting in amber
    bars = page.locator(".oc-bar")
    check("dashboard: the day's invoices are one stacked bar", bars.count() == 1 and bars.first.locator(".oc-seg").count() >= 2,
          f"{bars.count()} bars")
    colours = page.evaluate("""() => Object.fromEntries([...document.querySelectorAll('.oc-seg')].map(e => [e.className.split(' ')[1], getComputedStyle(e).backgroundColor]))""")
    tokens = page.evaluate("""() => { const s = getComputedStyle(document.documentElement), c = document.createElement('i'); document.body.append(c);
        const out = {}; for (const [k, v] of [['a', '--chart-auto'], ['r', '--chart-wait']]) { c.style.background = s.getPropertyValue(v); out[k] = getComputedStyle(c).backgroundColor; }
        c.remove(); return out; }""")
    check("dashboard: approved in emerald, waiting in amber", all(colours.get(k) == v for k, v in tokens.items() if k in colours) and "r" in colours,
          f"{colours} vs {tokens}")
    gap = bars.first.evaluate("e => getComputedStyle(e).rowGap")
    check("dashboard: a gap between the parts of a bar", gap == "2px", gap)
    top, mid = page.locator(".dc-tick.top").inner_text(), page.locator(".dc-tick.mid").inner_text()
    check("dashboard: scale has a whole-number halfway mark", top == "4" and mid == "2", f"{top} / {mid}")
    first_cls = "." + (page.locator(".oc-key i").first.get_attribute("class") or "a")
    before = page.locator(f".oc-seg{first_cls}").count()
    page.locator(".oc-key").first.click()
    check("dashboard: the legend hides a series", before > 0 and page.locator(f".oc-seg{first_cls}").count() == 0
          and page.locator(".oc-key").first.get_attribute("aria-pressed") == "false", f"{before} parts before")
    page.locator(".oc-key").first.click()
    page.locator(".oc-cols > div").last.hover()
    expect(page.locator(".oc-tip")).to_be_visible()
    check("dashboard: a day shows its counts", "Approved automatically" in page.locator(".oc-tip").inner_text())
    check("dashboard: 7 days drawn", page.locator(".oc-cols > div").count() == 7)
    seg = page.locator(".page-head .seg").first.locator("button")
    check("dashboard: period switch offers Today, 7, 30 and 90 days", seg.count() == 4 and seg.nth(0).inner_text() == "Today")
    seg.nth(0).click()
    expect(page.locator(".oc-cols > div")).to_have_count(24)
    seg.nth(2).click()
    expect(page.locator(".oc-cols > div")).to_have_count(30)
    check("dashboard: period is remembered", page.evaluate("localStorage.getItem('id-period')") == "30")
    check("dashboard: oldest waiting list is there", page.get_by_role("heading", name="Oldest waiting").count() == 1)
    check("dashboard: waiting list opens an invoice", page.locator(".wl li").count() >= 1)
    page.locator(".wl li .btn").first.click()
    expect(page.locator(".rv")).to_be_visible()
    check("dashboard: Open goes to the review queue", page.evaluate("location.hash").startswith("#/review/"))


def runs_sorting(page: Page) -> None:
    """Runs: headings sort the rows, say which way with aria-sort, and keep names in their own direction."""
    sign_in(page)
    load_samples(page, ["inv-003.txt", "inv-013.txt", "inv-016.pdf", "inv-089.txt"])
    page.evaluate("location.hash = '#/runs'; location.reload()")
    page.wait_for_selector("tbody tr")
    totals = lambda: page.evaluate("""() => [...document.querySelectorAll('tbody tr td:nth-child(5)')].map(td =>
        parseFloat(td.textContent.replace(/[^0-9.]/g, '')) || 0)""")  # noqa: E731
    head = page.locator("th", has=page.get_by_role("button", name="Total"))
    head.get_by_role("button").click()
    first = totals()
    check("runs: Total sorts largest first", first == sorted(first, reverse=True), str(first))
    check("runs: the sorted heading says so", head.get_attribute("aria-sort") == "descending")
    head.get_by_role("button").click()
    check("runs: a second press sorts smallest first", totals() == sorted(first), str(totals()))
    check("runs: the other headings are not marked sorted", page.locator("th[aria-sort]").count() == 1)
    page.get_by_role("button", name="Seller").click()
    dirs = page.evaluate("""() => [...document.querySelectorAll('tbody tr td:nth-child(4) .cell-text')].map(e => [e.textContent, getComputedStyle(e).direction])""")
    arabic_rtl = [d for n, d in dirs if any("؀" <= ch <= "ۿ" for ch in n)]
    check("runs: Arabic seller names stay right-to-left after sorting", bool(arabic_rtl) and all(d == "rtl" for d in arabic_rtl), str(dirs))


def waking_screen(page: Page) -> None:
    """While /api/health does not answer, a 'waking up' screen shows in the chosen language, then sign-in follows."""
    page.goto(BASE)
    page.evaluate("localStorage.removeItem('id-token'); localStorage.setItem('id-lang', 'ar')")
    asleep = {"on": True}
    page.route("**/api/health", lambda route: route.fulfill(status=503, body="waking") if asleep["on"] else route.continue_())
    page.goto(BASE)
    title = page.get_by_role("heading", name="جارٍ تشغيل العرض التجريبي")
    expect(title).to_be_visible(timeout=6000)
    check("waking screen shows in Arabic after a few seconds", title.is_visible())
    check("waking screen is announced politely to screen readers", page.locator(".login .panel[role=status][aria-live=polite]").count() == 1)
    check("waking screen is right-to-left", page.evaluate("document.documentElement.dir") == "rtl")
    asleep["on"] = False
    expect(page.locator(".roles")).to_be_visible(timeout=8000)
    check("sign-in appears by itself once the server answers", page.locator(".roles").is_visible())

    # give up after 90 s: run the page on a fake clock and jump ahead
    page.unroute("**/api/health")
    page.route("**/api/health", lambda route: route.fulfill(status=503, body="waking"))
    page.clock.install()
    page.evaluate("localStorage.setItem('id-lang', 'en')")
    page.goto(BASE)
    page.clock.run_for(4000)
    expect(page.get_by_role("heading", name="Waking up the demo")).to_be_visible()
    for _ in range(40):  # each pass lets the 3 s retry wait and a request go round
        page.clock.run_for(3000)
        if page.get_by_role("heading", name="The demo did not wake up").count():
            break
    failed = page.get_by_role("heading", name="The demo did not wake up")
    check("after 90 seconds it says the demo did not wake up", failed.count() == 1)
    page.unroute("**/api/health")
    page.get_by_role("button", name="Try again").click()
    page.clock.run_for(1000)
    expect(page.locator(".roles")).to_be_visible(timeout=5000)
    check("Try again reaches sign-in once the server is up", page.locator(".roles").is_visible())


def rule_with_open_limit(page: Page) -> None:
    """The new 'Total is not negative' rule has no upper limit: the editor shows that as an empty box and saves it."""
    sign_in(page)
    api(page, "POST", "/admin/reset", {})
    page.evaluate("location.hash = '#/rules'")
    card = page.locator(".rulecard", has_text="Total is not negative")
    expect(card).to_be_visible()
    card.get_by_role("button", name="Edit").click()
    boxes = page.locator(".modal input[type=number]")
    values = [boxes.nth(i).input_value() for i in range(boxes.count())]
    check("min shows 0 and max shows empty, not 'null'", values == ["0", ""], str(values))
    page.get_by_role("button", name="Save rule").click()
    expect(page.locator(".modal")).to_have_count(0)
    saved = api(page, "GET", "/rules")["body"]["rules"]
    rule = next(r for r in saved if r["key"] == "total-not-negative")
    check("saving keeps the open upper limit", rule["params"].get("max") is None and rule["params"].get("min") == 0, str(rule["params"]))


def error_messages(page: Page) -> None:
    """Rate limit, a busy server, no connection, a hung request and a damaged file each give a plain message, in both languages."""
    sign_in(page)
    api(page, "POST", "/admin/reset", {})
    cases = [
        ("429 rate limit", lambda r: r.fulfill(status=429, json={"detail": "too many requests, slow down a little"}),
         "Too many requests. Wait a minute and try again.", "طلبات كثيرة جدًا. انتظر دقيقة ثم حاول مرة أخرى."),
        ("503 while starting", lambda r: r.fulfill(status=503, body="Service Unavailable"),
         "The server is starting or busy. Try again in a moment.", "الخادم قيد التشغيل أو مشغول. حاول مرة أخرى بعد قليل."),
        ("500 with no detail", lambda r: r.fulfill(status=500, body="Internal Server Error"),
         "Something went wrong on the server. Try again, and if it keeps happening, check the server log.", "حدث خطأ في الخادم."),
        ("no connection", lambda r: r.abort("internetdisconnected"),
         "Cannot reach the server. Check your connection and try again.", "تعذّر الاتصال بالخادم."),
    ]
    for lang in ("en", "ar"):
        page.evaluate(f"localStorage.setItem('id-lang', '{lang}')")
        for name, handler, en, ar in cases:
            page.route("**/api/runs?*", handler)
            page.evaluate("location.hash = '#/dashboard'")
            page.evaluate("location.hash = '#/runs'; location.reload()")
            alert = page.locator(".notice.err[role=alert]")
            expect(alert).to_be_visible(timeout=8000)
            text = alert.inner_text()
            want = en if lang == "en" else ar
            check(f"{name} ({lang}): plain message", want in text, text)
            page.unroute("**/api/runs?*")

    # a request that never answers stops after 30 s with a message (on a fake clock, so the check is quick)
    page.evaluate("localStorage.setItem('id-lang', 'en')")
    page.clock.install()
    page.route("**/api/audit?*", lambda route: None)  # never answers
    page.evaluate("location.hash = '#/audit'; location.reload()")
    page.wait_for_selector(".seg")
    page.clock.run_for(31_000)
    alert = page.locator(".notice.err[role=alert]")
    expect(alert).to_be_visible(timeout=5000)
    check("hung request: times out with a message", "took too long" in alert.inner_text(), alert.inner_text())
    page.unroute_all(behavior="ignoreErrors")  # let go of the request left hanging on purpose


def damaged_file(page: Page) -> None:
    """A damaged PDF and a program renamed to .txt are explained in plain words."""
    sign_in(page)
    api(page, "POST", "/admin/reset", {})
    page.evaluate("location.hash = '#/intake'")
    page.locator("input[type=file]").set_input_files([
        {"name": "broken.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4 not really a pdf"}])
    page.get_by_role("button", name="Process 1 file").click()
    page.wait_for_selector("tbody tr")
    page.wait_for_function("document.querySelector('tbody tr .pill')?.textContent.includes('Failed')", timeout=10000)
    page.locator("tbody tr").first.click()
    note = page.locator(".modal .notice.err")
    expect(note).to_be_visible()
    check("damaged PDF says it could not be opened", "could not be opened" in note.inner_text(), note.inner_text())
    page.keyboard.press("Escape")
    page.evaluate("location.hash = '#/intake'")
    page.locator("input[type=file]").set_input_files([
        {"name": "program.txt", "mimeType": "text/plain", "buffer": b"MZ\x90\x00\x03\x00"}])
    page.get_by_role("button", name="Process 1 file").click()
    alert = page.locator(".notice.err[role=alert]")
    expect(alert).to_be_visible()
    check("program renamed to .txt is refused with its name", "program.txt does not look like a text file" in alert.inner_text(), alert.inner_text())


def provider_failure(page: Page) -> None:
    """When the AI provider cannot be reached, the connection test says so, rather than blaming our server."""
    sign_in(page)
    page.evaluate("sessionStorage.setItem('id-llm-key-gemini', 'not-a-real-key'); localStorage.setItem('id-llm-provider', 'gemini')")
    page.route("**/api/llm/test", lambda r: r.fulfill(status=502, json={"detail": "could not reach the provider: ConnectError"}))
    page.evaluate("location.hash = '#/settings'; location.reload()")
    page.get_by_role("button", name="Save and test connection").click()
    msg = page.locator(".notice.err[role=status]")
    expect(msg).to_be_visible()
    check("provider failure shows the provider's problem", "could not reach the provider" in msg.inner_text(), msg.inner_text())
    page.unroute("**/api/llm/test")
    page.evaluate("sessionStorage.clear()")


def xml_reads_as_an_invoice(page: Page) -> None:
    """A UBL XML invoice is shown as an invoice (parties, lines, totals, IBAN), not as XML. The source is behind a
    closed "Show source XML" toggle; opened, it is indented and left to right. Checked in Arabic and English."""
    sign_in(page, lang="ar")
    load_samples(page, ["inv-084.xml"])
    for lang in ("ar", "en"):
        page.evaluate(f"localStorage.setItem('id-lang', '{lang}'); location.hash = '#/runs'; location.reload()")
        page.locator("tbody tr").first.click()
        inv = page.locator(".modal .doc .inv")
        expect(inv).to_be_visible()
        check(f"XML: invoice view shows number, seller, lines and total ({lang})",
              "GHC-2026-0184" in inv.inner_text() and "Gulf Horizon Consulting" in inv.inner_text()
              and inv.locator(".inv-lines tbody tr").count() >= 1 and "713.28" in inv.locator(".inv-total").inner_text())
        check(f"XML: IBAN shown in groups, left to right ({lang})",
              inv.locator(".inv-pay bdi").first.evaluate("e => e.textContent.startsWith('SA15 0523') && getComputedStyle(e).direction === 'ltr'"))
        check(f"XML: invoice view follows the page direction ({lang})",
              inv.evaluate("e => getComputedStyle(e).direction") == ("rtl" if lang == "ar" else "ltr"))
        check(f"XML: no source visible until asked ({lang})", not page.locator(".modal .doc pre.xml").is_visible()
              and "<cbc:" not in inv.inner_text())
        page.locator(".inv-src summary").click()
        pre = page.locator(".modal .doc pre.xml")
        expect(pre).to_be_visible()
        page.wait_for_function("document.querySelector('.modal .doc pre.xml').textContent.includes('</Invoice>')")
        lines = pre.inner_text().splitlines()
        check(f"XML: source is indented, one element a line ({lang})", len(lines) > 40 and any(ln.startswith("    <cbc:") for ln in lines), lines[:3])
        check(f"XML: source reads left to right ({lang})", pre.evaluate("e => getComputedStyle(e).direction") == "ltr")


def upload_text(page: Page, name: str, text: str) -> int:
    """Upload a text invoice through the API and return its run id."""
    return page.evaluate("""async ([n, t]) => {
        const fd = new FormData(); fd.append('files', new File([t], n, { type: 'text/plain' }));
        const r = await fetch('/api/runs', { method: 'POST', body: fd, headers: { Authorization: 'Bearer ' + localStorage.getItem('id-token') } });
        return (await r.json()).ids[0];
    }""", [name, text])


def click_to_highlight(page: Page) -> None:
    """Show on invoice puts a gold ring on where the field is printed: on the PDF page, in the text and in the XML
    invoice view. When the value is not printed it says so in words and draws nothing."""
    sign_in(page)
    load_samples(page, ["inv-090.pdf", "inv-092.pdf", "inv-084.xml"])
    # due before it was issued: a check that sends the invoice to review and points at the due date
    tid = upload_text(page, "due.txt", "TAX INVOICE\nInvoice No: UIC-2026-0001\nIssue Date: 2026-10-01\nDue Date: 2026-09-01\n"
                      "Seller: Acme Trading\nSeller VAT No: 300000000000003\nBuyer: Beta Foods\nCurrency: SAR\n\n"
                      "Subtotal: 1,000.00 SAR\nVAT (15%): 150.00 SAR\nTotal (including VAT): 1,150.00 SAR\n")
    page.wait_for_timeout(800)
    ids = {i["filename"]: i["id"] for i in api(page, "GET", "/review/queue")["body"]}
    check("highlight: the test invoices wait for review", {"inv-090.pdf", "inv-092.pdf", "inv-084.xml", "due.txt"} <= set(ids), str(ids))

    def open_run(rid: int) -> None:
        page.evaluate(f"location.hash = '#/review/{rid}'")
        page.wait_for_selector(f".rv-decide")
        expect(page.locator(".rv-verdict .rv-show .btn, .rv-ck .rv-show .btn").first).to_be_visible(timeout=5000)

    # PDF: drawn page by page, the ring sits on the page and is scrolled into view
    open_run(ids["inv-090.pdf"])
    expect(page.locator(".rv-doc .pg img")).to_have_count(1, timeout=5000)
    check("highlight: the PDF is drawn as page pictures in the tray", page.locator(".rv-doc iframe").count() == 0)
    page.locator(".rv-verdict .rv-show .btn").click()
    ring = page.locator(".rv-doc .pg .hl")
    expect(ring).to_have_count(1)
    check("highlight: the ring is labelled with the field", ring.get_attribute("data-label") == "IBAN", str(ring.get_attribute("data-label")))
    page.wait_for_timeout(700)
    inside = ring.evaluate("""e => { const r = e.getBoundingClientRect(), s = e.closest('.rv-docscroll').getBoundingClientRect();
        return r.width > 20 && r.height > 4 && r.top >= s.top && r.bottom <= s.bottom; }""")
    check("highlight: the ring on the PDF is on screen", inside)
    check("highlight: the check row is marked", page.locator(".rv-ck.on[data-check=vendor-iban]").count() == 1)
    page.locator(".rv-verdict .rv-show .btn").click()
    check("highlight: pressing again clears it", page.locator(".rv-doc .hl").count() == 0 and page.locator(".rv-ck.on").count() == 0)

    # the QR check on inv-092: the QR picture and the printed total, two boxes inside the document
    open_run(ids["inv-092.pdf"])
    expect(page.locator(".rv-doc .pg img")).to_have_count(1, timeout=5000)
    qr_btn = page.locator(".rv-ck[data-check=qr-agrees] .rv-show .btn")
    expect(qr_btn).to_be_visible(timeout=5000)
    qr_btn.click()
    boxes = page.locator(".rv-doc .pg .hl")
    expect(boxes).to_have_count(2)
    page.wait_for_timeout(700)
    inside = boxes.evaluate_all("""els => els.every(e => { const r = e.getBoundingClientRect(), p = e.closest('.pg').getBoundingClientRect();
        return r.width > 8 && r.height > 4 && r.left >= p.left - 1 && r.right <= p.right + 1 && r.top >= p.top - 1 && r.bottom <= p.bottom + 1; })""")
    check("highlight: the QR check marks two boxes inside the page", inside)
    labels = sorted(x for x in boxes.evaluate_all("els => els.map(e => e.getAttribute('data-label'))") if x)
    check("highlight: the boxes are the QR code and the total", labels == ["QR code", "Total"], str(labels))
    check("highlight: nothing is said to be missing when both were found", page.locator(".rv-show [role=status]").count() == 0)
    # a check that is about printed things but has nothing to mark has no button, only a quiet note
    quiet = page.locator(".rv-ck .rv-quiet")
    check("highlight: a check with nothing to mark has no button", all(q.locator("xpath=..").locator(".btn").count() == 0 for q in quiet.all()))

    # text: the very characters are marked
    open_run(tid)
    page.locator(".rv-ck[data-check=date-order] .rv-show .btn").click()
    mark = page.locator(".rv-doc pre mark.hl")
    expect(mark).to_have_count(2)
    check("highlight: the text invoice marks both dates", mark.all_inner_texts() == ["2026-10-01", "2026-09-01"], str(mark.all_inner_texts()))

    # XML: the invoice view's field
    open_run(ids["inv-084.xml"])
    page.locator(".rv-verdict .rv-show .btn").click()
    expect(page.locator(".rv-doc .inv [data-field=iban].hl")).to_be_visible()
    check("highlight: the XML invoice view marks the IBAN", "SA15" in page.locator(".rv-doc .inv .hl").inner_text())

    # Arabic: the labels on the boxes are in Arabic
    page.evaluate("localStorage.setItem('id-lang', 'ar')")
    page.evaluate(f"location.hash = '#/review/{ids['inv-092.pdf']}'; location.reload()")
    page.wait_for_selector(".rv-ck[data-check=qr-agrees] .rv-show .btn")
    page.locator(".rv-ck[data-check=qr-agrees] .rv-show .btn").click()
    labels = sorted(x for x in page.locator(".rv-doc .pg .hl").evaluate_all("els => els.map(e => e.getAttribute('data-label'))") if x)
    check("highlight: the box labels are in Arabic", len(labels) == 2 and all(any("؀" <= c <= "ۿ" for c in x) for x in labels), str(labels))
    page.evaluate("localStorage.setItem('id-lang', 'en')")


LABEL_JS = """async () => {
    // for each labelled ring: where its label sits, how much printed ink is under it, and whether it hides until hover
    const out = [];
    for (const e of document.querySelectorAll('.rv-doc .pg .hl[data-label]')) {
        const s = getComputedStyle(e, '::after'), r = e.getBoundingClientRect(), pos = e.dataset.pos;
        const w = parseFloat(s.width), h = parseFloat(s.height);
        const mid = (r.top + r.bottom) / 2;
        const box = pos === 'below' ? [r.left - 2, r.bottom + 4] : pos === 'right' ? [r.right + 6, mid - h / 2]
            : pos === 'left' ? [r.left - 6 - w, mid - h / 2] : [r.left - 2, r.top - 4 - h];
        const img = e.closest('.pg').querySelector('img'), at = img.getBoundingClientRect();
        const c = document.createElement('canvas'); c.width = img.naturalWidth; c.height = img.naturalHeight;
        const g = c.getContext('2d'); g.drawImage(img, 0, 0);
        const k = img.naturalWidth / at.width;
        const x0 = Math.max(0, Math.round((box[0] - at.left) * k)), y0 = Math.max(0, Math.round((box[1] - at.top) * k));
        const x1 = Math.min(c.width, Math.round((box[0] + w - at.left) * k)), y1 = Math.min(c.height, Math.round((box[1] + h - at.top) * k));
        let dark = 0, all = 0;
        if (x1 > x0 && y1 > y0) { const d = g.getImageData(x0, y0, x1 - x0, y1 - y0).data;
            for (let i = 0; i < d.length; i += 4) { all++; if ((d[i] * 3 + d[i + 1] * 6 + d[i + 2]) / 10 < 160) dark++; } }
        const inPage = box[0] >= at.left - 1 && box[0] + w <= at.right + 1 && box[1] >= at.top - 1 && box[1] + h <= at.bottom + 1;
        out.push({ label: e.dataset.label, pos, ink: all ? dark / all : 1, inPage, opacity: s.opacity });
    }
    return out;
}"""


def label_placement(page: Page) -> None:
    """A highlight label never covers printed text: it sits above, below or in the margin of its ring, inside the page,
    and when none of those is clear it shows only on hover or focus. Checked on inv-092 (the Total label used to hide the VAT line)
    in English, Arabic and on a phone."""
    sign_in(page)
    load_samples(page, ["inv-092.pdf"])
    rid = api(page, "GET", "/review/queue")["body"][0]["id"]
    for name, lang, size in [("desktop", "en", {"width": 1440, "height": 900}), ("Arabic", "ar", {"width": 1440, "height": 900}), ("phone", "en", {"width": 390, "height": 844})]:
        page.evaluate("l => localStorage.setItem('id-lang', l)", lang)
        page.set_viewport_size(size)
        page.evaluate(f"location.hash = '#/review/{rid}'; location.reload()")
        if name == "phone":
            page.wait_for_selector("#rv-tab-checks")
            page.locator("#rv-tab-checks").click()   # Show on invoice then opens the Document tab by itself
        btn = page.locator(".rv-ck[data-check=qr-agrees] .rv-show .btn")
        expect(btn).to_be_visible(timeout=10000)
        btn.click()
        expect(page.locator(".rv-doc .pg .hl[data-label]")).to_have_count(2, timeout=5000)
        page.wait_for_timeout(900)
        got = page.evaluate(LABEL_JS)
        check(f"label placement ({name}): both labels have a place", len(got) == 2 and all(g["pos"] for g in got), str(got))
        check(f"label placement ({name}): no label covers printed text", all(g["pos"] == "hover" or (g["ink"] < 0.006 and g["inPage"]) for g in got), str(got))
        check(f"label placement ({name}): a label with no clear spot waits for hover", all(g["pos"] != "hover" or g["opacity"] == "0" for g in got), str(got))
    page.set_viewport_size({"width": 1440, "height": 900})
    page.evaluate("localStorage.setItem('id-lang', 'en')")


def dashboard_polish(page: Page) -> None:
    """The greeting line never starts a line with a separator (1920, 1536, 1366; English and Arabic), Today runs from 00:00,
    an empty average says so in words, and a flat sparkline has no area."""
    sign_in(page)
    load_samples(page, ["inv-006.txt", "inv-009.txt", "inv-012.txt"])
    page.evaluate("localStorage.setItem('id-period', '1')")
    for lang in ("en", "ar"):
        page.evaluate("l => localStorage.setItem('id-lang', l)", lang)
        for width in (1920, 1536, 1366):
            page.set_viewport_size({"width": width, "height": 800})
            page.evaluate("location.hash = '#/dashboard'; location.reload()")
            page.wait_for_selector(".greet-line")
            info = page.evaluate("""() => [...document.querySelectorAll('.greet-line > span')].map((e, i, all) => ({
                before: getComputedStyle(e, '::before').content, after: getComputedStyle(e, '::after').content, last: i === all.length - 1,
                text: e.textContent.trim().slice(0, 1) }))""")
            ok = all(x["before"] in ("none", "normal") and x["text"] != "·" and (x["after"] in ("none", "normal") if x["last"] else "·" in x["after"]) for x in info)
            check(f"subtitle ({lang}, {width}): a separator ends the item before it, none starts a line", ok, str(info))
        # the empty average
    page.set_viewport_size({"width": 1440, "height": 900})
    for lang, words in (("en", "no decisions yet"), ("ar", "لا قرارات بعد")):
        page.evaluate("l => localStorage.setItem('id-lang', l)", lang)
        page.evaluate("location.hash = '#/dashboard'; location.reload()")
        page.wait_for_selector(".kpi")
        shown = page.locator(".kpi").nth(1).locator("b").inner_text()
        check(f"empty stat ({lang}): the average says there are no decisions yet", shown == words, shown)
    page.evaluate("localStorage.setItem('id-lang', 'en')")
    page.evaluate("location.hash = '#/dashboard'; location.reload()")
    page.wait_for_selector(".oc-cols")
    cols = page.locator(".oc-cols > div").count()
    first = page.locator(".dc-axis span").first.inner_text()
    last = page.locator(".dc-axis span").last.inner_text()
    check("Today: one column for each hour of the day", cols == 24, str(cols))
    check("Today: the axis runs from midnight to 23:00", re.match(r"^(00|12):00", first) is not None and re.match(r"^(23:00|11:00\s?PM)", last) is not None, f"{first} .. {last}")
    areas = page.evaluate("""() => [...document.querySelectorAll('.tile')].map(t => ({ area: t.querySelectorAll('.spark-area').length, line: t.querySelectorAll('.spark-line').length }))""")
    check("sparkline: a series that does not change is a plain line, without area", any(a["line"] == 1 and a["area"] == 0 for a in areas), str(areas))
    check("sparkline: a series that changes keeps its area", any(a["area"] == 1 for a in areas), str(areas))


def review_motion(page: Page) -> None:
    """The review screen's motion: the panes settle in, a high-risk check pulses once, the ring draws itself, and an
    approved row shows a check mark and slides out after the decision is saved. Under reduced motion none of it
    moves, the ring is still shown, and the row goes at once."""
    sign_in(page)
    load_samples(page, ["inv-090.pdf", "inv-092.pdf", "inv-084.xml", "inv-089.txt"])
    page.evaluate("location.hash = '#/review'; location.reload()")
    page.wait_for_selector(".rv-panel.settle")
    names = page.evaluate("""() => ['.rv-q', '.rv-doc', '.rv-panel'].map(s => getComputedStyle(document.querySelector(s)).animationName)""")
    check("motion: the three panes settle in", names == ["settle"] * 3, str(names))
    pulse = page.evaluate("""() => { const e = document.querySelector('.rv-ck.high .rv-sev'); if (!e) return null;
        const s = getComputedStyle(e, '::after'); return [s.animationName, s.animationIterationCount]; }""")
    check("motion: the high-risk check pulses once", pulse == ["pulse-once", "1"], str(pulse))
    page.locator(".rv-verdict .rv-show .btn").click()
    drawn = page.locator(".rv-doc .hl").first.evaluate("e => e.getAnimations().map(a => a.animationName)")
    check("motion: the ring draws itself", "hl-draw" in drawn, str(drawn))
    # the panel shown for the next invoice does not settle again
    page.keyboard.press("j")
    page.wait_for_timeout(600)
    check("motion: the panel settles only the first time", page.locator(".rv-panel.settle").count() == 0)

    # approve: saved first, then the row shows a check mark and slides out
    posted: list[float] = []
    page.on("request", lambda r: posted.append(1) if r.method == "POST" and r.url.endswith("/review") else None)
    before = page.locator(".rv-qi").count()
    page.locator(".rv-decide .btn.approve").click()
    out = page.locator(".rv-ql li.out")
    expect(out).to_have_count(1, timeout=3000)
    check("motion: the decision was sent before the row left", len(posted) == 1)
    check("motion: an approved row shows a check mark", out.locator(".rv-done").count() == 1)
    expect(out).to_have_count(0, timeout=3000)
    check("motion: the row is gone after sliding out", page.locator(".rv-qi").count() == before - 1)

    # reduced motion: the ring is still there, nothing animates, the next approval removes the row at once
    page.evaluate("localStorage.setItem('id-motion', 'reduce'); location.reload()")
    page.wait_for_selector(".rv-verdict")
    names = page.evaluate("""() => ['.rv-q', '.rv-doc', '.rv-panel'].map(s => getComputedStyle(document.querySelector(s)).animationName)""")
    check("reduced motion: the panes do not move", all(n == "none" for n in names), str(names))
    shows = page.locator(".rv-show .btn")
    if shows.count():
        shows.first.click()
        hl = page.locator(".rv-doc .hl, .rv-show [role=status]").first
        expect(hl).to_be_visible()
    before = page.locator(".rv-qi").count()
    page.locator(".rv-decide .btn.approve").click()
    page.wait_for_function(f"document.querySelectorAll('.rv-qi').length === {before - 1}", timeout=3000)
    check("reduced motion: the row goes without sliding", page.locator(".rv-ql li.out").count() == 0)
    page.evaluate("localStorage.removeItem('id-motion')")


def phone_review(page: Page) -> None:
    """At 390 px: a bar with the queue drawer and previous and next, the summary, tabs Document, Checks, Copilot,
    and Reject and Approve above the bottom navigation. Show on invoice opens the Document tab with the ring.
    Nothing scrolls sideways, here or on the dashboard, whose figure tiles sit two by two. Both languages."""
    page.set_viewport_size({"width": 390, "height": 844})
    sign_in(page)
    # inv-017 has six-figure amounts and a due date: its summary line is the longest, in Arabic wider than the phone
    load_samples(page, ["inv-090.pdf", "inv-092.pdf", "inv-084.xml", "inv-089.txt", "inv-017.pdf"])
    big = next(i["id"] for i in api(page, "GET", "/review/queue")["body"] if i["filename"] == "inv-017.pdf")
    for lang in ("en", "ar"):
        page.evaluate(f"localStorage.setItem('id-lang', '{lang}'); location.hash = '#/review/{big}'; location.reload()")
        page.wait_for_selector(".rvm-top")
        tabs = page.locator(".rv-tabs [role=tab]")
        expect(tabs).to_have_count(3)
        check(f"phone: three tabs, the original first ({lang})", tabs.count() == 3 and tabs.first.get_attribute("id") == "rv-tab-document")
        expect(page.locator("#rv-pane-document")).to_be_visible()
        check(f"phone: opens on the Document tab, as in the mock ({lang})", tabs.first.get_attribute("aria-selected") == "true")
        inside = page.locator(".rv-doc").count() == 1 and page.locator("#rv-pane-document .rv-doc").count() == 1
        page.locator("#rv-tab-checks").click()
        expect(page.locator("#rv-pane-checks")).to_be_visible()
        check(f"phone: the original is not shown outside its tab ({lang})", inside and page.locator(".rv-doc").count() == 0)
        bar = page.evaluate("""() => { const b = document.querySelector('.rv-btns').getBoundingClientRect(), n = document.querySelector('.m-nav').getBoundingClientRect();
            return [Math.round(b.top), Math.round(b.bottom), Math.round(n.top)]; }""")
        check(f"phone: Reject and Approve sit just above the bottom navigation ({lang})", abs(bar[1] - bar[2]) <= 1 and bar[0] > 600, str(bar))
        check(f"phone: nothing scrolls sideways on review ({lang})", page.evaluate("document.documentElement.scrollWidth") <= 390)
        # the queue drawer
        qbtn = page.locator(".rvm-top .btn").first
        qbtn.click()
        drawer = page.locator(".rv-q.open")
        expect(drawer).to_be_visible()
        check(f"phone: the queue opens as a drawer with focus inside ({lang})", page.evaluate("!!document.activeElement.closest('.rv-q')"))
        page.keyboard.press("Escape")
        expect(drawer).to_have_count(0)
        check(f"phone: Escape closes the drawer and focus goes back ({lang})", page.evaluate("document.activeElement === document.querySelector('.rvm-top .btn')"))
        page.wait_for_timeout(400)  # the slide out, after which the drawer is hidden from keyboard and screen readers
        check(f"phone: the closed drawer is out of reach ({lang})", page.locator(".rv-q").evaluate("e => getComputedStyle(e).visibility") == "hidden")
        qbtn.click()
        second = page.locator(".rv-q.open .rv-qi").nth(1)
        second.click()
        expect(page.locator(".rv-q.open")).to_have_count(0)
        check(f"phone: choosing an invoice closes the drawer and opens it ({lang})", "2" in page.locator(".rvm-top .muted.small").inner_text())
        # Show on invoice opens the Document tab
        page.evaluate("location.hash = '#/review'")
        page.locator(".rv-qi").count()  # the list stays in the DOM inside the closed drawer
        first = api(page, "GET", "/review/queue")["body"]
        pdf = next(i["id"] for i in first if i["filename"] == "inv-090.pdf")
        page.evaluate(f"location.hash = '#/review/{pdf}'")
        page.wait_for_selector(".rv-verdict .rv-show .btn")
        page.locator(".rv-verdict .rv-show .btn").click()
        expect(page.locator("#rv-tab-document[aria-selected=true]")).to_have_count(1)
        expect(page.locator(".rv-doc .pg .hl")).to_have_count(1, timeout=5000)
        check(f"phone: Show on invoice opens the Document tab with the ring ({lang})", True)
    page.evaluate("localStorage.setItem('id-lang', 'en'); location.hash = '#/dashboard'; location.reload()")
    page.wait_for_selector(".tiles")
    tops = page.evaluate("() => [...document.querySelectorAll('.tiles > *')].map(e => Math.round(e.getBoundingClientRect().top))")
    check("phone: dashboard tiles two by two", len(tops) == 4 and tops[0] == tops[1] and tops[2] == tops[3] and tops[2] > tops[0], str(tops))
    check("phone: nothing scrolls sideways on the dashboard", page.evaluate("document.documentElement.scrollWidth") <= 390)


def vendors_and_risk(page: Page) -> None:
    """The Vendors page lists the demo vendor master in Arabic; a changed IBAN is marked high risk in the queue and the
    run detail; a seller can be linked to a vendor in one click; a malformed IBAN is refused with a message."""
    sign_in(page, lang="ar")
    load_samples(page, ["inv-083.txt", "inv-086.txt"])
    page.evaluate("location.hash = '#/vendors'")
    rows = page.locator("table").first.locator("tbody tr")
    expect(rows.first).to_be_visible()
    check("Vendors page lists the vendor master", rows.count() >= 13, rows.count())
    iban = page.locator("table").first.locator("tbody tr td.num bdi").nth(1)
    check("IBAN reads left-to-right in Arabic", iban.evaluate("e => getComputedStyle(e).direction") == "ltr")
    page.get_by_role("button", name="إضافة مورد").click()
    page.locator(".modal input").first.fill("Test Vendor")
    page.locator(".modal input").nth(4).fill("SA00 1234")
    page.locator(".modal .btn.primary").click()
    expect(page.locator(".modal .notice.err")).to_be_visible()
    check("A malformed IBAN is refused with a message", "IBAN" in page.locator(".modal .notice.err").inner_text())
    page.keyboard.press("Escape")
    page.evaluate("location.hash = '#/review'")
    expect(page.locator(".rv-qi").first).to_be_visible()
    check("Changed IBAN is marked high risk in the queue", page.locator(".rv-qi .rv-risk").count() == 1)
    page.locator(".rv-qi", has=page.locator(".rv-risk")).click()
    expect(page.locator(".rv-ck.high")).to_be_visible()
    check("Run detail shows the high-risk check", page.locator(".rv-ck.high .rv-risk").count() == 1)
    open_tab(page, "timeline")
    check("Run detail shows the PO", page.locator(".po-line").count() == 1)
    page.locator(".rv-qi", has_not=page.locator(".rv-risk")).click()
    open_tab(page, "timeline")
    link = page.get_by_role("button", name="ربط بالمورد").first
    expect(link).to_be_visible()
    link.click()
    expect(page.locator(".vm .pill.s-approved")).to_be_visible()
    check("Link to vendor matches the seller", "اسم مرتبط" in page.locator(".vm").first.inner_text())


def demo_start(page: Page) -> None:
    """An empty database greets a first visitor in Arabic; the sample set gives a mix, not a wall of red; the source
    filter and the demo note are there; Settings resets the demo after a confirm step."""
    sign_in(page, lang="ar")
    api(page, "POST", "/admin/reset", {})
    page.reload()
    expect(page.locator(".welcome")).to_be_visible()
    check("Demo note is shown", page.locator(".demo-note").count() == 1)
    check("Demo note says the history is spread over 90 days", "90" in page.locator(".demo-note").inner_text())
    check("Welcome card reads right-to-left", page.locator(".welcome").evaluate("e => getComputedStyle(e).direction") == "rtl")
    page.get_by_role("button", name="تحميل فواتير نموذجية").click()
    expect(page.locator(".strip")).to_be_visible(timeout=20000)
    page.wait_for_function("document.querySelectorAll('.hbar.bad').length > 0", timeout=20000)
    for _ in range(120):  # the sample history is read one invoice at a time
        s = api(page, "GET", "/stats", None)["body"]
        if s["by_status"]["queued"] + s["by_status"]["processing"] == 0:
            break
        time.sleep(0.5)
    b = s["by_status"]
    check("Sample set is a mix with a history", b["needs_review"] == 6 and b["approved"] > 11 and b["approved_human"] > 0
          and b["rejected"] + b["rejected_human"] > 3, b)
    check("Sample history covers 90 days", api(page, "GET", "/stats?days=90", None)["body"]["period"]["current"]["received"] == s["total"])
    check("Top rejection reasons are listed", page.locator(".hbar.bad").count() >= 2)
    check("Activity feed lists what people did", page.locator(".feed li").count() >= 2)
    page.locator(".page-head .seg").last.locator("button").nth(1).click()
    expect(page.locator("main .empty h3")).to_contain_text("لا توجد عمليات تقييم", timeout=10000)
    check("Evaluation source starts empty", page.locator(".strip").count() == 0)
    page.evaluate("location.hash = '#/settings'")
    page.get_by_role("button", name="إعادة ضبط البيانات التجريبية").click()
    expect(page.locator(".modal")).to_be_visible()
    page.locator(".modal .btn.danger").click()
    expect(page.locator(".modal")).to_have_count(0)
    check("Reset clears the runs", api(page, "GET", "/stats", None)["body"]["total"] == 0)
    page.evaluate("location.hash = '#/dashboard'")
    expect(page.locator(".welcome")).to_be_visible()


def run_timeline(page: Page) -> None:
    """Run detail: a timeline from received to the reviewer's decision, with the corrected field named, in both languages;
    the technical trace folds away."""
    sign_in(page)
    load_samples(page, ["inv-003.txt", "inv-013.txt", "inv-016.pdf", "inv-089.txt"])
    waiting = api(page, "GET", "/runs?status=needs_review")["body"]["items"]
    check("timeline: a sample waits for review", bool(waiting))
    if not waiting:
        return
    rid = waiting[0]["id"]
    api(page, "POST", f"/runs/{rid}/review", {"decision": "approve", "note": "checked by phone", "edits": {"invoice_number": "UI-CHECK-1"}})
    page.evaluate(f"location.hash = '#/runs/{rid}'; location.reload()")
    page.wait_for_selector(".tl li")
    items = page.locator(".tl li")
    # names sit in direction isolates (U+2068 ... U+2069); drop them to compare the words
    text = [items.nth(i).inner_text().replace("⁨", "").replace("⁩", "") for i in range(items.count())]
    check("timeline: starts with received and ends with the reviewer", text[0].startswith("Received from") and "Approved by demo-admin" in text[-1], str(text))
    check("timeline: says which reader and which rules version", any("Read by" in x for x in text) and any("rules version" in x for x in text), str(text))
    check("timeline: names the corrected field", "Corrected: Invoice number" in text[-1], text[-1])
    check("timeline: steps carry a time", page.locator(".tl li time[datetime]").count() == items.count())
    check("timeline: the technical trace is folded", page.locator("details.trace-more").get_attribute("open") is None)
    page.evaluate(f"localStorage.setItem('id-lang', 'ar'); location.hash = '#/runs/{rid}'; location.reload()")
    page.wait_for_selector(".tl li")
    rail = page.evaluate("""() => { const l = document.querySelector('.tl li'), s = getComputedStyle(l, '::before');
        return [getComputedStyle(l).direction, parseFloat(s.right), parseFloat(s.left)]; }""")
    check("timeline: right to left in Arabic, rail on the right", rail[0] == "rtl" and rail[1] < 0, str(rail))
    last = page.locator(".tl li").last.inner_text()
    check("timeline: Arabic wording", "اعتمدها" in last and "رقم الفاتورة" in last, last)


def wrongly_built_qr(page: Page) -> None:
    """A text invoice whose QR lengths count letters: the verdict and the copilot say what is wrong with the QR in the
    check's own words, and the values read from it show in the Fields tab and the run detail with the note."""
    sign_in(page)
    # made-up payload: tag 1's length counts the 11 letters of the seller name, which is 21 bytes in UTF-8
    payload = "AQvZhdmC2YfZiSDYp9mE2YbYrtmE2KkCDzMwMDAwMDAwMDAwMDAwMwMUMjAyNi0xMi0wN1QxMDozMDowMFoEBjExNS4wMAUFMTUuMDA="
    rid = upload_text(page, "qr-letters.txt", "TAX INVOICE\nInvoice No: UIC-2026-0002\nIssue Date: 2026-10-01\nDue Date: 2026-11-01\n"
                      "Seller: Acme Trading\nSeller VAT No: 300000000000003\nBuyer: Beta Foods\nCurrency: SAR\n\n"
                      "Subtotal: 1,000.00 SAR\nVAT (15%): 150.00 SAR\nTotal (including VAT): 1,150.00 SAR\n"
                      f"QR: {payload}\n")
    page.wait_for_timeout(600)
    check("QR built wrongly: the invoice waits for review", api(page, "GET", f"/runs/{rid}")["body"]["status"] == "needs_review")
    page.evaluate(f"location.hash = '#/review/{rid}'")
    page.wait_for_selector(".rv-decide")
    verdict = page.locator(".rv-verdict").inner_text()
    check("QR built wrongly: the verdict says the lengths count letters", "counts letters" in verdict and "printed" not in verdict, verdict)
    open_tab(page, "fields")
    qr = page.locator(".qr-list")
    expect(qr).to_be_visible()
    check("QR built wrongly: Fields tab shows the recovered values with the note",
          "مقهى النخلة" in qr.inner_text() and page.get_by_text("Read from a wrongly built QR code").count() == 1, qr.inner_text())
    open_tab(page, "copilot")
    investigate_rule_based(page)
    expect(page.locator(".cp-rec")).to_be_visible()
    text = page.locator(".cp-findings").first.inner_text()
    check("QR built wrongly: the copilot reason says the QR is not built correctly",
          "The QR code is not built correctly" in text and "agree" not in text, text)
    page.evaluate(f"location.hash = '#/runs/{rid}'")
    expect(page.locator(".qr-list")).to_be_visible()
    check("QR built wrongly: the run detail shows the values and the note",
          page.get_by_text("Read from a wrongly built QR code").count() == 1)


def copilot_panel(page: Page) -> None:
    """Review copilot: the rule-based mode suggests with evidence and steps, changes no status, shows in the timeline and
    in Arabic; a viewer sees it without the button; Gemini mode (answered here by a stand-in, no network) shows its own
    summary and model, and only that request carries the key."""
    sign_in(page)
    load_samples(page, ["inv-083.txt", "inv-086.txt"])
    items = api(page, "GET", "/runs?status=needs_review")["body"]["items"]
    rid = next((r["id"] for r in items if r["filename"] == "inv-083.txt"), None)
    check("copilot: the changed-IBAN sample waits for review", rid is not None)
    if rid is None:
        return
    page.evaluate(f"location.hash = '#/review/{rid}'; location.reload()")
    open_tab(page, "copilot")
    if server_engine(page) != "graph":   # under the graph engine the suggestion is already there
        expect(page.locator(".copilot")).to_contain_text("No suggestion yet")
    check("copilot: no Gemini button without a Gemini key", page.get_by_role("button", name="Investigate with Gemini").count() == 0)
    investigate_rule_based(page)
    expect(page.locator(".cp-rec")).to_contain_text("Suggests finding out more")   # a changed IBAN: verify, not reject
    check("copilot: labels the mode", page.locator(".cp-mode").inner_text().strip() == "Rule-based")
    check("copilot: explains the IBAN with the vendor master", "IBAN on the invoice" in page.locator(".cp-findings").first.inner_text())
    check("copilot: the summary is a suggestion", page.locator(".cp-summary").inner_text().startswith("I suggest"), page.locator(".cp-summary").inner_text())
    heads = page.locator(".copilot h3.sec-title").all_inner_texts()
    check("copilot: Reasons first, then Context", heads == ["Reasons", "Context"], str(heads))
    check("copilot: each item carries a source label, not a tool name",
          page.locator(".copilot .cp-src").first.inner_text() == "IBAN history" and "iban_history" not in page.locator(".copilot").inner_text())
    check("copilot: the weak fact is under Context", "Known vendor" in page.locator(".cp-context").inner_text()
          and "Known vendor" not in page.locator("#cp-reasons + .cp-findings").inner_text())
    n = int(re.search(r"\((\d+)\)", page.locator(".cp-steps summary").inner_text())[1])
    page.locator(".cp-steps summary").click()
    check("copilot: shows the steps it took", n >= 3 and page.locator(".cp-steps li").count() == n)
    check("copilot: the invoice still waits for a person", api(page, "GET", f"/runs/{rid}")["body"]["status"] == "needs_review")
    log = api(page, "GET", "/audit?action=agent")["body"]
    runs_of_copilot = 2 if server_engine(page) == "graph" else 1   # under the graph engine it also ran once on upload
    check("copilot: every step is in the audit log as agent:rules",
          sum(a["actor"] == "agent:rules" and a["action"] == "agent.step" and a["target"] == str(rid) for a in log) == n * runs_of_copilot
          and any(a["action"] == "agent.propose" for a in log))
    expect(page.locator(".rv-decide").get_by_role("button", name="Approve")).to_be_visible()
    page.evaluate(f"location.hash = '#/runs/{rid}'")
    expect(page.locator(".tl li").last).to_contain_text("suggested: find out more")

    page.evaluate(f"localStorage.setItem('id-lang', 'ar'); location.hash = '#/review/{rid}'; location.reload()")
    open_tab(page, "copilot")
    expect(page.locator(".cp-rec")).to_contain_text("يقترح التحقق أكثر")
    text = page.locator(".cp-findings").first.inner_text()
    check("copilot: findings in Arabic", "الآيبان" in text and "IBAN on" not in text, text[:120])
    check("copilot: right to left in Arabic", page.evaluate("getComputedStyle(document.querySelector('.copilot')).direction") == "rtl")
    check("copilot: Arabic summary, headings and source labels",
          page.locator(".cp-summary").inner_text().startswith("أقترح") and page.locator(".copilot h3.sec-title").all_inner_texts() == ["الأسباب", "السياق"]
          and page.locator(".copilot .cp-src").first.inner_text() == "سجل الآيبان")

    page.evaluate("localStorage.removeItem('id-token')")   # back to the role screen
    sign_in(page, "viewer")
    page.evaluate(f"location.hash = '#/review/{rid}'")
    open_tab(page, "copilot")
    expect(page.locator(".cp-rec")).to_be_visible()
    check("copilot: a viewer sees the suggestion but cannot investigate", page.locator(".copilot button.btn").count() == 0)

    page.evaluate("localStorage.removeItem('id-token')")
    sign_in(page)
    page.evaluate("sessionStorage.setItem('id-llm-key-gemini', 'FAKE-UI-KEY'); localStorage.setItem('id-llm-provider', 'gemini')")
    keys: list = []
    page.on("request", lambda r: keys.append((r.url, r.headers.get("x-llm-key"))) if "/api/" in r.url else None)
    fake = {"id": 999, "run_id": rid, "mode": "gemini", "model": "gemini-ui-check", "recommendation": "hold",
            "summary": {"en": "I suggest holding until the vendor confirms the new bank account.", "ar": "أقترح تعليق القرار إلى أن يؤكد المورّد الحساب البنكي الجديد."},
            "reasons": [{"source": "iban_history", "en": "The IBAN differs from the vendor master.", "ar": "الآيبان يختلف عن سجل المورّدين."}],
            "context": [{"source": "vendor_history", "en": "One earlier invoice was rejected.", "ar": "رُفضت فاتورة سابقة واحدة."},
                        {"source": "guidance", "en": "The IBAN check compares against the vendor master.", "ar": "يقارن فحص الآيبان بسجل المورّدين."}],
            "finished": True, "tokens_in": 1200, "tokens_out": 90,
            "requested_by": "demo-admin", "created_at": "2026-11-10T10:00:00+00:00",
            "steps": [{"n": 1, "tool": "get_invoice", "args": {"id": rid}, "ok": True, "ms": 3, "result": {"code": "invoice", "failed": 1}},
                      {"n": 2, "tool": "search_guidance", "args": {}, "ok": True, "ms": 5, "result": {"code": "guidance", "count": 3, "rules": 1, "pdf": 2}}]}
    page.route(f"**/api/runs/{rid}/investigate", lambda route: route.fulfill(status=200, json=fake))
    page.evaluate(f"location.hash = '#/review/{rid}'; location.reload()")
    open_tab(page, "copilot")
    page.get_by_role("button", name="Investigate with Gemini").click()
    expect(page.locator(".cp-summary")).to_contain_text("I suggest holding")
    expect(page.locator("#cp-reasons + .cp-findings .cp-src")).to_have_text("IBAN history")  # the lists render after the summary
    # the earlier rule-based suggestion also cites IBAN history, so wait for the Gemini context item itself
    expect(page.locator(".cp-context")).to_contain_text("One earlier invoice was rejected", timeout=5000)
    check("copilot: Gemini items show their source label and sit under Reasons and Context",
          page.locator("#cp-reasons + .cp-findings .cp-src").inner_text() == "IBAN history"
          and "One earlier invoice was rejected" in page.locator(".cp-context").inner_text())
    labels = page.locator(".cp-context .cp-src").all_inner_texts()
    check("copilot: a guidance item is labelled Guidance, not Invoice", "Guidance" in labels and "Invoice" not in labels, str(labels))
    page.locator(".cp-steps summary").first.click()
    check("copilot: the guidance search step has its own label and counts",
          page.locator(".cp-steps").first.inner_text().count("Searched the guidance") == 1 and "3 passages found (1 from the desk's rules, 2 from ZATCA guidance)" in page.locator(".cp-steps").first.inner_text())
    check("copilot: Gemini mode and model are labelled", "Gemini" in page.locator(".cp-mode").inner_text() and "gemini-ui-check" in page.locator(".cp-mode").inner_text())
    with_key = [u for u, k in keys if k]
    check("copilot: only the Gemini request carries the key", with_key == [f"{BASE}/api/runs/{rid}/investigate"], str(with_key))
    page.unroute_all(behavior="ignoreErrors")


def ask_the_rules(page: Page) -> None:
    """Ask the rules (Rules page): an answer with quoted, cited passages in two groups, the refusal state, the disclaimer,
    keyboard use end to end, and the link from the review copilot. Uses only the rules corpus, so it needs no PDFs."""
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    sign_in(page, "viewer")
    page.evaluate("location.hash = '#/rules'")
    box = page.locator(".ask input[type=search]")
    expect(box).to_be_visible()
    check("ask: the disclaimer is there before any question", page.locator(".ask-disclaimer").inner_text().strip() == "Guidance, not legal advice.")
    # keyboard only: focus the box, type, Enter
    box.focus()
    page.keyboard.type("What does the VAT rate check do?")
    page.keyboard.press("Enter")
    expect(page.locator(".ask-card").first).to_be_visible()
    groups = page.locator(".ask-group h3").all_inner_texts()
    check("ask: results are grouped, the desk's rules first", groups[:1] == ["Invoice Desk rules"], str(groups))
    card = page.locator(".ask-card").first
    text = card.inner_text()
    check("ask: a card names the document and the section", "Invoice Desk rules" in text and "vat_rate" in text, text[:200])
    check("ask: the quoted snippet has matched words marked", page.locator(".ask-quote mark").count() >= 1)
    quote = card.locator(".ask-quote").inner_text()
    check("ask: the snippet says what the check does", "VAT" in quote, quote[:160])
    check("ask: a count is announced", re.search(r"\d+ passages found", page.locator(".ask-count").inner_text()) is not None)
    # Tab from the box reaches Ask, then the card's buttons; Enter on "Copy citation" copies it
    got = ""
    for _ in range(8):
        page.keyboard.press("Tab")
        got = page.evaluate("document.activeElement.textContent.trim()")
        if got == "Copy citation":
            break
    check("ask: Tab reaches Copy citation", got == "Copy citation", got)
    check("ask: the focused button shows a focus ring", page.evaluate("getComputedStyle(document.activeElement).outlineStyle") != "none")
    page.keyboard.press("Enter")
    expect(page.locator(".toast")).to_contain_text("Citation copied")
    copied = page.evaluate("navigator.clipboard.readText()")
    check("ask: the copied citation names the section", "vat_rate" in copied, copied)
    check("ask: the disclaimer is still shown with results", page.locator(".ask-disclaimer").is_visible())

    box.fill("How do I cook rice?")
    box.press("Enter")
    expect(page.locator(".ask-none")).to_have_text("Nothing relevant found in the guidance")
    check("ask: the refusal shows no cards and no groups", page.locator(".ask-card").count() == 0 and page.locator(".ask-group").count() == 0)
    box.press("Escape")
    check("ask: Escape clears the question", box.input_value() == "")
    check("ask: the question text is not in the audit log",
          not any("cook" in (a.get("detail") or "") for a in api(page, "GET", "/audit?action=guidance")["body"]))

    # the copilot card links here and puts the cursor in the box
    page.evaluate("localStorage.removeItem('id-token')")   # back to the role screen
    sign_in(page, "admin")
    load_samples(page, ["inv-083.txt"])
    rid = api(page, "GET", "/runs?status=needs_review")["body"]["items"][0]["id"]
    page.evaluate(f"location.hash = '#/review/{rid}'; location.reload()")
    open_tab(page, "copilot")
    page.locator(".copilot").get_by_role("button", name="Search the guidance").click()
    expect(page.locator(".ask input[type=search]")).to_be_focused()
    check("ask: the copilot link opens the Rules page with the box focused", page.evaluate("location.hash").startswith("#/rules"))


def ask_the_rules_arabic(page: Page) -> None:
    """Ask the rules in Arabic: the cards and the quote read right to left, the disclaimer is the agreed Arabic wording, and
    an English question in the Arabic portal lays its results out left to right (direction follows the question's script)."""
    sign_in(page, "reviewer", "ar")
    page.evaluate("location.hash = '#/rules'")
    box = page.locator(".ask input[type=search]")
    expect(box).to_be_visible()
    check("ask (ar): the disclaimer wording", page.locator(".ask-disclaimer").inner_text().strip() == "إرشادات وليست استشارة قانونية")
    box.fill("ماذا يفعل فحص نسبة الضريبة؟")
    box.press("Enter")
    expect(page.locator(".ask-card").first).to_be_visible()
    check("ask (ar): the results block follows the question's script (right to left)",
          page.evaluate("getComputedStyle(document.querySelector('.ask-results')).direction") == "rtl")
    check("ask (ar): the cards read right to left", page.evaluate("getComputedStyle(document.querySelector('.ask-card')).direction") == "rtl")
    quote = page.locator(".ask-quote").first
    check("ask (ar): the quoted rule text is Arabic and right to left",
          re.search(r"[؀-ۿ]", quote.inner_text()) is not None and quote.evaluate("e => getComputedStyle(e).direction") == "rtl", quote.inner_text()[:120])
    check("ask (ar): matched words are marked", page.locator(".ask-quote mark").count() >= 1)
    check("ask (ar): group names are Arabic", page.locator(".ask-group h3").first.inner_text() == "قواعد مكتب الفواتير", page.locator(".ask-group h3").all_inner_texts().__str__())
    # logical layout: the quote's accent bar is on the right edge of the quote in right to left
    bar = quote.evaluate("e => { const s = getComputedStyle(e); return [s.borderRightWidth, s.borderLeftWidth]; }")
    check("ask (ar): the quote's bar is on the starting (right) edge", bar[0] == "3px" and bar[1] == "0px", str(bar))
    box.fill("How do I cook rice?")
    box.press("Enter")
    expect(page.locator(".ask-none")).to_have_text("لم يتم العثور على شيء ذي صلة في الإرشادات")
    box.fill("What does the VAT rate check do?")
    box.press("Enter")
    expect(page.locator(".ask-card").first).to_be_visible()
    check("ask (ar): an English question lays its results out left to right",
          page.evaluate("getComputedStyle(document.querySelector('.ask-results')).direction") == "ltr")
    box.fill("")
    check("ask (ar): the Ask button is off with an empty question", page.get_by_role("button", name="اسأل", exact=True).is_disabled())


def copilot_evaluation(page: Page) -> None:
    """Evaluation page: the copilot's three figures (agreement on what it could read, deferral rate, unsafe approve
    suggestions) and the synthetic-samples wording, in English and Arabic."""
    sign_in(page)
    started = api(page, "POST", "/evaluation/run", {"mode": "rules"})
    check("copilot evaluation: the run started", started["status"] == 200 and bool(started["body"]), str(started))
    # done means the job finished and the results are stored; wait for the results themselves
    data = None
    for _ in range(90):
        rules = (api(page, "GET", "/evaluation")["body"] or {}).get("rules")
        if rules and rules.get("copilot"):
            data = rules["copilot"]
            break
        page.wait_for_timeout(1000)
    check("copilot evaluation: results were stored", data is not None)
    if data is None:
        return
    page.evaluate("location.hash = '#/evaluation'; location.reload()")
    panel = page.locator(".panel", has_text="Review copilot, rule-based")
    expect(panel).to_be_visible()
    facts = panel.locator(".fact")
    check("copilot evaluation: exactly three headline figures", facts.count() == 3, str(facts.count()))
    text = panel.inner_text()
    check("copilot evaluation: agreement is labelled as being on the items it could read", "on the items it could read" in text)
    check("copilot evaluation: deferral rate with its count", "deferred" in text and f"{data['deferred']} of {data['count']} items" in text)
    check("copilot evaluation: unsafe approve suggestions", facts.nth(2).locator("b").inner_text() == str(data["unsafe_approves"]))
    check("copilot evaluation: worded as synthetic samples only", "synthetic samples only" in text and "counted as deferred, not as wrong" in text)
    agreed = sum(1 for r in data["rows"] if r["agree"] and not r["deferred"])
    total = panel.locator(".total-row").inner_text()
    headline = facts.nth(0).locator("b").inner_text()
    check("copilot evaluation: the headline says how many agreed of how many it could read",
          f"{agreed} of {data['answered']} agree" in facts.nth(0).inner_text() and f"not counted: {data['deferred']} deferred" in facts.nth(0).inner_text())
    check("copilot evaluation: the table's All items row is the same figure as the headline",
          f"{agreed} of {data['answered']} ({headline})" in total.replace("\t", " ").replace("\n", " "), f"{headline!r} vs {total!r}")
    panel.get_by_role("button", name=re.compile(r"^Show the \d+ deferred item")).click()
    first = panel.locator("table").last.locator("tbody tr").first.inner_text()
    check("copilot evaluation: a deferred item shows what the copilot said", "I suggest" in first, first[:120])
    page.evaluate("localStorage.setItem('id-lang', 'ar'); location.reload()")
    panel = page.locator(".panel", has_text="مساعد المراجعة، بالقواعد")
    expect(panel).to_be_visible()
    ar = panel.inner_text()
    check("copilot evaluation: Arabic figures and wording", "مؤجَّلة" in ar and "عينات مصطنعة فقط" in ar and "في الفواتير التي استطاع قراءتها" in ar, ar[:200])
    check("copilot evaluation: Arabic has no English figure labels", "deferred" not in ar and "could read" not in ar)


def _frame(page: Page) -> Image.Image:
    """The viewport, shrunk 8x with a box filter: text edges average away, a soft light does not."""
    im = Image.open(io.BytesIO(page.screenshot())).convert("RGB")
    return im.resize((im.width // 8, im.height // 8), Image.BOX)


def _changed(a: Image.Image, b: Image.Image, level: int, mask: Image.Image | None = None) -> float:
    """Share of the frame (or of the white part of `mask`) whose colour moved by at least `level` (of 255)."""
    h = ImageChops.difference(a, b).convert("L").histogram(mask)
    return sum(h[level:]) / max(1, sum(h))


def _ground(page: Page, size: tuple[int, int]) -> Image.Image:
    """A mask of the page ground at the shrunk frame's size: white where no opaque pane covers it (review screen)."""
    rects = page.evaluate("[...document.querySelectorAll('.rv > *')].map(e => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; })")
    mask = Image.new("L", size, 255)
    for x0, y0, x1, y1 in rects:
        mask.paste(0, (int(x0 // 8) - 1, int(y0 // 8) - 1, int(x1 // 8) + 2, int(y1 // 8) + 2))
    return mask


def ambient_light(page: Page) -> None:
    """The ambient light is on screen and visibly moving (in both themes, on the dashboard and the review screen), and
    stands still under reduced motion. It once ran at a strength and speed nobody could see, so this measures pixels:
    the page with the light against the page without it, and two frames two seconds apart."""
    sign_in(page)
    load_samples(page, ["inv-003.txt", "inv-016.pdf", "inv-089.txt"])
    for theme in ("light", "dark"):
        # the review screen's light is the calm one (0.6x, slower) and never behind its three opaque panes, so there it is
        # measured on the ground the panes leave (the rail and the gutters), with a step of 2 levels, not 3
        for where, visible_min, moving_min, step in (("dashboard", 0.04, 0.01, 3), ("review", 0.04, 0.01, 2)):
            page.evaluate(f"localStorage.setItem('id-theme', '{theme}'); location.hash = '#/{where}'; location.reload()")
            page.wait_for_selector(".amb i")
            if where == "review":
                page.wait_for_selector(".rv-panel")
            page.mouse.move(2, 600)
            page.wait_for_timeout(1200)  # let the page settle in; the light itself starts mid-drift
            first = _frame(page)
            mask = _ground(page, first.size) if where == "review" else None
            of = "of the ground" if mask else "of the frame"
            page.wait_for_timeout(2000)
            moving = _changed(first, _frame(page), step, mask)
            check(f"ambient light moves over 2 s ({where}, {theme})", moving >= moving_min, f"{moving:.4f} {of} changed, want {moving_min}")
            page.evaluate("document.getAnimations().forEach(a => a.pause())")
            with_light = _frame(page)
            page.evaluate("document.querySelector('.amb').style.visibility = 'hidden'")
            shown = _changed(with_light, _frame(page), 6, mask)
            check(f"ambient light is visible, not hidden behind opaque surfaces ({where}, {theme})", shown >= visible_min, f"{shown:.4f} {of} lit, want {visible_min}")
    page.emulate_media(reduced_motion="reduce")
    page.evaluate("localStorage.setItem('id-theme', 'light'); location.hash = '#/dashboard'; location.reload()")
    page.wait_for_selector(".amb i")
    page.wait_for_timeout(800)
    first = _frame(page)
    page.wait_for_timeout(1500)
    check("ambient light stands still under reduced motion", _changed(first, _frame(page), 2) == 0)
    page.emulate_media(reduced_motion="no-preference")


def hover_motion(page: Page) -> None:
    """Buttons lift with the pointer glow and primary buttons pass a sheen; sidebar items and chips respond too."""
    sign_in(page)
    load_samples(page, ["inv-003.txt"])
    page.evaluate("location.hash = '#/dashboard'; location.reload()")
    up = page.locator(".btn.primary", has_text="Upload invoices")
    expect(up).to_be_visible()
    page.mouse.move(2, 600)
    page.wait_for_timeout(300)
    box = up.bounding_box()
    page.mouse.move(box["x"] + 20, box["y"] + box["height"] / 2)
    page.wait_for_timeout(250)
    got = up.evaluate("e => [getComputedStyle(e).transform, getComputedStyle(e, '::before').opacity, getComputedStyle(e, '::after').animationName]")
    check("Upload invoices button lifts, glows and passes a sheen on hover", got[0].endswith("-1.5)") and float(got[1]) > 0 and got[2] == "sheen", str(got))
    item = page.locator(".nav button", has_text="Upload invoices")
    item.hover()
    page.wait_for_timeout(400)
    check("sidebar item glows under the pointer", float(item.evaluate("e => getComputedStyle(e, '::after').opacity")) > 0)
    foot = page.locator(".side-foot .btn").first
    foot.hover()
    page.wait_for_timeout(250)
    check("sidebar footer button lifts on hover", foot.evaluate("e => getComputedStyle(e).transform").endswith("-1.5)"))


_GLOW = "e => { const s = getComputedStyle(e, '%s'); const m = new DOMMatrix(s.transform); return [m.e, m.f, parseFloat(s.opacity)]; }"


def pointer_glow(page: Page) -> None:
    """The soft glow follows the pointer over a dashboard tile, a card, a queue row and the Upload invoices button: its
    position changes between frames and the pixels under it change. It once worked only on buttons, because the cards
    were never given the class the mock added with a script. Off under reduced motion and under the Settings switch."""
    sign_in(page)
    load_samples(page, ["inv-003.txt", "inv-016.pdf", "inv-089.txt"])
    page.evaluate("localStorage.setItem('id-theme', 'light'); location.hash = '#/dashboard'; location.reload()")
    expect(page.locator(".tile").first).to_be_visible()
    page.wait_for_timeout(1800)  # figures count up and bars grow once, then stand still
    targets = {
        "dashboard tile": page.locator(".tile").first,
        "card": page.locator(".panel:not(.tile):not(.flush)").nth(0),
        "queue row": page.locator(".wl li").first,
        "Upload invoices button": page.locator(".btn.primary", has_text="Upload invoices"),
        "sidebar nav item": page.locator(".nav button:not([aria-current])").first,
    }
    pseudo = {"sidebar nav item": "::after"}

    def probe(items: dict) -> None:
        for name, loc in items.items():
            expect(loc).to_be_visible()
            loc.scroll_into_view_if_needed()
            page.mouse.move(2, 700)
            page.wait_for_timeout(450)
            box = loc.bounding_box()
            clip = {"x": box["x"], "y": box["y"], "width": box["width"], "height": box["height"]}
            rest = Image.open(io.BytesIO(page.screenshot(clip=clip))).convert("RGB")
            seen = []
            for fx in (0.2, 0.8):
                page.mouse.move(box["x"] + box["width"] * fx, box["y"] + box["height"] * 0.5, steps=6)
                page.wait_for_timeout(450)  # the opacity fades in over 320 ms
                seen.append((loc.evaluate(_GLOW % pseudo.get(name, "::before")), Image.open(io.BytesIO(page.screenshot(clip=clip))).convert("RGB")))
            (a, shot_a), (b, shot_b) = seen
            check(f"pointer glow: the {name} shows the glow under the pointer", a[2] > 0 and b[2] > 0, f"opacity {a[2]} / {b[2]}")
            check(f"pointer glow: the {name} glow moves with the pointer", abs(b[0] - a[0]) >= box["width"] * 0.4 - 6, f"x {a[0]:.0f} -> {b[0]:.0f}, box {box['width']:.0f} wide")
            check(f"pointer glow: the {name} pixels change as it moves", ImageChops.difference(shot_a, shot_b).getbbox() is not None and ImageChops.difference(rest, shot_a).getbbox() is not None)

    probe(targets)
    page.evaluate("location.hash = '#/runs'")
    expect(page.locator("tbody tr.rowglow").first).to_be_visible()
    probe({"table row": page.locator("tbody tr.rowglow").first})
    page.evaluate("location.hash = '#/dashboard'")
    expect(page.locator(".tile").first).to_be_visible()
    page.wait_for_timeout(1800)  # the figures count up again

    # off under the device setting and under the Settings switch: the glow layer stays invisible and stays put
    for how in ("device setting", "Settings switch"):
        if how == "device setting":
            page.emulate_media(reduced_motion="reduce")
        else:
            page.emulate_media(reduced_motion="no-preference")
            page.evaluate("document.documentElement.dataset.motion = 'reduce'")
        for name in ("dashboard tile", "Upload invoices button"):
            name_ = name
            loc = targets[name_]
            loc.scroll_into_view_if_needed()
            page.mouse.move(2, 700)
            page.wait_for_timeout(200)
            box = loc.bounding_box()
            page.mouse.move(box["x"] + box["width"] * 0.3, box["y"] + box["height"] / 2, steps=4)
            page.wait_for_timeout(450)
            got = loc.evaluate(_GLOW % "::before")
            check(f"pointer glow: the {name_} has no glow under the {how}", got[2] == 0, f"opacity {got[2]}")
    page.evaluate("delete document.documentElement.dataset.motion")
    page.emulate_media(reduced_motion="no-preference")


def review_glow(page: Page) -> None:
    """The glow also follows the pointer on the review screen: a queue row and the Approve button, and it is right again
    after the queue pane scrolls under a pointer that has not moved (the row now under it must glow where the pointer is)."""
    sign_in(page)
    load_samples(page, ["inv-006.txt", "inv-012.txt", "inv-019.txt", "inv-009.txt", "inv-020.txt", "inv-021.txt"])
    page.set_viewport_size({"width": 1360, "height": 330})
    page.evaluate("location.hash = '#/review'; location.reload()")
    page.wait_for_selector(".rv-qi")
    page.wait_for_timeout(900)  # the panes settle in once

    row = page.locator(".rv-qi").nth(1)
    row.scroll_into_view_if_needed()
    box = row.bounding_box()
    page.mouse.move(box["x"] + box["width"] * 0.2, box["y"] + box["height"] / 2, steps=5)
    page.wait_for_timeout(450)
    a = row.evaluate(_GLOW % "::after")
    page.mouse.move(box["x"] + box["width"] * 0.8, box["y"] + box["height"] / 2, steps=5)
    page.wait_for_timeout(450)
    b = row.evaluate(_GLOW % "::after")
    check("review glow: a queue row glows and follows the pointer", a[2] > 0 and b[2] > 0 and abs(b[0] - a[0]) >= box["width"] * 0.4 - 6, f"{a} {b}")

    approve = page.locator(".rv-decide .btn.approve")
    approve.scroll_into_view_if_needed()
    box = approve.bounding_box()
    page.mouse.move(box["x"] + box["width"] * 0.2, box["y"] + box["height"] / 2, steps=5)
    page.wait_for_timeout(450)
    a = approve.evaluate(_GLOW % "::before")
    page.mouse.move(box["x"] + box["width"] * 0.8, box["y"] + box["height"] / 2, steps=5)
    page.wait_for_timeout(450)
    b = approve.evaluate(_GLOW % "::before")
    check("review glow: the Approve button glows and follows the pointer", a[2] > 0 and b[2] > 0 and abs(b[0] - a[0]) >= box["width"] * 0.4 - 6, f"{a} {b}")

    # scroll the queue under a still pointer: the row that arrives under it glows at the pointer, not off to the side
    queue = page.locator(".rv-ql")
    qbox = queue.bounding_box()
    px, py = qbox["x"] + qbox["width"] * 0.5, qbox["y"] + qbox["height"] * 0.5
    page.mouse.move(px, py, steps=4)
    page.wait_for_timeout(400)
    room = queue.evaluate("e => e.scrollHeight - e.clientHeight")
    check("review glow: the queue pane can scroll in this window", room > 40, f"{room}px")
    for step in (1, 2):
        page.mouse.wheel(0, 60 if step == 1 else -30)
        page.wait_for_timeout(700)
        hit = page.evaluate("([x, y]) => { const e = document.elementFromPoint(x, y)?.closest('.rv-qi'); if (!e) return null;"
                            " const r = e.getBoundingClientRect(), s = getComputedStyle(e, '::after'), m = new DOMMatrix(s.transform);"
                            " return { x: m.e - (x - r.left), y: m.f - (y - r.top), o: parseFloat(s.opacity) }; }", [px, py])
        check(f"review glow: after scrolling the queue ({step}) the row under the pointer glows at the pointer",
              hit is not None and hit["o"] > 0 and abs(hit["x"]) < 260 and abs(hit["y"]) < 260, str(hit))

    # the other scroll panes: the check list in the panel
    panel = page.locator(".rv-scroll")
    ck = page.locator(".rv-ck").first
    if ck.count() and panel.evaluate("e => e.scrollHeight - e.clientHeight") > 20:
        pbox = panel.bounding_box()
        page.mouse.move(pbox["x"] + pbox["width"] * 0.5, pbox["y"] + 120, steps=4)
        page.wait_for_timeout(300)
        page.mouse.wheel(0, 50)
        page.wait_for_timeout(700)
        hit = page.evaluate("([x, y]) => { const e = document.elementFromPoint(x, y)?.closest('.rv-ck'); if (!e) return null;"
                            " const r = e.getBoundingClientRect(), s = getComputedStyle(e, '::before'), m = new DOMMatrix(s.transform);"
                            " return { x: m.e - (x - r.left), y: m.f - (y - r.top), o: parseFloat(s.opacity) }; }",
                            [pbox["x"] + pbox["width"] * 0.5, pbox["y"] + 120])
        check("review glow: after scrolling the panel a check row glows at the pointer", hit is None or (hit["o"] > 0 and abs(hit["x"]) < 260 and abs(hit["y"]) < 260), str(hit))

    # not on the invoice itself, nor on a text field
    doc = page.locator(".rv-doc").first
    dbox = doc.bounding_box()
    page.mouse.move(dbox["x"] + dbox["width"] / 2, dbox["y"] + 60, steps=4)
    page.wait_for_timeout(300)
    check("review glow: none on the invoice document", page.evaluate("document.querySelectorAll('.rv-doc [style*=\"--gx\"]').length") == 0)

    # reduced motion: no glow on the row
    page.emulate_media(reduced_motion="reduce")
    page.mouse.move(2, 300)
    page.wait_for_timeout(200)
    row = page.locator(".rv-qi").first
    box = row.bounding_box()
    page.mouse.move(box["x"] + box["width"] * 0.3, box["y"] + box["height"] / 2, steps=4)
    page.wait_for_timeout(450)
    check("review glow: none under reduced motion", row.evaluate(_GLOW % "::after")[2] == 0)
    page.emulate_media(reduced_motion="no-preference")


def high_risk_link(page: Page) -> None:
    """The dashboard's high-risk link opens the queue filtered to high risk, with a chip that removes the filter and keeps
    the open invoice, in the address so a refresh keeps it, in Arabic and on a phone."""
    sign_in(page)
    # with nothing waiting there is no link at all
    load_samples(page, ["inv-003.txt"])
    page.evaluate("location.hash = '#/dashboard'; location.reload()")
    page.wait_for_selector(".tile")
    check("high risk: the link is hidden when nothing is high risk", page.locator("button, a", has_text="marked high risk").count() == 0)
    load_samples(page, ["inv-090.pdf", "inv-092.pdf", "inv-006.txt", "inv-012.txt", "inv-019.txt", "inv-009.txt"])
    page.evaluate("location.hash = '#/dashboard'; location.reload()")
    page.wait_for_selector(".tile")
    link = page.locator("button, a", has_text="marked high risk")
    expect(link.first).to_be_visible(timeout=5000)
    link.first.click()
    page.wait_for_function("location.hash.startsWith('#/review')")
    check("high risk: the link opens the filtered queue", "risk=high" in page.evaluate("location.hash"), page.evaluate("location.hash"))
    chip = page.locator(".rv-clear")
    expect(chip).to_have_count(1)
    check("high risk: the chip is at the top of the queue", chip.inner_text().strip() == "High risk only")
    page.wait_for_selector(".rv-decide")
    first = page.locator(".rv-qi[aria-current=true]")
    check("high risk: the first invoice in the filtered queue is open", first.count() == 1 and page.locator(".rv-qi").first.get_attribute("aria-current") == "true")
    open_id = first.locator("xpath=..").get_attribute("data-id")
    page.reload()
    page.wait_for_selector(".rv-clear")
    check("high risk: a refresh keeps the filter", "risk=high" in page.evaluate("location.hash"))
    n_filtered = page.locator(".rv-qi").count()
    page.go_back()
    page.wait_for_timeout(300)
    check("high risk: Back leaves the filtered view", "risk=high" not in page.evaluate("location.hash"))
    page.go_forward()
    page.wait_for_selector(".rv-clear")
    page.locator(".rv-clear").click()
    page.wait_for_timeout(400)
    check("high risk: removing the chip keeps the same invoice open", page.evaluate("location.hash") == f"#/review/{open_id}" and page.locator(".rv-clear").count() == 0, page.evaluate("location.hash"))
    check("high risk: the unfiltered queue is not shorter", page.locator(".rv-qi").count() >= n_filtered)

    # the command bar action goes to the same place
    page.evaluate("location.hash = '#/dashboard'")
    page.wait_for_selector(".tile")
    page.keyboard.press("Control+k")
    page.wait_for_function("document.activeElement.getAttribute('role') === 'combobox'")
    page.keyboard.type("high-risk")
    page.wait_for_timeout(300)
    page.keyboard.press("Enter")
    page.wait_for_function("location.hash.includes('risk=high')")
    page.wait_for_selector(".rv-clear")
    check("high risk: the command bar opens the same filtered queue", page.locator(".rv-clear").count() == 1)

    # Arabic
    page.evaluate("localStorage.setItem('id-lang', 'ar'); location.reload()")
    page.wait_for_selector(".rv-clear")
    check("high risk: the chip is in Arabic", page.locator(".rv-clear").inner_text().strip() == "عالية المخاطر فقط", page.locator(".rv-clear").inner_text())
    page.evaluate("localStorage.setItem('id-lang', 'en')")

    # phone: the drawer shows the chip
    page.set_viewport_size({"width": 390, "height": 800})
    page.evaluate("location.reload()")
    page.wait_for_selector(".rv-decide, .rv-clear", state="attached")
    page.locator("button[aria-controls=rv-queue]").click()
    page.wait_for_timeout(500)
    check("high risk: the chip is in the phone queue drawer", page.locator(".rv-clear").count() == 1 and page.locator(".rv-clear").first.is_visible())


def app_layout(page: Page) -> None:
    """Ctrl+K opens the command bar and returns focus when closed; G then a letter jumps; the review route shows
    the icon rail; on a phone the bottom bar and the sheet work and the sheet is not hidden under the bars."""
    sign_in(page)
    load_samples(page, ["inv-003.txt", "inv-089.txt"])
    page.evaluate("location.hash = '#/dashboard'")
    kbar = page.locator(".kbar")
    kbar.focus()
    page.keyboard.press("Control+k")
    dialog = page.get_by_role("dialog", name="Command bar")
    expect(dialog).to_be_visible()
    check("Ctrl+K opens the command bar with the search focused",
          page.evaluate("document.activeElement.getAttribute('role')") == "combobox")
    page.keyboard.type("rul")
    check("typing filters the command bar", page.locator(".cmdk-item").count() == 1, str(page.locator(".cmdk-item").all_inner_texts()))
    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    check("Escape closes the command bar and focus goes back", page.evaluate("document.activeElement.classList.contains('kbar')"))
    page.keyboard.press("Control+k")
    page.wait_for_function("document.activeElement.getAttribute('role') === 'combobox'")
    page.keyboard.type("rul")
    page.wait_for_timeout(200)
    check("the command bar opens empty again", page.locator(".cmdk-item").count() == 1,
          f"{page.locator('.cmdk-in input').input_value()!r} {page.locator('.cmdk-item').all_inner_texts()}")
    page.keyboard.press("Enter")
    page.wait_for_function("location.hash.startsWith('#/rules')")
    check("Enter opens the chosen page", True)
    page.keyboard.press("Control+k")
    page.wait_for_function("document.querySelectorAll('.cmdk-item').length > 2")
    check("an empty command bar lists invoices waiting", page.locator(".cmdk-group", has_text="Waiting invoices").count() == 1)
    page.keyboard.press("Escape")
    page.locator("body").click(position={"x": 700, "y": 600})
    page.keyboard.press("g")
    page.keyboard.press("n")
    page.wait_for_function("location.hash.startsWith('#/runs')")
    check("G then N jumps to Runs", True)
    page.evaluate("location.hash = '#/review'")
    expect(page.locator(".shell.rail")).to_be_visible()
    check("the review route shows the sidebar as an icon rail", page.locator(".side").bounding_box()["width"] < 100)
    waiting = len(api(page, "GET", "/review/queue", None)["body"])
    check("the rail keeps the waiting count", page.locator(".nav .count").inner_text() == str(waiting), str(waiting))
    page.set_viewport_size({"width": 390, "height": 844})
    page.evaluate("location.hash = '#/dashboard'")
    expect(page.locator(".m-nav")).to_be_visible()
    check("phone: the top bar is replaced by a compact one", page.locator("header.top").count() == 0 or not page.locator("header.top").is_visible())
    page.locator(".m-nav button", has_text="Runs").click()
    page.wait_for_function("location.hash.startsWith('#/runs')")
    page.locator(".m-nav button", has_text="More").click()
    foot = page.locator(".side-foot")
    page.wait_for_timeout(350)
    box = foot.bounding_box()
    hit = page.evaluate("([x, y]) => !!document.elementFromPoint(x, y)?.closest('.side-foot')", [box["x"] + 20, box["y"] + box["height"] / 2])
    check("phone: the sheet's account footer is not hidden under the bottom bar", hit)
    page.locator(".side .nav button", has_text="Settings").click()
    page.wait_for_function("location.hash.startsWith('#/settings')")
    try:
        expect(page.locator(".side-scrim")).to_have_count(0, timeout=2000)
        closed = True
    except AssertionError:
        closed = False
    check("phone: the sheet closes after choosing a page", closed)


_CHART_BOX = """() => { const r = e => { const b = e.getBoundingClientRect(); return { l: b.left, t: b.top, r: b.right, b: b.bottom, h: b.height }; };
    const labels = [...document.querySelectorAll('.oc .dc-axis > span')].filter(e => getComputedStyle(e).display !== 'none').map(r);
    return { labels, chart: r(document.querySelector('.oc')), plot: r(document.querySelector('.oc-plot')), hero: r(document.querySelector('.hero')) }; }"""


def chart_fits(page: Page) -> None:
    """The whole stacked-bar chart, with its day labels, is on screen without scrolling at 1920x940 and 1536x730 (125%
    Windows scaling), and the chart is at least 200 px tall. In English and Arabic, light and dark, for every period and
    every scope, nothing is clipped by the card and the day labels do not touch each other."""
    sign_in(page)
    load_samples(page, ["inv-003.txt", "inv-016.pdf", "inv-089.txt"])
    api(page, "POST", "/samples/demo", {})
    page.wait_for_function("document.readyState === 'complete'")
    for _ in range(240):  # the welcome set and its history are read one invoice at a time
        s = api(page, "GET", "/stats")["body"]
        if s["total"] > 40 and s["by_status"]["queued"] + s["by_status"]["processing"] == 0:
            break
        page.wait_for_timeout(500)
    job = api(page, "POST", "/evaluation/run", {"mode": "rules"})["body"]["job"]  # so the Evaluation scope has bars too
    for _ in range(240):
        if api(page, "GET", f"/evaluation/jobs/{job}")["body"]["status"] != "running":
            break
        page.wait_for_timeout(500)
    for w, h in ((1920, 940), (1536, 730)):
        page.set_viewport_size({"width": w, "height": h})
        page.evaluate("localStorage.setItem('id-period', '7'); location.hash = '#/dashboard'; location.reload()")
        page.wait_for_selector(".oc-plot")
        page.wait_for_function("!document.querySelector('.notice .spinner')")
        page.wait_for_timeout(1500)
        g = page.evaluate(_CHART_BOX)
        last = g["labels"][-1]
        check(f"chart fits at {w}x{h}: the last day label is inside the window", last["b"] <= h and last["r"] <= w and last["t"] >= 0, f"label {last}, window {w}x{h}")
        check(f"chart fits at {w}x{h}: the last day label is inside the chart", g["chart"]["t"] <= last["t"] and last["b"] <= g["chart"]["b"] + 0.5
              and g["plot"]["l"] <= last["l"] and last["r"] <= g["plot"]["r"] + 0.5, f"label {last}, chart {g['chart']}")
        check(f"chart fits at {w}x{h}: the bars are at least 200 px tall", g["plot"]["h"] >= 199.5, str(g["plot"]["h"]))
    # clipping and overlap across every language, theme, period and scope (at the common laptop size)
    page.set_viewport_size({"width": 1536, "height": 730})
    bad: list[str] = []
    for lang in ("en", "ar"):
        for theme in ("light", "dark"):
            page.evaluate("([l, t]) => { localStorage.setItem('id-lang', l); localStorage.setItem('id-theme', t); localStorage.setItem('id-period', '7'); location.hash = '#/dashboard'; location.reload(); }", [lang, theme])
            page.wait_for_selector(".oc-plot")
            for scope in range(3):
                page.wait_for_selector(".greet .seg")
                page.locator(".greet .seg").nth(1).locator("button").nth(scope).click()
                for period in range(4):
                    page.wait_for_selector(".greet .seg")
                    page.locator(".greet .seg").nth(0).locator("button").nth(period).click()
                    page.wait_for_timeout(700)
                    if page.locator(".oc-plot").count() == 0:
                        bad.append(f"{lang}/{theme}/period {period}/scope {scope}: no chart to check")
                        continue
                    g = page.evaluate(_CHART_BOX)
                    where = f"{lang}/{theme}/period {period}/scope {scope}"
                    ls = sorted(g["labels"], key=lambda x: x["l"])
                    if any(x["l"] < g["hero"]["l"] or x["r"] > g["hero"]["r"] or x["b"] > g["hero"]["b"] or x["t"] < g["plot"]["b"] - 1 for x in ls):
                        bad.append(f"{where}: a label is clipped")
                    if any(a["r"] > b["l"] - 4 for a, b in zip(ls, ls[1:])):
                        bad.append(f"{where}: labels touch")
    check("chart fits: no clipped or touching day labels in either language, theme, period or scope", not bad, "; ".join(bad[:4]))
    page.evaluate("localStorage.setItem('id-lang', 'en'); localStorage.setItem('id-theme', 'light')")


_SPARK_BOX = """() => [...document.querySelectorAll('.tiles .tile')].map(t => {
    const tb = t.getBoundingClientRect(), s = t.querySelector('.spark').getBoundingClientRect(), base = t.querySelector('.spark-base').getBoundingClientRect();
    const dot = t.querySelector('.spark-dot'), db = dot ? dot.getBoundingClientRect() : null, path = t.querySelector('.spark-line');
    return { top: tb.top, h: s.height, w: s.width, start: s.left - tb.left, end: tb.right - s.right, base: base.top,
             dotX: db ? db.left + db.width / 2 : null, dotSide: db ? [db.left + db.width / 2 - s.left, s.right - (db.left + db.width / 2)] : null,
             dots: t.querySelectorAll('.spark-dot').length, d: path ? path.getAttribute('d') : '',
             compare: !!t.querySelector('.delta-wrap'), none: !!t.querySelector('.delta.none'), cover: t.querySelector('.spark-cover') ? getComputedStyle(t.querySelector('.spark-cover')).animationName : null };
})"""


def kpi_sparklines(page: Page) -> None:
    """The four tile sparklines read as four separate charts: inside the tile with the same inset on both sides, the same
    height and the same zero baseline y, a dot on the latest point, time running the reading way (right to left in
    Arabic). 30 days is a smooth curve, other periods straight segments. With the demo history every tile at 30 and 7 days
    has a comparison with the period before. The draw-in stays, and stops under reduced motion."""
    sign_in(page)
    api(page, "POST", "/admin/reset", {})
    api(page, "POST", "/samples/demo", {})
    for _ in range(240):  # the welcome set and its history are read one invoice at a time
        s = api(page, "GET", "/stats")["body"]
        if s["total"] > 40 and s["by_status"]["queued"] + s["by_status"]["processing"] == 0:
            break
        page.wait_for_timeout(500)
    page.set_viewport_size({"width": 1360, "height": 860})
    for lang, theme in (("en", "light"), ("en", "dark"), ("ar", "light"), ("ar", "dark")):
        for period in ("30", "7", "1", "90"):
            page.evaluate("([l, t, p]) => { localStorage.setItem('id-lang', l); localStorage.setItem('id-theme', t); localStorage.setItem('id-period', p); location.hash = '#/dashboard'; location.reload(); }",
                          [lang, theme, period])
            page.wait_for_selector(".tiles .tile .spark")
            page.wait_for_function("!document.querySelector('.notice .spinner')")
            page.wait_for_timeout(300)
            g = page.evaluate(_SPARK_BOX)
            where = f"{lang}/{theme}/{period} days"
            same = lambda key, tol=0.6: max(x[key] for x in g) - min(x[key] for x in g) <= tol  # noqa: E731
            check(f"sparklines ({where}): four of them, one dot each", len(g) == 4 and all(x["dots"] == 1 for x in g))
            check(f"sparklines ({where}): equal height", same("h") and abs(g[0]["h"] - 34) < 0.6, str([x["h"] for x in g]))
            check(f"sparklines ({where}): equal width and equal inset on both sides", same("w") and same("start") and same("end") and g[0]["start"] >= 8 and g[0]["end"] >= 8,
                  str([(x["w"], x["start"], x["end"]) for x in g]))
            check(f"sparklines ({where}): the same baseline y", same("base") and same("top"), str([x["base"] for x in g]))
            # time runs the reading way: the latest point (the dot) is on the end side, the line starts on the start side
            end_gap = [x["dotSide"][1] if lang == "en" else x["dotSide"][0] for x in g]
            first_x = [float(x["d"][1:].split(",")[0]) for x in g]
            check(f"sparklines ({where}): the dot is on the latest point, at the end of the reading direction", all(abs(v) < 1.5 for v in end_gap), str(end_gap))
            check(f"sparklines ({where}): the line starts on the start side", all((v > 99 if lang == "ar" else v < 1) for v in first_x), str(first_x))
            check(f"sparklines ({where}): a monotone curve at 30 days only", all(("C" in x["d"]) == (period == "30") for x in g))
            if period in ("30", "7"):
                check(f"sparklines ({where}): every tile shows a comparison with the period before", all(x["compare"] and not x["none"] for x in g),
                      str([(x["compare"], x["none"]) for x in g]))
            check(f"sparklines ({where}): the line draws in", all(x["cover"] == "spark-draw" for x in g), str([x["cover"] for x in g]))
    page.emulate_media(reduced_motion="reduce")
    page.reload()
    page.wait_for_selector(".tiles .tile .spark")
    g = page.evaluate(_SPARK_BOX)
    check("sparklines: no draw-in animation under reduced motion", all(x["cover"] in ("none", None) for x in g), str([x["cover"] for x in g]))
    page.emulate_media(reduced_motion="no-preference")
    page.evaluate("localStorage.setItem('id-lang', 'en'); localStorage.setItem('id-theme', 'light')")


def engine_label(page: Page) -> None:
    """Settings and the sidebar say which engine the server runs, in English and Arabic, from /api/health."""
    sign_in(page)
    engine = page.evaluate("fetch('/api/health').then(r => r.json()).then(h => h.engine)")
    name_en = "LangGraph" if engine == "graph" else "classic"
    name_ar = "LangGraph" if engine == "graph" else "الكلاسيكي"
    page.evaluate("location.hash = '#/settings'")
    expect(page.get_by_role("heading", name="Settings")).to_be_visible()
    check("settings: shows the real engine in English", page.locator(".engine-line b").inner_text() == f"Engine: {name_en}", engine)
    check("sidebar: shows the real engine in English", page.locator(".side-foot .who").inner_text().endswith(f"Engine: {name_en}"))
    page.evaluate("localStorage.setItem('id-lang', 'ar')")
    page.reload()
    expect(page.locator(".engine-line b")).to_have_text(f"المحرك: {name_ar}")
    check("settings: shows the real engine in Arabic", True)
    check("sidebar: shows the real engine in Arabic", page.locator(".side-foot .who").inner_text().endswith(f"المحرك: {name_ar}"))
    page.evaluate("localStorage.setItem('id-lang', 'en')")


RECEIVED_JS = """() => {
    const tile = [...document.querySelectorAll('.tile')].find(e => e.querySelector('.tile-label')?.textContent.trim() === 'Invoices received');
    const v = tile && tile.querySelector('.tile-value');
    return v ? v.textContent : null;
}"""


def record_received(page: Page, seconds: float = 10, every_ms: int = 500) -> list[tuple[float, int | None]]:
    """The 7-day "Invoices received" figure on screen, every `every_ms` for `seconds`: [(seconds since the start, value or None)].
    None is the skeleton (no figure drawn yet)."""
    out: list[tuple[float, int | None]] = []
    t0 = time.time()
    while time.time() - t0 < seconds:
        text = page.evaluate(RECEIVED_JS)
        digits = re.sub(r"\D", "", text or "")
        out.append((round(time.time() - t0, 1), int(digits) if digits else None))
        page.wait_for_timeout(every_ms)
    return out


def judge_received(name: str, series: list[tuple[float, int | None]], expected: int | None) -> None:
    shown = [v for _, v in series if v is not None]
    first = next((t for t, v in series if v is not None), None)
    check(f"{name}: a figure is drawn within 5 s", first is not None and first <= 5, f"first figure at {first}s, series {series}")
    drops = [(a, b) for a, b in zip(shown, shown[1:]) if b < a]
    check(f"{name}: 'Invoices received' (7 days) never decreases", not drops, f"drops {drops}, series {series}")
    gone = [t for (t, v), (_, w) in zip(series, series[1:]) if v is not None and w is None]
    check(f"{name}: the figure never goes back to the skeleton", not gone, str(series))
    check(f"{name}: it ends on the real 7-day count", bool(shown) and shown[-1] == expected, f"{shown[-1:]} vs {expected}")
    settled = shown[-4:]
    check(f"{name}: it has stopped moving by the end", len(set(settled)) == 1, str(series))


def received_never_drops(page: Page) -> None:
    """The first demo sign-in (on a fresh server this is the real first load) and "Load sample invoices" after a reset: the
    7-day "Invoices received" figure is recorded every 500 ms for 10 s. It must not decrease, must not fall back to the
    skeleton, must be drawn within 5 s, and must end on the server's own count. The server's count is read at the end."""
    page.goto(BASE)
    page.evaluate("() => { localStorage.setItem('id-lang', 'en'); localStorage.setItem('id-theme', 'light'); localStorage.setItem('id-period', '7'); }")
    page.goto(BASE)
    page.locator(".roles button").nth(0).click()
    first = record_received(page)
    expected = api(page, "GET", "/stats?source=upload&days=7")["body"]["period"]["current"]["received"]
    judge_received("first sign-in", first, expected)
    api(page, "POST", "/admin/reset", {})
    page.reload()
    expect(page.locator(".welcome")).to_be_visible()
    page.get_by_role("button", name="Load sample invoices").click()
    second = record_received(page)
    judge_received("load sample invoices", second, api(page, "GET", "/stats?source=upload&days=7")["body"]["period"]["current"]["received"])
    s = api(page, "GET", "/stats?source=upload&days=7")["body"]
    check("nothing is left queued or processing", s["by_status"]["queued"] + s["by_status"]["processing"] == 0, str(s["by_status"]))


CHECKS = [received_never_drops, engine_label, label_placement, dashboard_polish, kpi_sparklines, chart_fits, ambient_light, hover_motion, pointer_glow, review_glow, high_risk_link, app_layout, mixed_direction, reasons_in_arabic, review_badge, waking_screen, rule_with_open_limit, error_messages, damaged_file, provider_failure, xml_reads_as_an_invoice,
          vendors_and_risk, click_to_highlight, review_motion, phone_review, demo_start, review_layout, dashboard_layout, runs_sorting, run_timeline, wrongly_built_qr, copilot_panel, ask_the_rules, ask_the_rules_arabic, copilot_evaluation]

if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for fn in [f for f in CHECKS if not ONLY or f.__name__ in ONLY]:
            ctx = browser.new_context(viewport={"width": 1360, "height": 860})
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            try:
                fn(page)
            except Exception as exc:  # noqa: BLE001 - a crashed check is a failed check
                check(f"{fn.__name__} ran to the end", False, f"{type(exc).__name__}: {str(exc)[:300]}")
            check(f"{fn.__name__}: no script errors in the page", not errors, "; ".join(errors))
            ctx.close()
        browser.close()
    if failures:
        print(f"\n{len(failures)} failed:", *failures, sep="\n  ")
        sys.exit(1)
    print("\nall UI checks passed")
