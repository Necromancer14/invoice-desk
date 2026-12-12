# KPI sparklines and 90-day demo history

## Problems (live v5, 30 days)
- The four tile sparklines run edge to edge with different baselines, so side by side they read as one broken line.
- Each scales to its own max with no zero baseline.
- 30 raw daily points make sharp zigzags.
- Every tile says "no earlier figures", because the demo history is only 30 days long.
- The Approved value / Waiting value / Rejected value sparklines plot invoice counts, not value.

## Plan
1. Backend (`desk.py`): the `period` block gets `spark`, a list of buckets sized to the selected period
   (Today: 24 hourly buckets up to the current hour; 7 and 30 days: daily; 90 days: 7-day buckets ending today, the oldest
   one shorter). Each bucket has `received`, `approved`, `rejected` (SAR value of invoices that arrived in it, by outcome)
   and `waiting` (SAR value of the open review queue at the end of the bucket: invoices that had arrived and not yet been
   decided). The main chart keeps its own daily `series`.
2. Portal (`Dashboard.tsx`, `styles.css`): `Spark` draws from `spark` with a fixed inset, height and zero baseline in every
   tile, a dot on the last point, a monotone cubic curve at 30 days and straight segments otherwise. Draw-in animation and
   reduced-motion rules stay. In RTL, time runs right to left.
3. Demo history: `HISTORY_DAYS` 30 to 90, same seed, so it stays deterministic. Banner text and Arabic translation say 90 days.
4. Tests: bucket sizes, snapshot of the waiting value, 90-day plan range, demo comparison present at 7 and 30 days.
5. `tools/ui_check.py`: equal height, equal inset and same baseline y for the four sparklines, and a comparison shown on
   each tile at 30 days. Before and after screenshots in `docs/ui/v5-after/sparklines/`.

## Not doing
- No new libraries. No AI calls.
