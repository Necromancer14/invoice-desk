"""Static checks of the v5 app layout: sidebar, review rail, top bar, Ctrl+K command bar and mobile bars.
The behaviour (keys, focus, navigation) is checked in a real browser by tools/ui_check.py."""
import re
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web" / "src"
APP = (WEB / "App.tsx").read_text(encoding="utf-8")
CMDK = (WEB / "CommandBar.tsx").read_text(encoding="utf-8")
ICONS = (WEB / "icons.tsx").read_text(encoding="utf-8")
CSS = (WEB / "styles.css").read_text(encoding="utf-8")


def _tabs():
    block = APP.split("const TABS", 1)[1].split("];", 1)[0]
    return re.findall(r'id: "(\w+)", label: tk\("[^"]+"\), icon: "(\w+)", key: "(\w)"', block)


def test_every_page_has_an_icon_and_its_own_go_key():
    tabs = _tabs()
    assert len(tabs) == 9
    keys = [k for _, _, k in tabs]
    assert len(set(keys)) == len(keys), "two pages share a g-key"
    names = set(re.findall(r"^\s+(\w+): \"", ICONS, re.M))
    for _, icon, _ in tabs:
        assert icon in names, f"no icon called {icon}"


def test_every_icon_used_exists():
    names = set(re.findall(r"^\s+(\w+): \"", ICONS, re.M))
    used = set()
    for src in [APP, CMDK] + [f.read_text(encoding="utf-8") for f in (WEB / "views").glob("*.tsx")]:
        used |= set(re.findall(r'<Icon name="(\w+)"', src)) | set(re.findall(r'icon: "(\w+)"', src))
    assert used and used <= names, f"missing icons: {used - names}"


def test_icons_draw_with_the_text_colour():
    assert 'stroke="currentColor"' in ICONS
    assert not re.search(r"#[0-9a-fA-F]{3,6}\b", ICONS)


def test_command_bar_is_an_accessible_dialog_with_a_combobox():
    for needle in ('role="dialog"', 'aria-modal="true"', 'role="combobox"', "aria-activedescendant",
                   'role="listbox"', 'role="option"', "aria-selected"):
        assert needle in CMDK, needle
    # Ctrl+K and Cmd+K both open it, Escape closes it and focus goes back where it was
    assert re.search(r"ctrlKey \|\| e\.metaKey", CMDK)
    assert "Escape" in CMDK and ".focus()" in CMDK


def test_command_bar_opens_empty_and_toggles_from_the_live_state():
    # cleared when it closes: clearing on open loses the race with keys typed the moment it opens
    assert re.search(r'return \(\) => \{ setQ\(""\); setAt\(0\);', CMDK)
    # in a layout effect, so the clearing happens in the same step as closing, not a moment later
    assert re.search(r"useLayoutEffect\(\(\) => \{\s*if \(!open\) return;", CMDK)
    # the key handler reads a ref, so Ctrl+K straight after Escape does not toggle from a stale value
    assert "const open = isOpen.current;" in CMDK


def test_go_keys_ignore_typing_in_fields():
    assert "export const typing" in CMDK
    assert re.search(r"if \(open \|\| typing\(e\) \|\|", CMDK)


def test_review_route_uses_the_icon_rail_and_calm_light():
    assert re.search(r'const rail = route\.tab === "review"', APP)
    assert "<Ambient calm={rail}" in APP
    assert ".shell.rail { padding-inline-start: var(--rail-w); }" in CSS


VERDICT = (WEB / "verdict.ts").read_text(encoding="utf-8")
PANEL = (WEB / "views" / "ReviewPanel.tsx").read_text(encoding="utf-8")
REVIEW = (WEB / "views" / "Review.tsx").read_text(encoding="utf-8")


def test_verdict_ranks_high_risk_then_reject_then_review():
    assert 'r.risk === "high" ? 0 : r.severity === "reject" ? 1 : 2' in VERDICT
    assert "failedFirst(results)[0]" in VERDICT


def test_verdict_has_sentences_only_for_rule_types_and_falls_back_to_the_check():
    cases = re.findall(r'case "(\w+)":', VERDICT)
    from invoice_desk.rules import RULE_TYPES
    assert cases and set(cases) <= set(RULE_TYPES), set(cases) - set(RULE_TYPES)
    # a changed IBAN and an invalid one are told apart by the check's own detail, and a QR built wrongly keeps its words
    assert 'd.includes("vendor master has")' in VERDICT and 'd.includes(" vs printed ")' in VERDICT
    assert "default: return null;" in VERDICT and "reason(top.detail" in VERDICT


