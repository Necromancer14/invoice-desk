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

The AI key is not in the state. `build_graph(desk, llm)` holds it in a closure that only the extract and copilot nodes use (the copilot since step 2b), so the checkpointer cannot save it.

## Nodes

| Node | Does | Returns |
|---|---|---|
| `extract` | `desk.read_invoice` | `fields`, `extraction`, trace steps |
| `check` | runs the rules, picks the route | `results`, `route`, a validate step |
| `copilot` | `agent.investigate`: rule-based, or Gemini for an AI-mode run with a Gemini key (step 2b) | `proposal`, a step. Never `status` |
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

## Step 2b: the copilot on LangChain tools

Plan: rebuild the Gemini copilot (today a hand-built loop in `agent.investigate_gemini`) with LangChain tools and a small LangGraph loop, so the two can be compared the way the two extractors were. The copilot's rules do not change: it only suggests, it never approves or rejects, and the same code guardrails check what it writes.

- **Tools** (`lc/copilot.py`): `make_tools(inv)` builds the eight read-only tools (`get_invoice`, `find_vendor`, `vendor_history`, `iban_history`, `get_po`, `similar_invoices`, `reread`, `run_checks`) as `@tool` functions for one investigation. Each one calls the existing `Investigation.step`, so the tool code, the step records and the audit rows are the ones the raw copilot uses. The desk, the run id and the key (for `reread`) are in the closure, never in the graph state. Each docstring is written as the instruction the model reads.
- **propose**: a tool whose arguments are the Pydantic model `Proposal` (recommendation, summary in English and Arabic, reasons and context, each item with English, Arabic and a source). Calling it only hands the proposal over; the guard node decides what is kept.
- **The loop**, a subgraph built per investigation: `agent` (the chat model with `bind_tools`) -> `tools_condition` -> `tools` (a `ToolNode`) -> back to `agent`, until `propose` has been called; then `guard`. A text-only answer gets one nudge, as today.
- **Step cap**: the same 10 tool calls as today, counted in the closure (a call past the cap is answered "step limit reached; call propose now"), at most 14 model calls (counted in the state), and a `recursion_limit` as a last stop. Reaching a cap stores a hold marked unfinished, as today.
- **Guard node**: the guardrails move out of the raw loop into one function, `agent.guard_proposal`, and both stacks call it: the `run_checks` requirement after a re-read, `summary_problem` (sent back up to twice), `split_items` (drops recorded as guard steps), a rejection with no reason on a failed check sent back once and then downgraded to hold. Only then is the proposal saved.
- **Selection**: `INVOICE_DESK_COPILOT_STACK` is `raw` (default) or `langchain`. `agent.investigate(mode="ai")` reads it, so the review panel's AI copilot and the graph use the same switch. The LangChain stack needs the `graph` and `langchain` extras.
- **In the graph**: the `copilot` node uses Gemini when the run is in AI mode and the request carried a Gemini key (closed over in `build_graph`, as for `extract`). Otherwise it uses the rule-based copilot, as today. If the AI copilot fails, the node falls back to the rule-based one and says so in the trace, like the reader's fallback. The AI investigation is not wrapped in one database transaction (the transaction holds the database lock, and a model call can take seconds); the `graph_proposal` check still means a finished proposal is never made twice.
- **Key**: built into the chat model (a `SecretStr`) inside the per-request closure. Not in the state, the messages, the config or the checkpoint metadata. Errors are scrubbed of it. A test runs the copilot under a `SqliteSaver` with a dummy key and reads the checkpoint file as bytes.
- **Hands-on**: `py tools/graph_demo.py copilot <sample> --stack raw|langchain`.
- **Tests**: a fake tool-calling chat model, no network.

### What was built

The copilot subgraph, drawn from the compiled graph by `draw_mermaid` (dotted lines are conditional edges):

