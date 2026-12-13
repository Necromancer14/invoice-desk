"""The dashboard's comparison text: a percentage, or the amount when the earlier value is too small to be a base.
The logic is web/src/delta.ts; its tests are tools/delta.test.mjs, run here so the one pytest command covers them."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DASH = (ROOT / "web" / "src" / "views" / "Dashboard.tsx").read_text(encoding="utf-8")


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node 22.18 or newer")
def test_delta_logic_unit_tests():
    out = subprocess.run(["node", "--test", "tools/delta.test.mjs"], cwd=ROOT, capture_output=True, text=True, timeout=120)
    if "ERR_UNKNOWN_FILE_EXTENSION" in out.stderr or "Unknown file extension" in out.stderr:
        pytest.skip("this Node cannot run TypeScript files directly")
    assert out.returncode == 0, out.stdout + out.stderr


def test_every_comparison_goes_through_the_same_switch():
    """Tiles and the stat row all use Delta, and Delta uses change(): no tile can show a huge percentage of a tiny base."""
    assert 'from "../delta"' in DASH and "change(now, before" in DASH
    assert not re.search(r"\(now - before\) / before", DASH)
    # the three value tiles show the amount in the tile's own format, the count tile as a count, the time row as a time
    assert DASH.count("<Delta ") >= 6
    assert re.search(r'<Delta now=\{p\.queue_value\.now\}[^>]*small=\{SMALL\.sar\}[^>]*fmt=', DASH)
    assert re.search(r"avg_time_to_review_s\} good=\"down\"[^>]*small=\{SMALL\.seconds\}", DASH)
