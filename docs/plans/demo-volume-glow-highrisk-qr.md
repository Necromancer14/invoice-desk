# Demo volume, tiny-base changes, axis spacing, review glow, high-risk link, QR and number highlight fix

Plan written before the work, kept up to date as it went.

## 1. Comparison text (`web/src/delta.ts`)
One pure function `change(now, before, {points, small})`. When the earlier value is zero, below a small floor
(5 invoices, 1,000 SAR, 60 seconds) or the change is over 999%, the tile shows the absolute change formatted like the
tile ("+347.5k SAR vs the period before"). Arrow and good/bad colour stay. Node tests in `tools/delta.test.mjs`, run by
`tests/test_delta.py`.

## 2. Demo density (`src/invoice_desk/demo_history.py`)
Deterministic history for 90 days: 3 to 8 invoices per working day on a gentle rise, fewer on Friday and Saturday.
About half auto-approved, a third approved by a person, a few rejected, review queue still 6. A window with no earlier
invoices (the 90 day view) says "no earlier figures".

## 3. Axis spacing
One `--tick-gap` between every tick label and the end of its gridline, using logical properties so LTR and RTL match.

## 4. Review glow (`web/src/motion.tsx`)
Root cause: the glow position was set only on pointer move, so a row that scrolled under a still pointer was `:hover`
without a position. The shared handler now remembers the pointer and places the glow again on scroll, animation end,
click and key up. Selector list gains check rows, tabs and Ctrl+K results. Not on the document, highlights or inputs.

## 5. High-risk link (`web/src/route.ts`)
`#/review?risk=high`, parsed and built in one place. Queue view filters and sorts by risk. Removable chip; clearing keeps
the open invoice. Link hidden at zero. Ctrl+K command uses the same route.

## 6. Click to highlight
- `locate.py`: number matching that ignores separators, trailing zeros, currency text and Arabic-Indic digits; prefers the
  match next to the right label.
- `qrscan.py` now returns where the QR code is (embedded picture placement for PDFs, decoder box for images).
- `locate()` answers every check at once: targets (real boxes) and parts that could not be found.
- The portal shows "Show on invoice" only for checks with something to mark, otherwise a quiet note.

## Tests
pytest (`test_locate`, `test_dashboard_period`, `test_delta`, `test_route`), `ui_check.py` (`review_glow`,
`high_risk_link`, `click_to_highlight`), `a11y_check.py`.