def test_reject_asks_for_a_note_before_it_sends_and_approve_saves_at_once():
    assert re.search(r'if \(decision === "reject" && !note\.trim\(\)\) \{[^}]*openNote\(\); return; \}', PANEL)
    # no undo and nothing held in the browser: the decision goes straight to the server
    assert "/review`, { method: \"POST\"" in PANEL
    assert "setTimeout" not in PANEL and "undo" not in PANEL.lower()


def test_review_tabs_are_a_real_tablist_and_edits_survive_switching_tabs():
    for needle in ('role="tablist"', 'role="tab"', 'role="tabpanel"', "aria-selected", "aria-labelledby={`rv-tab-${tab}`}"):
        assert needle in PANEL, needle
    # the field edits live in the panel, above the tabs, so they go with Approve or Reject from any tab
    assert "const [vals, setVals]" in PANEL and "edits[x.key] = vals[x.key]" in PANEL


def test_queue_filters_use_the_rules_not_a_fixed_amount():
    assert "i.high_value" in REVIEW and "50,000" not in REVIEW and "50000" not in REVIEW


def test_review_light_sits_on_the_ground_not_behind_the_panes():
    assert ".amb.calm .e1 { inset-inline-start:" in CSS and "@keyframes amb-v" in CSS
    assert "opacity: calc(var(--amb-alpha) * .6)" in CSS
    assert re.search(r"\.rv > \* \{[^}]*position: relative; z-index: 1;", CSS)


def test_review_motion_follows_the_decision_and_respects_reduced_motion():
    # the row leaves only after the server has saved the decision (onDone runs after the POST)
    assert re.search(r"await api<Run>\(`/runs/\$\{run\.id\}/review`.*?onDone\(out\)", PANEL, re.S)
    # a person's approval is stored as approved_human
    assert 'onDone={(r) => decided(current.id, r.status.startsWith("approved"))}' in REVIEW
    # the script's wait and the CSS animation last as long as each other
    ms = re.search(r"const LEAVE_MS = (\d+);", REVIEW).group(1)
    assert re.search(rf"\.rv-ql li\.out \{{ animation: leave {ms}ms", CSS)
    # under reduced motion the row goes at once and nothing glides (Web Animations are not stopped by the CSS rule)
    assert "if (reducedMotion()) drop();" in REVIEW and "if (!before || reducedMotion()) return;" in REVIEW
    # the high-risk pulse runs once, and the panel settles only on its first appearance
    pulse = re.search(r"\.rv-ck\.high\.st-fail \.rv-sev::after \{[^}]*\}", CSS).group(0)
    assert "infinite" not in pulse
    assert "const [settling] = useState(settle);" in PANEL and "firstPanel.current = false" in REVIEW
    # the global reduced-motion switch covers all of it
    assert ':root[data-motion="reduce"] *, :root[data-motion="reduce"] *::before, :root[data-motion="reduce"] *::after { transition: none !important; animation: none !important; }' in CSS


def test_phone_review_layout():
    mobile = CSS.split("@media (max-width: 800px)", 1)[1]
    # the script's breakpoint is the stylesheet's
    assert 'const PHONE = "(max-width: 800px)";' in REVIEW
    # the bottom navigation is exactly as tall as the drawer, scrim and decision bar assume
    assert "height: calc(61px + env(safe-area-inset-bottom));" in mobile
    for sel in (".rvm .rv-q {", ".rvm-scrim {", ".rvm .rv-btns {"):
        rule = mobile.split(sel, 1)[1].split("}", 1)[0]
        assert "bottom: calc(61px + env(safe-area-inset-bottom))" in rule, sel
    # a closed drawer is hidden from the keyboard and screen readers; no transform on the panel, or the bar would not be fixed
    assert "visibility: hidden" in mobile.split(".rvm .rv-q {", 1)[1].split("}", 1)[0]
    assert ".rvm .rv-panel, .rvm .rv-panel.settle {" in mobile
    # Document, Checks, Copilot on a phone, and Show on invoice opens Document
    assert 'const PHONE_TABS: Tab[] = ["document", "checks", "copilot"];' in PANEL
    assert 'if (m) setTab("document");' in PANEL


DASH = (WEB / "views" / "Dashboard.tsx").read_text(encoding="utf-8")


