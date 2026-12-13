"""The high-risk link: route parsing and queue filtering (node tests), and that the portal wires it up everywhere."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "web" / "src"


def read(p: str) -> str:
    return (SRC / p).read_text(encoding="utf-8")


def test_route_logic_passes_its_node_tests():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    r = subprocess.run([node, "--test", "tools/route.test.mjs"], cwd=ROOT, capture_output=True, text=True)
    if "ERR_UNKNOWN_FILE_EXTENSION" in r.stdout + r.stderr:
        pytest.skip("this Node cannot run TypeScript")
    assert r.returncode == 0, r.stdout + r.stderr


def test_dashboard_link_uses_the_route_and_hides_at_zero():
    d = read("views/Dashboard.tsx")
    assert "RISK_QUERY" in d
    assert re.search(r"p\.high_risk\s*>\s*0", d)
    assert re.search(r'go\("review",\s*undefined,\s*RISK_QUERY\)', d)


def test_review_has_a_removable_chip_that_keeps_the_invoice():
    r = read("views/Review.tsx")
    assert "rv-clear" in r and "clearRisk" in r and "queueView(" in r
    assert re.search(r'clearRisk = \(\) => go\("review", selected != null', r)


def test_command_bar_action_uses_the_same_route():
    a = read("App.tsx")
    assert re.search(r'tk\("Review high-risk invoices"\).*?RISK_QUERY', a, re.S)


def test_chip_and_command_strings_have_arabic():
    ar = read("locales/ar.json")
    for k in ("Review high-risk invoices", "High risk only", "Remove the filter: High risk only",
              "No invoice waiting for review is high risk.", "Not shown on this document"):
        assert f'"{k}"' in ar


def test_glow_covers_review_surfaces_and_follows_scrolling():
    m = read("motion.tsx")
    for sel in (".rv-ck", ".rv-tabs button", ".cmdk-item"):
        assert sel in m
    assert re.search(r'addEventListener\("scroll"', m) and "elementFromPoint" in m
    css = read("styles.css")
    assert ".rv-ck::before" in css and ".cmdk-item::before" in css


def test_axis_labels_share_one_gap():
    css = read("styles.css")
    assert "--tick-gap" in css and "calc(100% + var(--tick-gap))" in css
