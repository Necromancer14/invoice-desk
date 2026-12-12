# Dashboard figure tiles: sparklines, before and after

The four tiles (Invoices received, Approved value, Waiting for review value, Rejected value) with the demo data.
`before-*` is the portal as committed at `f02e07c`, with the 30-day demo history it had then. `after-*` is the portal with
consistent sparklines and the 90-day demo history.

Names are `<before|after>-<period>d-<lang>-<theme>.png`; periods are 1 (Today), 7, 30 and 90 days. Only 30 days was
captured before. Animations are off so the lines are fully drawn.

What changed:

- Each sparkline sits inside the tile's padding with the same inset, height and zero baseline in all four tiles.
- Buckets follow the period: Today by the hour, 7 and 30 days by the day, 90 days by the week. 30 days is drawn as a
  smooth monotone curve; the others as straight segments.
- Approved, waiting and rejected plot SAR value (they plotted counts before). Waiting plots the open queue at the end of
  each bucket.
- A dot marks the latest point. In Arabic time runs right to left.

To make them again, start a server (`py -m uvicorn invoice_desk.api:app --port 8000`), then run
`py tools/spark_shots.py docs/ui/v5-after/sparklines after --periods=30,7,1,90`. It resets the demo data.
