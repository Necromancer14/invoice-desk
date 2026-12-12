"""The portal's design foundations: one token set, self-hosted fonts, tabular figures.

These read the source files only; the browser checks (tools/ui_check.py, tools/a11y_check.py) cover behaviour and contrast.
"""
import re
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web"
CSS = (WEB / "src" / "styles.css").read_text(encoding="utf-8")
HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")


def _token_blocks(css: str) -> tuple[str, str]:
    """(the :root token blocks, everything else)."""
    blocks = re.findall(r":root(?:\[data-theme=\"dark\"\])?\s*\{[^}]*\}", css)
    rest = css
    for b in blocks:
        rest = rest.replace(b, "")
    return "".join(blocks), rest


def test_colours_live_only_in_the_tokens():
    tokens, rest = _token_blocks(CSS)
    assert "--brand:" in tokens and "--bad:" in tokens and "--risk:" in tokens
    assert HEX.findall(rest) == [], "hard-coded colour outside the :root tokens"
    assert "rgba(" not in rest and "rgb(" not in rest


def test_light_and_dark_define_the_same_colour_tokens():
    light = re.search(r":root\s*\{([^}]*)\}", CSS).group(1)
    dark = re.search(r":root\[data-theme=\"dark\"\]\s*\{([^}]*)\}", CSS).group(1)
    colour = lambda block: {m for m in re.findall(r"(--[\w-]+):\s*#", block)}  # noqa: E731
    assert colour(light) == colour(dark)


def test_components_use_no_hard_coded_colours():
    for f in (WEB / "src").rglob("*.tsx"):
        assert HEX.findall(f.read_text(encoding="utf-8")) == [], f"hard-coded colour in {f.name}"


def test_no_frosted_glass():
    assert "backdrop-filter" not in CSS
    assert "--glass" not in CSS


def test_fonts_are_self_hosted_plex():
    sources = re.findall(r"url\(\"([^\"]+)\"\)", CSS)
    assert sources and all(s.startswith("/fonts/") for s in sources)
    for s in sources:
        name = s.removeprefix("/fonts/")
        assert (WEB / "public" / "fonts" / name).is_file()
        assert (WEB / "dist" / "fonts" / name).is_file(), "rebuild web/dist"
    assert "IBM Plex Sans Arabic" in CSS and '"IBM Plex Sans"' in CSS
    assert (WEB / "public" / "fonts" / "IBM-Plex-OFL.txt").is_file()
    # figures use Barlow Condensed (OFL), shipped with its licence
    assert '"Barlow Condensed"' in CSS and "--font-num" in CSS
    assert "SIL OPEN FONT LICENSE" in (WEB / "public" / "fonts" / "Barlow-OFL.txt").read_text(encoding="utf-8").upper()
    assert "http://" not in CSS and "https://" not in CSS
    assert "fonts.googleapis" not in (WEB / "index.html").read_text(encoding="utf-8")


def test_motion_is_off_under_reduced_motion_and_the_switch():
    assert re.search(r'@media \(prefers-reduced-motion: reduce\)\s*\{[^}]*animation: none !important', CSS)
    assert re.search(r':root\[data-motion="reduce"\] \*[^{]*\{[^}]*animation: none !important', CSS)
    assert ":root.tab-hidden .amb i { animation-play-state: paused; }" in CSS
    # the ambient keyframes and the button motion move things with transform only
    for name in ("amb-a", "amb-b", "amb-c", "sheen"):
        frames = re.search(r"@keyframes " + name + r" \{(.*?)\} \}", CSS).group(1)
        props = set(re.findall(r"([\w-]+):", frames))
        assert props <= {"transform", "opacity"}, (name, props)


def test_pointer_glow_is_wired_to_tiles_cards_rows_and_buttons():
    """The glow worked on buttons only: the mock added a .glow class to tiles and cards with a script and the app never
    did. The CSS now picks them by selector and the pointer script updates every glowing element under the pointer."""
    for sel in (".panel::before", ".tile::before", ".wl li::before", ".rv-qi::after"):
        assert sel in CSS, sel
    assert re.search(r"\.panel:hover::before[^{]*\{[^}]*opacity: var\(--glow-alpha\)", CSS)
    # off under the Settings switch and the device setting (the opacity is forced to 0, not just left still)
    assert re.search(r':root\[data-motion="reduce"\] :is\([^)]*\.panel[^)]*\)::before[^{]*\{[^}]*opacity: 0 !important', CSS)
    assert re.search(r"@media \(prefers-reduced-motion: reduce\)\s*\{.*?\.panel[^{]*\{[^}]*opacity: 0 !important", CSS, re.S)
    motion = (WEB / "src" / "motion.tsx").read_text(encoding="utf-8")
    assert "reducedMotion()" in motion and ".panel" in motion and ".tile" in motion and ".wl li" in motion and ".rv-qi" in motion