```mermaid
graph TD;
	__start__([<p>__start__</p>]):::first
	agent(agent)
	tools(tools<hr/><small><em>__tools = get_invoice, find_vendor, vendor_history, iban_history, get_po, similar_invoices, reread, run_checks, propose</em></small>)
	nudge(nudge)
	guard(guard)
	__end__([<p>__end__</p>]):::last
	__start__ --> agent;
	agent -.-> guard;
	agent -.-> nudge;
	agent -.-> tools;
	guard -.-> __end__;
	guard -.-> agent;
	nudge --> agent;
	tools -.-> agent;
	tools -.-> guard;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```

| Piece | Where | Does |
|---|---|---|
| `make_tools(inv)` | `lc/copilot.py` | the nine `@tool` functions for one investigation; each calls `Investigation.step` |
| `Proposal`, `Item`, `Summary` | `lc/copilot.py` | `propose`'s arguments; `as_args()` turns them into what the guard reads |
| `CopilotState` | `lc/copilot.py` | `messages` (with `add_messages`), `turns`, `rewrites`, `nudged`, `proposal`. Nothing secret |
| `build_copilot_graph` | `lc/copilot.py` | `agent`, `tools` (`ToolNode`), `nudge`, `guard`, and the three routing functions |
| `investigate_langchain` | `lc/copilot.py` | builds the model from the key, runs the subgraph with `recursion_limit`, turns provider errors into a short message without the key |
| `guard_proposal`, `step_limit_hold` | `agent.py` | the guardrails, moved out of the raw loop so both stacks share them; the raw loop now calls them too |
| `copilot_stack`, `investigate(stack=...)` | `agent.py` | the switch, read wherever the AI copilot runs (review panel, graph, demo) |
| `ai_copilot`, `copilot(llm=...)` | `graph/nodes.py` | AI copilot in AI mode with a Gemini key, else rule-based; falls back to rule-based on failure |

Routing in the loop:

- after `agent`: `tools_condition` says `tools` when the last message has tool calls. With no tool calls: `nudge` the first time, `guard` after that (which stores an unfinished hold), or `guard` once 14 model calls are used up.
- after `tools`: `guard` when `propose` was called and accepted by its schema (a `ToolMessage` without error status), or when the turns are used up; otherwise back to `agent`.
- after `guard`: `END` when a proposal was saved; otherwise back to `agent` with a `HumanMessage` saying what to fix ("The desk did not accept that proposal: ...").

Differences from the raw stack, on purpose or not, to keep in mind when comparing:

- In the raw stack a refused proposal is answered in the function response of the `propose` call. Here `propose` always answers "Received", and the guard's refusal follows as a separate user message. The model sees the same reason in other words.
- A `propose` call whose arguments do not fit the schema (say `recommendation: "Approve!"`) is refused by `ToolNode` before the guard sees it, with Pydantic's message. The raw stack refuses it in its own words.
- The LangChain stack sends the tool schemas made by LangChain from the docstrings, the type hints and the Pydantic model, so the model reads slightly different tool descriptions. The prompt is the same.

Tests: `tests/test_lc_copilot.py` (20 tests, no network): the tool factory and its schemas, the loop calling tools and stopping after `propose`, the step cap at 10 tool calls and the turn cap, the nudge, a malformed `propose`, the false "future date" reason dropped by the guard node, `run_checks` required after a re-read, the switch, readable errors without the key, the review panel's API on the LangChain stack, the key absent from the copilot's own checkpoints and from the review graph's, a suggestion to approve that leaves the run in review, the rule-based copilot without AI mode or a key, the fallback when the AI copilot fails, a crash part way, and the demo command.

### Hands-on: the copilot

```powershell
py -m pip install -e ".[graph,langchain]"
$env:GEMINI_API_KEY = "<your key>"
py tools/graph_demo.py copilot inv-083 --stack raw
py tools/graph_demo.py copilot inv-083 --stack langchain
```

