"""Writes src/invoice_desk/guidance/rules_ar.json: the Arabic texts of the rules corpus, copied from web/src/locales/ar.json.

The Python side never reads the portal's folder at run time. Run this again after changing a rule's label,
description, parameter help, or a default rule's name or message:  py tools/build_guidance_rules_ar.py
tests/test_guidance_ingest.py fails when the committed copy is out of date.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from invoice_desk.guidance.ingest import RULES_AR_FILE, rule_text_keys  # noqa: E402


def build() -> dict[str, str]:
    ar = json.loads((ROOT / "web" / "src" / "locales" / "ar.json").read_text(encoding="utf-8"))
    missing = [k for k in rule_text_keys() if k not in ar]
    if missing:
        raise SystemExit("no Arabic entry in web/src/locales/ar.json for: " + "; ".join(missing))
    return {k: ar[k] for k in rule_text_keys()}


def render(copy: dict[str, str]) -> str:
    return json.dumps(copy, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


if __name__ == "__main__":
    RULES_AR_FILE.write_text(render(build()), encoding="utf-8")
    print("wrote", RULES_AR_FILE.relative_to(ROOT))
