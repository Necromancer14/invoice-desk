# Polish: highlight labels, subtitle wrap, Today period, empty stats

1. Highlight labels: `web/src/labelPlace.ts` picks, for each ring, the first clear spot (above, below, margin right, margin left).
   Clear means no printed ink under it (page picture pixels, or the text's own boxes), no other ring or label, inside the page.
   With no clear spot the label shows on hover or focus only (`data-pos="hover"`). Re-run on image load and resize.
2. Greeting line: the separator is drawn after each item except the last, so a wrapped line never starts with one.
3. Today: the Riyadh calendar day (UTC+3, no daylight saving), 24 hourly points from 00:00, future hours empty, compared with
   the same hours yesterday. Hour labels are shown in Asia/Riyadh.
4. "average time to decide" with no decisions reads "no decisions yet" (English and Arabic).
5. Sparkline with a constant series: plain line, no area.
6. `.vscode/` in `.gitignore`.

Tests: `tests/test_dashboard_period.py` (Today window and comparison), `tools/ui_check.py` (`label_placement`, `dashboard_polish`).
