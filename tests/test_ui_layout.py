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
    # the key handler reads a ref, so Ctrl+K straight after Escape does not toggle from a stale value
    assert "const open = isOpen.current;" in CMDK


def test_go_keys_ignore_typing_in_fields():
    assert "export const typing" in CMDK
    assert re.search(r"if \(open \|\| typing\(e\) \|\|", CMDK)


def test_review_route_uses_the_icon_rail_and_calm_light():
    assert re.search(r'const rail = route\.tab === "review"', APP)
    assert "<Ambient calm={rail}" in APP
    assert ".shell.rail { padding-inline-start: var(--rail-w); }" in CSS


def test_mobile_has_a_top_bar_a_bottom_bar_and_a_sheet_between_them():
    mobile = CSS.split("@media (max-width: 800px)", 1)[1]
    assert ".m-nav { display: grid; grid-template-columns: repeat(5, 1fr)" in mobile
    assert "env(safe-area-inset-bottom)" in mobile
    # the sheet must not hide under the bars, which sit outside the shell layer
    assert re.search(r"\.side, \.shell\.rail \.side, \.side-scrim \{ top: 56px; bottom: calc\(61px", mobile)
    assert ':root[dir="rtl"] .side { transform: translateX(105%); }' in mobile