def test_outcome_chart_is_stacked_bars_in_the_approved_colours():
    light = CSS.split(":root {", 1)[1].split("}", 1)[0]
    dark = CSS.split(':root[data-theme="dark"] {', 1)[1].split("}", 1)[0]
    for block in (light, dark):
        for token in ("--chart-auto", "--chart-person", "--chart-wait", "--chart-rej"):
            assert token + ":" in block, token
    # bars, not areas: one column per day, parts stacked from the baseline with a 2 px gap and a rounded top
    assert "oc-area" not in DASH and "oc-area" not in CSS and 'className="oc-bar"' in DASH
    assert re.search(r"\.oc-bar \{[^}]*flex-direction: column-reverse; gap: 2px;[^}]*border-radius: 4px 4px 0 0;", CSS)
    # amber only for waiting; rejected is the quiet neutral, not the error red
    assert ".oc-seg.r { background: var(--chart-wait); }" in CSS.replace(".oc-key i.r, .oc-tip i.r, ", "")
    assert ".oc-seg.x { background: var(--chart-rej); }" in CSS.replace(".oc-key i.x, .oc-tip i.x, ", "")
    assert "--warn-solid" not in CSS.split(".oc-key i.a", 1)[1].split(".oc-plot", 1)[0]
    # the order the palette was validated in: emerald, light emerald, amber, neutral (bottom to top)
    order = re.findall(r'\{ k: "(\w+)", cls: "\w"', DASH.split("const SERIES", 1)[1].split("] as const", 1)[0])
    assert order == ["auto", "person", "review", "rejected"]


def test_dashboard_loading_and_welcome_have_their_own_light_away_from_text():
    assert 'className="col dash dash-skel" role="status" aria-busy="true"' in DASH
    assert ".welcome::before, .skel::before {" in CSS
    glow = CSS.split(".welcome::before, .skel::before {", 1)[1].split("}", 1)[0]
    assert "z-index: -1" in glow and "inset-inline-end: -" in glow and "bottom: -" in glow
    # sparklines draw in with a transform only
    assert "@keyframes spark-draw { from { transform: scaleX(1); } }" in CSS


def test_mobile_has_a_top_bar_a_bottom_bar_and_a_sheet_between_them():
    mobile = CSS.split("@media (max-width: 800px)", 1)[1]
    assert ".m-nav { display: grid; grid-template-columns: repeat(5, 1fr)" in mobile
    assert "env(safe-area-inset-bottom)" in mobile
    # the sheet must not hide under the bars, which sit outside the shell layer
    assert re.search(r"\.side, \.shell\.rail \.side, \.side-scrim \{ top: 56px; bottom: calc\(61px", mobile)
    assert ':root[dir="rtl"] .side { transform: translateX(105%); }' in mobile


def test_phone_review_opens_on_the_original():
    panel = (WEB / "views" / "ReviewPanel.tsx").read_text(encoding="utf-8")
    assert 'const first: Tab = phone ? "document" : "checks";' in panel
    assert "useState<Tab>(first)" in panel and "setTab(first)" in panel


def test_the_review_summary_line_wraps_between_its_items():
    # in Arabic on a phone, "Subtotal · VAT · Due" is wider than the screen; a nowrap line widened the whole page
    rule = re.search(r"\.rv-split \{[^}]*\}", CSS)[0]
    assert "nowrap" not in rule
    assert ".rv-split > span:not([aria-hidden]) { white-space: nowrap; }" in CSS


def test_copilot_says_what_is_wrong_with_a_wrongly_built_qr():
    cp = (WEB / "views" / "Copilot.tsx").read_text(encoding="utf-8")
    # the rule-based finding and an AI reason both carry the check's own words when the QR itself is built wrongly
    assert "f.built_wrongly" in cp and 'typeof it.qr_detail === "string"' in cp
    assert cp.count("qrBuiltWrongly(") >= 3     # defined once, used for both stacks


def test_dashboard_chart_is_compact_and_has_a_clean_scale():
    """The chart's day labels were below the fold on a laptop screen. The hero is tighter, the legend shares the split
    bar's line, the plot is at least 200 px tall, and the scale has gridlines and labels at 0, the middle and the top."""
    dash = (WEB / "views" / "Dashboard.tsx").read_text(encoding="utf-8")
    assert re.search(r"\.oc-plot \{[^}]*height: clamp\(200px,", CSS)
    assert ".hero-bar" in CSS and 'className="hero-bar"' in dash and dash.index('className="hero-bar"') < dash.index("<OutcomeChart")
    for cls in ('"dc-tick top num"', '"dc-tick mid num"', '"dc-tick zero num"', '"oc-grid top"'):
        assert cls in dash, cls
    # labels start one equal gap past the inline end of the gridline (mirrors in RTL), the same in both charts
    assert re.search(r"\.dc-tick \{[^}]*inset-inline-start: calc\(100% \+ var\(--tick-gap\)\)", CSS)
    assert ".dc-plot, .oc-plot { --tick-gap: 8px; }" in CSS
    assert ".dc-axis > .mid { transform: translateX(-50%); } [dir=\"rtl\"] .dc-axis > .mid { transform: translateX(50%); }" in CSS
    assert "@media (max-width: 1100px) { .dc-axis > .mid { display: none; } }" in CSS  # middle labels are thinned out when narrow
    assert re.search(r"\.headline b \{ font-size: 52px", CSS)
