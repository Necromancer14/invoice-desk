"""Rebuild data/demo_snapshot.json.gz: the demo's finished history, made by running the demo plan through the real engine.

    py tools/build_demo_snapshot.py            (graph engine, what the live demo runs)
    py tools/build_demo_snapshot.py --check    (build to memory and say whether the committed file still matches; writes nothing)

Run it after changing the default rules, the vendor master or purchase orders, the reader (extractors, QR, UBL), the rule
engine or the demo generator, then run `py -m pytest -q` and commit the new file. tests/test_demo_snapshot.py fails until you do.
No network and no AI call: the built-in reader only.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from invoice_desk import demo_snapshot  # noqa: E402


def main() -> int:
    check = "--check" in sys.argv
    snap = demo_snapshot.build("graph", None if check else demo_snapshot.PATH)
    print(f"built {snap['counts']['total']} invoices for {snap['anchor']}; fingerprint {snap['fingerprint']}")
    print("statuses:", {k: v for k, v in snap["counts"].items() if k != "total"})
    if check:
        old = demo_snapshot.read()
        same = old is not None and old["fingerprint"] == snap["fingerprint"] and old["counts"] == snap["counts"]
        print("committed snapshot matches" if same else "committed snapshot is OUT OF DATE: run without --check to rebuild")
        return 0 if same else 1
    print(f"wrote {demo_snapshot.PATH} ({demo_snapshot.PATH.stat().st_size / 1024:.0f} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