Each call makes a fresh in-memory desk, loads the samples before the chosen one with the built-in reader (free, so vendor history and duplicates look as they do in the evaluation; `--no-history` skips this), reads the chosen sample the same way, and runs the AI copilot on it with one stack. It prints each tool call with short arguments, any reason or suggestion the guard dropped and why, the proposal in English and Arabic with its reasons and context, the number of tool calls, tokens in and out, and latency. Nothing is kept. Good samples to compare: inv-083 (changed IBAN: hold), inv-006 (QR disagrees: reject), inv-042 (issue date in 2031: reject), inv-001.png (unreadable: re-read, then `run_checks`).

In the app: `$env:INVOICE_DESK_COPILOT_STACK = "langchain"`, then start the server. The review panel's AI copilot uses it under either engine. Under `$env:INVOICE_DESK_ENGINE = "graph"`, an upload in AI mode with a Gemini key also runs the AI copilot inside the graph for invoices it sends to review; the run detail's technical trace shows "(Gemini, langchain stack)" on the copilot step.

## Findings

### A subgraph inherits its parent's checkpointer, and resumes from it (step 2b)

**What happened.** The first version compiled the copilot subgraph with no checkpointer, the default. Called inside the review graph's `copilot` node, it then inherits the review graph's `SqliteSaver`: its whole conversation is checkpointed under the parent's thread. A test that killed the process during the second model call, then started the run again from a new process, showed that the subgraph did not start again: it carried on from its own last checkpoint, with the old `get_invoice` call and result already in the conversation.

**Why it matters.** The investigation's working memory is not in the state. The steps taken, whether a re-read still needs `run_checks`, the latest checks and the tool-call count are in the `Investigation` object in the closure, next to the desk and the key, because they must not be checkpointed with the key's neighbours and because the raw stack keeps them there. After a restart that object is new and empty, so a resumed conversation would run with the guard's memory wiped: a re-read before the crash would no longer require `run_checks`, and the tool count would start again at zero.

**Fix.** The subgraph is compiled with `checkpointer=False`, which stops LangGraph handing the parent's checkpointer down. A crash restarts the investigation from the beginning; the `agent.step` audit rows from before the crash stay, as a true record. A test checks that the second start sends the model a fresh conversation and stores one proposal and one decision row. Checkpointing the copilot on purpose is still possible (`investigate_langchain(..., checkpointer=saver)`, each investigation on a new thread) and is how the key test reads a checkpointed conversation. The alternative, moving the working memory into the state so the subgraph can resume safely, is a larger change and is listed under next steps.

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

## Glossary: tools and the ReAct loop

