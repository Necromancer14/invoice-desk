"""The v5 colour options: the contrast maths is right and every option passes WCAG AA in light and dark."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("v5_contrast", ROOT / "tools" / "v5_contrast.py")
v5 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v5)


def test_ratio_matches_known_values():
    assert round(v5.ratio("#000000", "#FFFFFF"), 2) == 21.0
    assert round(v5.ratio("#FFFFFF", "#FFFFFF"), 2) == 1.0
    assert round(v5.ratio("#767676", "#FFFFFF"), 2) == 4.54  # the familiar lightest AA grey on white


def test_every_option_passes_in_both_modes():
    tokens = json.loads((ROOT / "docs" / "ui" / "v5-options" / "tokens.json").read_text(encoding="utf-8"))
    assert set(tokens) == {"ledger", "harbor", "nakheel"}
    short = [(k, m, fg, bg) for k, opt in tokens.items() for m in ("light", "dark")
             for fg, bg, need, _ in v5.PAIRS if v5.ratio(opt[m][fg], opt[m][bg]) < need]
    assert short == []
