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

## Step 2a: a LangChain Gemini extractor

Plan: add a second way to read an invoice with Gemini, built on LangChain, and let either engine use it. The point is a fair comparison of the two extractors, separate from the comparison of the two engines. Nothing about the rules, the database or the portal changes.

- **Extra**: `pip install -e ".[langchain]"` (`langchain-core` and `langchain-google-genai`). The core app and the classic engine never import it; `providers.build_extractor` imports `invoice_desk/lc/extract.py` only when asked. CI installs the extra.
- **Switch**: `INVOICE_DESK_EXTRACTOR` is `raw` (the default, the hand-built `GeminiExtractor`) or `langchain`. It applies in AI mode under either engine. With `langchain`, a provider other than Gemini gets a readable error ("Gemini only for now"). If the extra is missing the error says how to install it.
- **Extractor**: `LangChainGeminiExtractor(llm)` builds a `ChatGoogleGenerativeAI` from the per-request model and key (temperature 0), calls `with_structured_output(InvoiceFields, include_raw=True)`, and maps the answer through the existing `normalise()` into the existing `Extraction`. The rules see the same shape as before. Its `extractor` name is `gemini-langchain`, so the two can be told apart in the run's details.
- **Input**: images go in as image parts, PDFs as up to three rendered page images (the same `_pdf_pages_png` as the other adapters), everything else as text inside `<invoice>` tags. This differs from the raw extractor, which sends a PDF file as is. That is a real difference to keep in mind when comparing.
- **Prompt**: the same `SYSTEM_PROMPT` as every other adapter, including the guard against instructions hidden in the document. Only the sentence about how to answer is replaced, because the structure is now enforced by the schema instead of by asking for JSON.
- **Schema**: `InvoiceFields`, `LineItem` and `FieldConfidence` in `lc/extract.py`. Per-field confidence is a list of `{field, confidence}` rather than a free-form object, because Gemini's structured output handles lists of objects more reliably than objects with open key names.
- **Errors**: a model answer that does not fit the schema, a blocked answer, a bad key, a rate limit and an unknown model all become a `ProviderError` with a short message. The key is replaced with `[key]` in any text that is shown, and the original exception is not chained, because it may quote the key.
- **Tests**: `tests/test_lc_extract.py`, no network. A stub chat model returns a known `InvoiceFields`, and the same answer is also run through the raw extractor to show both give identical fields.
- **Hands-on**: `py tools/graph_demo.py extract <sample> --stack raw|langchain` (see [Hands-on: extractors](#hands-on-extractors)).

### Hands-on: extractors

```powershell
py -m pip install -e ".[graph,langchain]"
$env:GEMINI_API_KEY = "<your key>"
py tools/graph_demo.py extract inv-001 --stack raw
py tools/graph_demo.py extract inv-001 --stack langchain
```

Each call reads one sample with one extractor and nothing else (no rules, no graph, nothing stored), then prints the fields, the ones that differ from the answer key, tokens in and out, and latency. The key is read from your environment and never printed.

To run the app with the LangChain extractor: `$env:INVOICE_DESK_EXTRACTOR = "langchain"`, start the server, and choose Google Gemini with your key in Settings and AI mode when you upload. It works the same with `$env:INVOICE_DESK_ENGINE = "graph"`.

## Glossary: LangChain

- **Chat model abstraction**: one interface for talking to a chat model, whichever company makes it. You give it a list of messages (system, human, AI) and get a message back. `ChatGoogleGenerativeAI` is the Gemini implementation. The rest of the code deals with the interface, so changing the model provider changes one line. Here `LangChainGeminiExtractor` builds one from the model name and key, and a test stub replaces it.
- **Runnable and `invoke`**: a Runnable is anything LangChain can run: a chat model, a prompt, a parser, a chain of those. They all share the same methods, and `invoke(input)` runs one call and returns the result. Because everything is a Runnable, pieces can be joined with `|` into a chain, and the result is itself a Runnable. Here `with_structured_output(...)` returns a Runnable and the extractor calls `.invoke([system, human])` on it.
- **`with_structured_output`**: wraps a chat model so that it answers in a given shape. LangChain tells Gemini the schema, asks it to answer in that shape, and parses the reply into your type. Compare the raw extractor, which asks for JSON in the prompt and then cleans the text up by hand (`parse_json_loose`). Here it is called with `InvoiceFields`.
- **Pydantic schema**: a Python class whose fields have types and descriptions. It does three jobs at once: it generates the JSON schema sent to the model, it checks the model's answer, and it gives the code a typed object. The `Field(description=...)` text is read by the model, so it is written as an instruction ("digits only", "never calculate it"). Here `InvoiceFields`, `LineItem` and `FieldConfidence`.
- **`include_raw` and usage metadata**: by default `with_structured_output` returns only the parsed object, and the token counts and the model's own message are thrown away. With `include_raw=True` it returns `{"raw": the model's message, "parsed": the object or None, "parsing_error": the reason or None}`. The raw message carries `usage_metadata` (`input_tokens`, `output_tokens`), which is where the extractor gets its token counts. It also means a bad answer arrives as a value (`parsed` is `None`) instead of an exception, so it can become a readable error.
- **Why the rule engine stays outside LangChain**: for the same reasons it stays outside the graph (see [above](#why-the-rule-engine-stays-plain-code)). LangChain is for calling a model that can be wrong and needs a schema, a retry and a parser. The rule engine is not a model call: it is deterministic code over data that people edit and audit. Putting it inside LangChain would add a dependency to the part that most needs to be simple and provable, and the app would no longer run its decisions without the extra installed. The boundary is the `Extraction`: LangChain's job ends when it has produced one, and the rules start from there.

## Findings

### The raw Gemini extractor left iban and po_number empty (step 2b, Part A)

**What happened.** In a live test of `graph_demo.py extract inv-083 --stack raw`, Gemini read the IBAN and the PO number but wrote them only in its notes. The `iban` and `po_number` fields stayed empty. In AI mode that silently switches off the changed-IBAN check (`vendor_iban`) and the PO check (`po_amount`): both rules return `skip` ("no IBAN on the invoice", "no PO number on the invoice"), which does not block, so an invoice with a new bank account could go through without the hold it should get.

**Why.** `JSON_PROMPT` (in `extractors.py`, used by the raw Gemini adapter and the OpenAI-compatible ones) lists the keys the model must return, and the list stopped at `qr_payload` and `line_items`. `iban`, `po_number` and `invoice_type` were added to the desk's fields later and never to that list, so the model had no key to put them in. The Claude extractor and the LangChain extractor were not affected, because they send the full schema (`INVOICE_SCHEMA`, `InvoiceFields`).

**Why the evaluation did not see it.** It scored only the 12 scalar fields (`SCALARS`), and `iban` and `po_number` are not among them. A reader that never filled them lost no points.

**Fix.**
- `evaluation.py`: `iban` and `po_number` are scored on every sample whose answer key has them (12 samples, inv-079 to inv-090; a null in the key is scored too). `fields_total` is now per sample (12 or 14), and `by_field` lists both.
- `JSON_PROMPT` names `invoice_type`, `iban`, `po_number` and `vat_category`, and says to put the IBAN and the PO number in their own keys, never only in notes.
- `normalise()` accepts a few other key names a model may use (`IBAN`, `purchase_order_number` and similar). If a field is still empty and the model's notes hold exactly one Saudi IBAN or one PO number, the value is moved to the field and a note says so ("iban was taken from the reader's notes"). Two different IBANs in the notes, or none, leave the field empty.
- Tests: `tests/test_extractors.py` (the prompt asks for both keys; a fake answer like the live one, with both values only in notes, fills both fields; other key names; two IBANs leave the field empty) and `tests/test_eval.py` (a reader that drops both fields loses points on those samples).

**Effect on the rule-based scores** (`py -m invoice_desk.evaluation`, all 92 samples). The built-in reader already read all 24 values correctly, so its figures rise a little and nothing else moves:

| | Before | After |
|---|---|---|
| Fields scored | 1,104 | 1,128 |
| Fields right | 942 | 966 |
| Field accuracy | 85.33% | 85.64% |
| `iban` / `po_number` | not scored | 100% / 100% (12 samples each) |
| txt fields | 648 / 684 | 666 / 702 |
| pdf fields | 180 / 180 | 182 / 182 |
| xml fields | 96 / 96 | 100 / 100 |
| Decision agreement | 85.87% | 85.87% (scoring only, no decision changes) |

Stored AI evaluation results from before the change keep 12 scored fields per sample until those samples are evaluated again, so AI totals mix the two until then.

## Next steps (not done yet)

- Compare the two extractors on the sample set (accuracy, tokens, latency) and write down what was found.

- AI copilot mode in the graph; it needs the key on resume, which must not go into the state.
