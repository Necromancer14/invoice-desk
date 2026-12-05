# Review flow as a LangGraph graph

A learning track on the `langgraph` branch. It rebuilds what `Desk.process()` does as a graph, so the two can be compared. Nothing here is merged into `dev` or `main`, and the core app does not import langgraph (it is the optional `graph` extra).

Step 1a covers the graph without a pause for a person and without a checkpointer. Both come in later steps.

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
| `mode` | reading mode of the run, `rules` or `ai` |
| `fields` | what the reader extracted |
| `extraction` | reader metadata (confidence, extractor, model, notes) |
| `results` | one entry per rule that ran |
| `route` | which node the check step chose |
| `proposal` | the copilot's advice, if it ran |
| `human` | the reviewer's decision (empty until the interrupt step) |
| `status` | `approved`, `rejected` or `needs_review` |
| `trace` | steps from every node, joined with an append reducer |

The AI key is not in the state. `build_graph(desk, llm)` holds it in a closure that only the extract node uses, so a checkpointer added later cannot save it.

## Nodes

| Node | Does | Returns |
|---|---|---|
| `extract` | `desk.read_invoice` | `fields`, `extraction`, trace steps |
| `check` | runs the rules, picks the route | `results`, `route`, a validate step |
| `copilot` | rule-based `agent.investigate`, mode `rules` | `proposal`, a step. Never `status` |
| `human_review` | sets status `needs_review` (for now the graph ends here) | `status`, a route step |
| `auto_approve` | sets status `approved` | `status`, a route step |
| `auto_reject` | sets status `rejected` | `status`, a route step |
| `finalize` | checks a status was set | a finalize step |

`run_graph(desk, rid)` starts the run, streams the graph, then stores the result with `save_outcome`. On any error it stores a failed run with `fail_run`.

## Edges

```
START -> extract -> check -> (route)
  auto_reject  -> finalize
  auto_approve -> finalize
  human_review -> finalize
  copilot      -> human_review -> finalize
finalize -> END
```

`route_for` picks the branch, in this order:

1. A failed reject-severity rule goes to `auto_reject`.
2. A failed `min_confidence` rule (unreadable or low confidence) goes straight to `human_review`. A copilot has nothing to check on a file nobody could read.
3. Any other failed review-severity rule goes to `copilot`, then `human_review`.
4. Everything passes: `auto_approve`, or `human_review` when the auto-approve setting is off.

A failed rule of severity info never blocks, as in `decide()`.

The copilot has one exit, to `human_review`. There is no edge from `copilot` to `auto_approve`, and the node returns no `status`, so it cannot approve anything. Its proposal may say "approve" as advice; a person still decides. A test checks the edges and the returned keys.

### One detail about the copilot and the database

The rule-based copilot reads the run from the database and refuses runs that are not waiting for review. So the `copilot` node first stores the run as `needs_review` with `save_outcome(..., audit=False)`, then investigates. The runner stores the final outcome afterwards with the audit row, so there is one `run.decision` row per run. A test checks this.

## Why the rule engine stays plain code

- The rules are data in SQLite, edited by people, versioned, and shown in the portal. A graph node is code, so putting each rule in a node would move business rules out of reach of the people who own them.
- The engine is deterministic and already tested. A graph adds nothing to a function that takes fields and returns pass or fail.
- The decision is where trust matters. Keeping it as ordinary, readable code makes it easy to audit and to prove the same answer comes out as before.
- The graph is for the flow around the rules: what happens next, who is asked, what can be paused and resumed. That is what LangGraph is good at.

## Parity

`tests/test_graph.py` sends all 92 evaluation invoices through the old flow and through the graph, on two fresh desks, in the same order, and compares status and the failed checks for each one. Any difference is listed in the failure message. Result at the time of writing: 92 of 92 identical.

The graph stores two extra trace steps the old flow does not (`copilot` on that path, and `finalize`). Everything else in the stored trace is the same.

## Glossary

- **StateGraph**: the builder class from langgraph. You give it a state type, add nodes and edges, then compile it. In this repo, `build_graph` in `graph/build.py` creates `StateGraph(ReviewState)`.
- **Node**: one step, a function that takes the state and returns the keys it changed. Here the seven functions in `graph/nodes.py`, such as `extract` and `check`.
- **State**: the shared record that moves through the graph, so each node sees what the earlier ones produced. Here `ReviewState` in `graph/state.py`.
- **Reducer**: a rule for how a returned value is combined with what is already in that key, instead of replacing it. Here `trace` uses `operator.add`, so every node's steps are appended and none are lost.
- **Conditional edge**: an edge whose destination is chosen at run time by a function. Here `route` after `check` picks `auto_approve`, `auto_reject`, `copilot` or `human_review`.
- **Compile**: turns the builder into a runnable graph and checks it is well formed (no missing nodes or dead ends). Here `g.compile()` at the end of `build_graph`; the compiled graph is what `run_graph` streams.

## Next steps (not done yet)

- 1b: pause at `human_review` with an interrupt, and a SQLite checkpointer so a paused run survives a restart.
- Resume from the portal's review action.
