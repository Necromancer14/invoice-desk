# Demo snapshot: a finished history on first sign-in

## What goes wrong today (confirmed from the code)

`api.autoload_demo` calls `Desk.load_demo`. For every one of the 317 plan items it:

1. `submit(..., defer=True)` stores the run as `queued`, stamped with `self._now()`. Every run is dated "now".
2. Later, one pool job takes the runs in date order, runs each through the full engine (reader, QR scan, rules, and under
   `INVOICE_DESK_ENGINE=graph` a LangGraph run with a checkpoint write per node; a history invoice that lands in review is
   then resumed through the graph again), and finally `_backdate` moves the run to its planned date.

Why the dashboard moves:

- `_figures()` counts `len(rows)` as "received" and `_period()` selects rows by `created_at`, so while a run is still
  `queued` it is a current-window invoice dated now. The 7-day count starts near 317 and falls to about 34 as runs are
  processed and moved to their real dates (133 was the first poll on the live page).
- The value tiles only add up runs with a final status, so they sit at 0 SAR while everything is still queued.
- A history invoice that needs a person is `needs_review` for a moment before `load_demo` decides it, so the queue shows
  1, 0, 1, 2, 3, 4, 6 as the loader walks through the history.
- Cost: 317 full engine runs on a slow CPU, plus a database commit per update and a checkpoint write per graph step. The
  disk is reset on every cold start on Render, so this repeats every time.

## Fix

1. **Snapshot.** `tools/build_demo_snapshot.py` runs the whole demo plan through the real engine once (graph engine,
   default rules, demo vendor master) and writes the finished rows to `data/demo_snapshot.json.gz`: run, fields,
   extraction, results, decision, `decided_at`, trace, matching audit rows and proposals.
   *Committed, not built in the Dockerfile.* The output is reviewable in a diff, the staleness test can check it in CI, the
   image build stays fast, and the image does not depend on the build machine. The cost is that someone has to rebuild it
   when the rules change; the staleness test fails until they do.
2. **Dates.** The snapshot is built for a fixed anchor day. At sign-in it is moved to the real today by a whole number of
   weeks (so the weekend dips stay on Fridays and Saturdays). Invoice text is re-rendered from the stored "draft" (the
   random choices behind each invoice) for the new dates, and every date in the stored fields, results and notes is moved
   by the same number of days. The 6 queue samples and the other welcome samples are real files with fixed text, so they
   are dated relative to today without changing their content.
3. **One transaction.** All rows (runs, audit rows, proposals) go in together with their real `created_at`, the 6
   review-queue invoices included, as finished `needs_review` rows. The live engine then reads those 6 again in the
   background (`Desk.adopt_for_graph`) and parks each at `human_review`, so under the graph engine they have real
   checkpoints and Approve resumes them. Nothing stored or counted changes while it does (a test compares every figure
   before and after), and an Approve that arrives first waits for the thread. Measured first: reading 6 invoices live plus
   the first-use LangGraph imports took about 7 s at full CPU, so keeping them out of the figures was the only way to
   reach 5 s.
4. **`created_at` is set at insert.** `Desk.submit` takes `created_at`; the old `_backdate` is replaced by `_retime`, which
   only moves a live run's trace, audit and `updated_at` stamps next to its (already correct) `created_at`. `load_demo`
   (kept for rule sets that differ from the snapshot's) uses the same path.
5. **Queued and processing runs are not counted** in the period figures, series, sparklines or value tiles. They show only in
   the "Reading N invoices" line.
6. **No moving figures.** The snapshot already holds the final queue counts, so there is nothing to wait for. For the
   fallback load (rules differ from the snapshot's), the portal shows the tile skeleton until the first stable state (no
   queued or processing runs), then draws the figures once. A warm-up thread reads the snapshot and opens the checkpointer
   before the first sign-in.
7. **Staleness guard.** The snapshot stores a fingerprint of the rules, the vendor master, POs and the auto-approve setting.
   If the live database differs, the loader falls back to the live path. A test re-runs a deterministic sample of at least
   20 snapshot invoices (every kind, history and welcome) through the live engine, classic and graph, at two different date
   shifts, and compares fields, results and decisions.
7. **Demo note.** `/api/health` gains `resets_on_restart` (in-memory database, or `INVOICE_DESK_EPHEMERAL=1`, which the
   Dockerfile sets), and the note shows "Resets on restart" again on Render.

Rebuild after changing rules, the extractor or the demo generator: `py tools/build_demo_snapshot.py`, then `py -m pytest -q`.

## Measurements

`tools/measure_demo_load.py` starts the app (graph engine, one worker, file database), signs in, and polls the API until
the dashboard is complete and stable. It reports seconds, peak memory of the server process, and the snapshot size.
