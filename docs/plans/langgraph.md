# Review flow as a LangGraph graph

A learning track on the `langgraph` branch. It rebuilds what `Desk.process()` does as a graph, so the two can be compared. Nothing here is merged into `dev` or `main`, and the core app does not import langgraph (it is the optional `graph` extra).

Step 1a built the graph without a pause for a person and without a checkpointer. Step 1b adds both: `human_review` pauses with `interrupt()`, and a SQLite checkpointer keeps the paused run so it can be resumed after a restart (see [Step 1b](#step-1b-pause-and-resume) and [langgraph-hitl.md](langgraph-hitl.md)).

The diagram is in [langgraph-graph.md](langgraph-graph.md). It is generated from the compiled graph by `write_mermaid`.

## Why a refactor first

`Desk.process()` did everything in one method. It is now four small methods, and `process()` calls them in the same order:

| Method | What it does |
|---|---|
| `start_run(rid)` | marks the run as processing, returns the first trace step (ingest) |
| `read_invoice(rid, llm, trace)` | extractor plus QR scan, returns `(fields, extraction meta)` |
| `save_outcome(rid, fields, meta, results, decision, trace)` | updates the run row, then writes the `run.decision` audit row |
| `fail_run(rid, trace, exc)` | stores a failed run and its audit row |

The graph reuses all four, so the old flow and the graph cannot drift apart in how they read or store an invoice.

## State

`ReviewState` (`graph/state.py`) is a `TypedDict`. A node returns only the keys it changes.

| Key | Meaning |
|---|---|
| `run_id` | the stored invoice |
| `filename` | its file name, for the reviewer |
| `mode` | reading mode of the run, `rules` or `ai` |
| `fields` | what the reader extracted |
| `extraction` | reader metadata (confidence, extractor, model, notes) |
| `results` | one entry per rule that ran |
| `route` | which node the check step chose |
| `proposal` | the copilot's advice, if it ran |
| `human` | the reviewer's answer after a resume: decision, edits, changed fields, note, actor |
| `status` | `approved`, `rejected`, `needs_review`, or `approved_human` / `rejected_human` after a person decided |
| `trace` | steps from every node, joined with an append reducer |

The AI key is not in the state. `build_graph(desk, llm)` holds it in a closure that only the extract node uses, so a checkpointer added later cannot save it.

## Nodes

| Node | Does | Returns |
|---|---|---|
| `extract` | `desk.read_invoice` | `fields`, `extraction`, trace steps |
| `check` | runs the rules, picks the route | `results`, `route`, a validate step |
| `copilot` | rule-based `agent.investigate`, mode `rules` | `proposal`, a step. Never `status` |
| `queue_review` | stores the run as `needs_review` with its `run.decision` row (1b) | `status`, a route step |
| `human_review` | pauses with `interrupt(payload)`; on resume checks the answer and re-runs the rules on edits | `human`, `results`, `status`, a step |
| `auto_approve` | sets status `approved` | `status`, a route step |
| `auto_reject` | sets status `rejected` | `status`, a route step |
| `finalize` | stores the outcome: `save_outcome`, or `Desk.review` after a person decided | a finalize step |

`run_graph(desk, rid)` (step 1a, no checkpointer, no pause) starts the run and streams the graph; `finalize` stores the result. On any error it stores a failed run with `fail_run`. Step 1b adds `start`, `resume` and `pending` in the same module.

## Edges

```
START -> extract -> check -> (route)
  auto_reject  -> finalize
  auto_approve -> finalize
  human_review -> queue_review -> human_review -> finalize
  copilot      -> queue_review -> human_review -> finalize
finalize -> END
```

The route is still called `human_review`; since step 1b it passes through `queue_review` first (a path map on the conditional edge).

`route_for` picks the branch, in this order:

1. A failed reject-severity rule goes to `auto_reject`.
2. A failed `min_confidence` rule (unreadable or low confidence) goes straight to `human_review`. A copilot has nothing to check on a file nobody could read.
3. Any other failed review-severity rule goes to `copilot`, then `human_review`.
4. Everything passes: `auto_approve`, or `human_review` when the auto-approve setting is off.

A failed rule of severity info never blocks, as in `decide()`.

The copilot has one exit, to `queue_review` and then `human_review`. There is no edge from `copilot` to `auto_approve`, and the node returns no `status`, so it cannot approve anything. Its proposal may say "approve" as advice; a person still decides. A test checks the edges and the returned keys.

### One detail about the copilot and the database

The rule-based copilot reads the run from the database and refuses runs that are not waiting for review. So the `copilot` node first stores the run as `needs_review` with `save_outcome(..., audit=False)`, then investigates. `queue_review` stores it again with the audit row, so there is one `run.decision` row per run. A test checks this.

## Why the rule engine stays plain code

- The rules are data in SQLite, edited by people, versioned, and shown in the portal. A graph node is code, so putting each rule in a node would move business rules out of reach of the people who own them.
- The engine is deterministic and already tested. A graph adds nothing to a function that takes fields and returns pass or fail.
- The decision is where trust matters. Keeping it as ordinary, readable code makes it easy to audit and to prove the same answer comes out as before.
- The graph is for the flow around the rules: what happens next, who is asked, what can be paused and resumed. That is what LangGraph is good at.

## Parity

`tests/test_graph.py` sends all 92 evaluation invoices through the old flow and through the graph, on two fresh desks, in the same order, and compares status and the failed checks for each one. Any difference is listed in the failure message. Result at the time of writing: 92 of 92 identical.

The graph stores two extra trace steps the old flow does not (`copilot` on that path, and `finalize`). Everything else in the stored trace is the same.

## Step 1b: pause and resume

`graph/runner.py`:

| Function | What it does |
|---|---|
| `start(desk, rid)` | runs the invoice on thread `run-<id>` until the end or the pause. Returns `{status: "paused", payload}` or the stored status. Calling it again returns the same pause or status, or carries on from the last checkpoint if the process died part way |
| `resume(desk, rid, decision, edits, note, actor)` | checks the answer first (a bad one leaves the run paused), then `Command(resume=...)`. `finalize` stores the decision through `Desk.review`, with the reviewer as the audit actor. Raises `NotPaused` if the run is not waiting |
| `pending(desk)` | every thread in the checkpointer, then `get_state`, `state.next` and the interrupt payload; leaves out runs that are no longer `needs_review` in the desk database |

The payload holds the run id, file name, route, fields, confidence, failed checks and the copilot's proposal (if any). It is built from the state alone, and the AI key is never in the state.

Checkpoints go to their own file, `INVOICE_DESK_GRAPH_DB` (default `data/graph-checkpoints.sqlite`, gitignored), not the desk database.

### Safe to run twice

A node can run more than once for the same invoice: after a crash the graph restarts the node that was running, and `human_review` re-runs from its first line on every resume. So:

- `DB.transaction()` commits a group of writes together or not at all.
- `copilot`: the provisional save, the proposal and the `agent.*` audit rows are one transaction. If a graph proposal for the run already exists, it is reused and nothing is written.
- `save_outcome` writes `run.decision` only if there is none since the run's last `run.submit` or `run.reprocess`.
- `finalize` leaves a run alone if it already carries a person's decision.
- `human_review` writes nothing at all. `queue_review` exists so the run is in the review queue before the pause.

A test makes the copilot crash right after its writes, checks nothing was kept, then starts again from a new process and checks there is one proposal and one decision row.

### Hands-on

`tools/graph_demo.py` (`load`, `pending`, `show <id>`, `resume <id> approve|reject`, `reset`) uses `data/graph-demo.sqlite` as the desk database. Each command is a new process, so pausing, closing the terminal and resuming later is the normal way to use it.

## Running the app on the graph engine

`INVOICE_DESK_ENGINE` is `classic` (the default) or `graph`. Under `classic` nothing changes and langgraph is never imported. Under `graph`:

- `Desk.submit` and `Desk.reprocess` run `runner.start` in the same worker pool, instead of `Desk.process`. A run that needs a person pauses at `human_review` and sits in the review queue (status `needs_review`), so the queue and its badge come from the desk database as before.
- `POST /api/runs/{id}/review` goes through `Desk.decide_review`: a run with a paused graph thread is resumed with `runner.resume`; any other run (made before the switch, or by the classic engine) goes through `Desk.review`. A bad answer, such as a rejection without a note, is refused before the graph is touched and the run stays paused.
- Reprocess deletes the run's old thread, then starts a fresh one. Reset deletes every thread.
- `/api/health` reports `engine`.
- The technical trace in run detail shows `copilot` ("Copilot suggestion"), `queue_review` ("Queued for review") and `finalize` ("Decision saved"), in English and Arabic.

Checkpoints go to `INVOICE_DESK_GRAPH_DB` if set. Otherwise they go to `<INVOICE_DESK_DB>.graph` next to the desk database, or to memory when the desk database is in memory (so paused reviews do not survive a restart without a database file). Keep the two files together: a checkpoint file from another database is refused with a clear error.

Start the server (PowerShell, from the repo root; the first line is needed once):

```powershell
py -m pip install -e ".[graph]"
$env:INVOICE_DESK_ENGINE = "graph"
$env:INVOICE_DESK_DB = "data/engine-demo.sqlite"
py -m uvicorn invoice_desk.api:app --port 8000
```

Open http://localhost:8000, pick a role and load the welcome samples. Check `http://localhost:8000/api/health` shows `"engine": "graph"`. To test a restart, leave a run waiting in Review, stop the server with Ctrl+C, start it again with the same three lines (without the pip line) and approve the run: it resumes from `data/engine-demo.sqlite.graph`. To go back to the classic flow in the same window, remove the variables: `Remove-Item Env:INVOICE_DESK_ENGINE, Env:INVOICE_DESK_DB`.

Tests: `tests/test_engine.py` runs the key API tests under both engines (submit, automatic outcomes, review approve and reject, rejection without a note, reprocess, review queue and badge, the welcome set at 11 approved, 6 in review and 3 rejected), and checks restart, reset, runs made before the switch, and that the classic engine does not import langgraph.

## Glossary

- **StateGraph**: the builder class from langgraph. You give it a state type, add nodes and edges, then compile it. In this repo, `build_graph` in `graph/build.py` creates `StateGraph(ReviewState)`.
- **Node**: one step, a function that takes the state and returns the keys it changed. Here the seven functions in `graph/nodes.py`, such as `extract` and `check`.
- **State**: the shared record that moves through the graph, so each node sees what the earlier ones produced. Here `ReviewState` in `graph/state.py`.
- **Reducer**: a rule for how a returned value is combined with what is already in that key, instead of replacing it. Here `trace` uses `operator.add`, so every node's steps are appended and none are lost.
- **Conditional edge**: an edge whose destination is chosen at run time by a function. Here `route` after `check` picks `auto_approve`, `auto_reject`, `copilot` or `human_review`.
- **Compile**: turns the builder into a runnable graph and checks it is well formed (no missing nodes or dead ends). Here `g.compile(checkpointer=...)` at the end of `build_graph`; the compiled graph is what `run_graph`, `start` and `resume` run.
- **Checkpointer**: saves the state after every step, per thread, so a run can stop and continue later. Here a `SqliteSaver` from `open_checkpointer()` in `graph/build.py`, on the file `INVOICE_DESK_GRAPH_DB` (default `data/graph-checkpoints.sqlite`). Without one, `interrupt()` cannot work, so `run_graph` builds the graph without it and does not pause.
- **thread_id**: the key that groups one run's checkpoints. Here one thread per invoice, `"run-<id>"`, made by `thread()` in `graph/runner.py`. `pending` lists the threads in the checkpointer to find paused runs.
- **interrupt**: a call inside a node that stops the graph and hands a payload to whoever is running it. The checkpointer keeps the paused state. Here `human_review` in `graph/nodes.py` calls it (passed in from `build.py` as `ask`) with the payload from `review_payload`. The caller sees it in `get_state(...).interrupts`; `start` returns it as `{status: "paused", payload}`.
- **Command(resume=...)**: how a paused graph is continued. The value becomes the return value of `interrupt()` inside the node. Here `resume()` in `graph/runner.py` sends `Command(resume={decision, edits, note, actor})`.
- **Durable execution**: a run outlives the process that started it. Every step is checkpointed, so after a restart (or a crash) the graph continues from the last saved step instead of from the beginning. Here a paused run can be resumed from a new terminal with `tools/graph_demo.py`, and `start` carries a half-finished thread on from its last checkpoint. `test_a_paused_run_survives_a_restart` and `test_a_crash_inside_the_copilot_leaves_nothing_and_a_second_start_carries_on` in `tests/test_graph_hitl.py` check it.
- **Node re-runs from the start on resume**: LangGraph does not continue from the line where `interrupt()` was called. On resume it runs the whole node again from its first line, and this time `interrupt()` returns the resume value. So anything before the call runs twice. Here `human_review` only builds the payload from the state before the call (the comment in the node explains why), and the database write it would otherwise need lives in `queue_review`, a node of its own. The same idea is behind the idempotent `copilot`, `save_outcome` and `finalize`: any node may run again.

## Next steps (not done yet)

- AI copilot mode in the graph; it needs the key on resume, which must not go into the state.