def test_pointer_glow_covers_every_clickable_surface():
    """Table rows, rule cards, filter buttons, provider cards and the welcome card glow too, with the same
    reduced-motion rules; text inputs and the invoice document do not."""
    for sel in (".rowglow::before", ".rulecard::before", ".seg button::before", ".provider::before", ".wglow"):
        assert sel in CSS, sel
    reduce = CSS.split(':root[data-motion="reduce"] :is(.glow', 1)[1].split("}", 1)[0]
    for sel in (".rowglow", ".rulecard", ".seg button", ".provider", ".wglow"):
        assert sel in reduce, sel
    assert "opacity: 0 !important" in reduce
    motion = (WEB / "src" / "motion.tsx").read_text(encoding="utf-8")
    for sel in (".rowglow", ".rulecard", ".seg button", ".provider", ".welcome", ".nav button", ".chip"):
        assert sel in motion, sel
    block = CSS.split("every other clickable surface", 1)[1].split("/* the selection bar", 1)[0]
    assert not re.search(r"(^|\n)[^/\n]*\b(input|textarea|select)\b[^{\n]*\{", block)
    for view, cls in (("Runs", "rowglow"), ("Audit", "rowglow"), ("Vendors", "rowglow"), ("Dashboard", "wglow")):
        assert cls in (WEB / "src" / "views" / f"{view}.tsx").read_text(encoding="utf-8"), view
    assert 'rulecard' in (WEB / "src" / "views" / "Rules.tsx").read_text(encoding="utf-8")
    assert "rowglow" not in (WEB / "src" / "views" / "RunDetail.tsx").read_text(encoding="utf-8")  # the invoice document


def test_ambient_light_is_strong_enough_to_see_and_starts_moving():
    """The light was running but invisible: 8% at a soft centre-to-edge fade, drifting from a standstill. It now has a
    firm core, a peak that matches the contrast-checked token, and starts mid-drift (tools/ui_check.py measures it)."""
    tokens = __import__("json").loads((WEB.parent / "docs" / "ui" / "v5-options" / "tokens.json").read_text(encoding="utf-8"))
    light = re.search(r":root\s*\{([^}]*)\}", CSS).group(1)
    dark = re.search(r":root\[data-theme=\"dark\"\]\s*\{([^}]*)\}", CSS).group(1)
    for block, mode in ((light, "light"), (dark, "dark")):
        alpha = float(re.search(r"--amb-alpha:\s*([\d.]+)", block).group(1))
        assert alpha == float(tokens["nakheel"][mode]["ambAlpha"]), "the CSS peak must be the one checked for contrast"
    rule = re.search(r"\.amb i \{([^}]*)\}", CSS).group(1)
    assert re.search(r"animation: amb-a \d+s -\d+s", rule), "starts mid-drift"
    for blob in ("e1", "g1", "e2"):
        assert re.search(r"\.amb \." + blob + r" \{[^}]*radial-gradient\(closest-side, var\(--amb-[eg]\) 22%", CSS), blob


def test_every_hover_target_moves_not_only_btn():
    for sel in (".nav button::after", ".chip::before", ".roles button::before"):
        assert sel in CSS
    assert ".chip:hover, .roles button:hover { transform: translateY(-1.5px); }" in CSS
    assert ".nav button, .chip, .roles button" in (WEB / "src" / "motion.tsx").read_text(encoding="utf-8")


def test_light_is_the_default_theme_and_motion_choice_is_restored():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert '==="dark"?"dark":"light"' in html
    assert 'getItem("id-motion")==="reduce"' in html and "dataset.motion" in html


def test_numbers_are_tabular_everywhere():
    body = re.search(r"\nbody\s*\{([^}]*)\}", CSS).group(1)
    assert "tabular-nums" in body


def test_status_colours_are_defined_once():
    # each status class maps to the shared tokens, nowhere else
    assert re.search(r"\.s-approved[^{]*\{[^}]*var\(--ok-bg\)[^}]*var\(--ok\)", CSS)
    assert re.search(r"\.s-needs_review[^{]*\{[^}]*var\(--warn-bg\)[^}]*var\(--warn\)", CSS)
    assert re.search(r"\.s-rejected[^{]*\{[^}]*var\(--bad-bg\)[^}]*var\(--bad\)", CSS)
    assert re.search(r"\.pill\.risk-pill\s*\{[^}]*var\(--risk\)", CSS)
