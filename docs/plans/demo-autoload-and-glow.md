# Demo loads samples on first visit; pointer glow on every clickable surface

## 1. First-visit sample load (demo mode only)

- `create_app(..., demo_autoload=False)`; the module-level `app` passes `True`, so tests and other callers are unaffected.
- The first demo sign-in (`POST /api/auth/demo`) in a demo-mode process loads the welcome set and its 30-day history when the
  database has no runs. It happens once per process, under a lock, so concurrent first visitors load it once.
- Nothing happens when `DEMO_MODE` is off, when runs already exist, or after the first visit. "Load sample invoices" and
  "Reset demo data" work as before; a reset does not trigger a second automatic load.
- Tests: `tests/test_demo_autoload.py`.

## 2. Pointer glow everywhere that is clickable

- Same glow layer, `--gx/--gy` and reduced-motion rules as tiles and buttons.
- New: table rows (`.rowglow` on Runs, Vendors, Audit rows), rule cards, filter buttons (`.seg button`), provider cards, and the
  welcome card (a `.wglow` child, because its pseudo-elements carry the corner light). Sidebar items and chips already had it.
- Not on text inputs or the invoice document.
- Checks: `tests/test_ui_tokens.py`, and `tools/ui_check.py` pointer glow now also covers a sidebar nav item and a table row.

## Side fixes found while checking

- `ui_check.load_samples` did not really wait for the queue to settle (an async predicate in `wait_for_function` counts as
  true at once). It now polls.
- The audit log's scrollable table region is keyboard-focusable (axe `scrollable-region-focusable`), now that the demo has
  enough rows to make it scroll in Arabic.