- **`@tool`**: a decorator from `langchain_core.tools` that turns a Python function into a tool a model can call. The function's name becomes the tool name, its docstring the description, and its type hints (with `Annotated[..., "text"]` for each argument) the argument schema. The model only ever sees the name, the description and the schema, so the docstring is written as an instruction to the model, not as a note for programmers. Here the nine functions inside `make_tools` in `lc/copilot.py`; `propose` takes its schema from the Pydantic model `Proposal` (`@tool(args_schema=Proposal)`).
- **`bind_tools`**: attaches tool schemas to a chat model, so every call tells the model which tools it may ask for. It returns a new Runnable and leaves the model itself unchanged. Here `model.bind_tools(tools)` in `build_copilot_graph`; the `agent` node calls the bound model.
- **`tool_calls`**: the list on an `AIMessage` of the tools the model asked for, each `{name, args, id}`. The model does not run anything: it only asks. Here `tools_condition` looks at it, and the guard reads `propose`'s arguments from it (`proposed_args`).
- **`ToolMessage`**: the answer to one tool call, linked to it by `tool_call_id`, with `status` `success` or `error`. It goes back into the conversation so the model sees what the tool returned. Here each tool returns JSON text, which `ToolNode` wraps in a `ToolMessage`; a `propose` with bad arguments comes back with status `error`.
- **`ToolNode`**: a prebuilt LangGraph node (`langgraph.prebuilt`) that runs every tool call in the last `AIMessage` and returns one `ToolMessage` per call. Arguments that do not fit a tool's schema become an error `ToolMessage` instead of an exception, so the model can try again. Here the `tools` node.
- **`tools_condition`**: a prebuilt routing function: `"tools"` if the last message has tool calls, otherwise `"__end__"`. Here `after_agent` calls it and turns its `"__end__"` into `nudge` or `guard`, because this loop must not end without a proposal.
- **The ReAct loop**: "reason and act". The model thinks, asks for a tool, sees the result, and repeats until it can answer. In LangGraph it is two nodes in a cycle: a model node and a tool node, joined by `tools_condition`. Here `agent` and `tools`, with two additions: a cap on the steps, and a `guard` between the model's answer and anything being saved. The model chooses what to look at; code decides what may be said.
- **`add_messages`**: the reducer for a list of messages. A node returns only its new messages and `add_messages` appends them; a message with an id that is already there replaces the old one instead of being added twice. Here `messages: Annotated[list[AnyMessage], add_messages]` in `CopilotState`. The review graph's `trace` uses `operator.add`, which can only append.
- **Why secrets never go in state**: the state is what a checkpointer writes to disk after every step, together with the config's metadata, and it is what `get_state`, streaming and tracing tools show. Anything in it is stored, copied and displayed. A key in the state would be in the checkpoint file in plain text, long after the request that brought it. So the key stays where nothing is saved: the chat model object (a `SecretStr`) and the `reread` extractor, both built per request inside closures (`build_graph`, `make_tools`, `build_copilot_graph`). The state holds messages and counters only. `test_the_key_never_reaches_the_copilots_checkpoints` and `test_the_key_never_reaches_the_review_graphs_checkpoint_file` read the checkpoint files as bytes to check it. The same reasoning is why the copilot's working memory is in the closure too, and why that subgraph is not resumed from a checkpoint (see [Findings](#findings)).

## Phase 3: LangSmith tracing and evaluation

The plan is in [langsmith.md](langsmith.md). In short: tracing is off unless you set `LANGSMITH_TRACING=true` and `LANGSMITH_API_KEY`; `tools/langsmith_eval.py` uploads the 92 samples as a dataset, runs one experiment per target with code evaluators, and writes `docs/plans/langsmith-results.md` (it does not exist until you run the report) from the latest ones. The core app and the classic engine never import `langsmith` (`src/invoice_desk/tracing.py` imports it only when tracing is on). Every call to LangSmith and to Gemini is made by you, by hand.

What is traced: the root `process_invoice` (`Desk.run_engine`), then `extract_invoice` (each extractor, raw or LangChain, with its model and stack), `run_rules`, `decide` (classic) and `route_for` (graph), and `copilot_investigate` (the hand-built loop or the LangChain subgraph, with its stack). LangGraph and LangChain add their own runs under these. Every span is labelled with `engine`, `extractor_stack`, `copilot_stack`, `model` and `git_commit`, and tagged the same way.

Things learned while building it:

- **A key in a trace.** Every traced input and output goes through `tracing.redact` (`process_inputs`, `process_outputs`, and the client's `hide_inputs`, `hide_outputs` and `hide_metadata`). The request's `llm` dict is the case that matters: its `key` entry is blanked, and the key is also replaced wherever it appears inside a string. Objects (a desk, an extractor, a chat model) are sent as their type name only. If `process_inputs` itself fails, LangSmith drops the inputs rather than sending them raw.
- **Parent metadata wins.** LangSmith merges a parent's metadata over a child's `langsmith_extra`, so the extractor span showed the root's model. The span's own metadata is now given to `traceable()` itself, which is applied last.
- **LangSmith caches the environment.** It reads `LANGSMITH_TRACING` once and remembers it for the life of the process. Our spans pass `enabled=True` (our own switch decided already), and the evaluation tool calls `tracing.refresh()` after turning tracing on.
- **Pacing and latency.** The `--rpm` wait is measured and left out of `latency_ms`; retry back-off inside the providers stays in, so latency on the free tier is still partly the tier.

### Hands-on: LangSmith

```powershell
py -m pip install -e ".[graph,langchain]"
$env:LANGSMITH_API_KEY = "<your LangSmith key>"
py tools/langsmith_eval.py dataset
py tools/langsmith_eval.py run rules-classic
py tools/langsmith_eval.py report
```

See the report at the end of the work for the full list, including the Gemini targets.

## Glossary: LangSmith

- **Trace and run tree**: a trace is the record of one top-level operation, and it is a tree. Each node is a run (LangSmith's word for one step: a function call, a model call, a tool call) with its inputs, outputs, start and end time, and error if any. Children are the steps made inside a step. Here one uploaded invoice is one trace: `process_invoice` at the root, with `extract_invoice`, `run_rules` and `decide` (or the graph's nodes and `route_for`) below it. The raw and LangChain stacks give trees with the same span names, so they can be put side by side.
- **Project**: a folder of traces. Everything the app traces goes to the project named by `LANGSMITH_PROJECT` (default `invoice-desk`). Every experiment gets a project of its own, so experiment traces never mix with the app's.
- **`@traceable`**: the decorator from `langsmith` that turns a function into a run: it records the arguments, the return value, the time and any exception, and nests under whatever traced function called it. Here `tracing.traced` wraps it so that nothing is imported and nothing is sent unless tracing is on, and so that every span gets the redaction and the labels.
- **Metadata and tags**: key-value labels (metadata) and short strings (tags) on a run, used to filter and group. Here `engine`, `extractor_stack`, `copilot_stack`, `model` and `git_commit` as metadata, and the first four again as tags like `engine:graph`. In LangSmith you can filter the project by `extractor_stack:langchain` or group by `git_commit`.
- **Dataset and example**: a dataset is a named list of examples, and an example is one input with the output you expect for it. Here the dataset `invoice-desk-92` has one example per sample: the inputs are the file name and format, and the reference outputs are the expected status, the expected fields (with `iban` and `po_number`) and the right copilot decision. An example's id is derived from its sample id, so uploading again finds the same examples instead of making new ones.
- **Evaluator**: a function that scores one run against its example and returns a named score. Here the ten in `tools/langsmith_eval.py`, such as `decision_correct` and `unsafe_auto_approval`. One that does not apply to a run returns nothing, so it does not count as a zero.
- **Experiment**: one pass of one system over a dataset, with its scores. LangSmith stores it as a project linked to the dataset, with one run per example and the evaluators' feedback attached to each run. Here `run <target>` makes one, named `<target>-<commit>`, so you can tell which code produced it. Re-running makes a new experiment; it never overwrites an old one.
- **Comparison view**: the LangSmith page that lays two or more experiments of the same dataset next to each other, example by example, with the scores side by side and the differences marked. Here it is how you compare `ai-raw` with `ai-langchain` on the same 20 invoices, or `copilot-raw` with `copilot-langchain`: open the dataset, select the experiments and choose Compare. The report command writes the same comparison as a table.
- **Why code evaluators beat an LLM judge when answers are exact**: an LLM judge is a model asked "is this answer good?". It is the right tool when there is no single correct answer, such as the tone of a summary. Here the answer key says exactly what the status is, what every field holds, and what a careful reviewer should decide, so a comparison in code is complete, free, instant and gives the same score every time. A judge would add cost and rate-limit use on the free tier, a second source of error (the judge can be wrong, and can change between runs or model versions), and a score nobody can reproduce by hand. It would also be a model grading a model with the answer key already in our hands. Code can also say precisely what went wrong ("missed: iban"), and it counts the worst misses (an unsafe approval) as plain integers. The one thing it cannot score is whether the copilot's English and Arabic sentences read well; nothing here claims to.

## Next steps (not done yet)

- Run the six experiments by hand and read the report (`docs/plans/langsmith-results.md`). The tooling to compare the extractors and the copilot stacks on the sample set (accuracy, tokens, latency) is built; the findings are not written yet.
- Move the copilot's working memory (steps, re-read fields, owed `run_checks`, tool count) from the closure into `CopilotState`, so the subgraph could be checkpointed and resumed safely. The key would still stay in the closure.
- The AI copilot in the graph runs before the pause, so resume does not need the key. If a later step needs the model after a resume, the key must come with the resume request, never from the state.
