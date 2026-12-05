# Step 1b: pause for a person, resume later, survive a restart

Branch `langgraph`. Builds on step 1a ([langgraph.md](langgraph.md)).

## Goal

`human_review` pauses the graph with `interrupt()`. A SQLite checkpointer keeps the paused run, so it can be resumed in a new process with `Command(resume=...)`.

## Plan

1. **Checkpointer.** `open_checkpointer(path=None)` in `graph/build.py` returns a `SqliteSaver` on the file named by `INVOICE_DESK_GRAPH_DB` (default `data/graph-checkpoints.sqlite`, gitignored). `build_graph(desk, checkpointer=None, llm=None)` passes it to `compile()`. One thread per invoice: `thread_id = "run-<id>"`.
2. **A new node, `queue_review`,** before `human_review`. It stores the run as `needs_review` with its `run.decision` audit row, so the portal and `pending` see it while it waits. This has to be its own node: `human_review` re-runs from its first line on resume, so it may not write anything before `interrupt()`.
3. **`human_review`.** Builds the payload from the state only (run id, file name, fields, failed checks, copilot proposal), calls `interrupt(payload)`, then validates the answer with `review_edits()` (the checks `Desk.review()` uses, moved into one function both call) and re-runs the rules when there are edits. Without a checkpointer (`run_graph`, step 1a) it does not pause and the run stays `needs_review`.
4. **`finalize`** stores the outcome. Auto paths: `save_outcome`. After a person decided: `Desk.review()`, so the reviewer is the audit actor and the same database path is used. Skipped if the run already carries a human decision.
5. **Idempotency.**
   - `DB.transaction()`: writes inside it are committed together or not at all.
   - `copilot`: if a graph proposal for this run already exists, reuse it; otherwise the provisional save and the whole investigation (proposal plus `agent.*` audit rows) run in one transaction.
   - `save_outcome`: writes the `run.decision` row only if the run has none since its last `run.submit` / `run.reprocess`. The update and the audit row are one transaction.
   - `Desk.review`: the update and the audit row are one transaction.
6. **`graph/runner.py`.** `start(desk, rid)`, `resume(desk, rid, decision, edits, note, actor)`, `pending(desk)`. `start` on a thread that already exists returns the pause, or the final status, or carries on from the last checkpoint after a crash. `resume` on a run that is not paused raises `NotPaused`. `run_graph` stays for the step 1a tests.
7. **`tools/graph_demo.py`**: `load`, `pending`, `show <id>`, `resume <id> approve|reject [--note] [--edit k=v]`, `reset`. Desk database `data/graph-demo.sqlite` (gitignored).
8. **Tests** in `tests/test_graph_hitl.py`. One assertion in `tests/test_graph.py` changes: the copilot's only exit is now `queue_review` (still never an approval).
9. **Docs**: glossary entries in `langgraph.md`, regenerated `langgraph-graph.md`.
