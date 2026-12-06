# Phase 3: LangSmith tracing and evaluation

Goal: see the hand-built stack and the LangChain/LangGraph stack as comparable trees in LangSmith, and score both against the answer key with code evaluators. Everything is opt-in. The core app, the classic engine and CI never need a LangSmith key and never import `langsmith`.

All LangSmith and Gemini calls are made by the owner, by hand. Nothing in this phase (tests included) calls either service.

## Design

### Tracing (`src/invoice_desk/tracing.py`)

- A small wrapper, `traced(name, run_type, meta)`, used instead of importing `langsmith.traceable` directly. When tracing is off it calls the function and nothing else: no import, no client, no network. When it is on, it imports `langsmith` the first time and runs the function under `langsmith.traceable`.
- On means both `LANGSMITH_TRACING=true` and `LANGSMITH_API_KEY` are set in the environment. The project is `LANGSMITH_PROJECT`, default `invoice-desk` (set as the environment default the first time a trace is made, so experiments, which have their own project, are not overridden).
- Spans on the hand-built path: `GeminiExtractor.extract` and the other raw adapters through one `extract_invoice` name, `investigate_gemini`, `run_rules`, `route_for`. Also `decide` (the classic engine's counterpart of `route_for`), and `Desk.run_engine` as the root `process_invoice`, so both engines give a tree with the same root. The LangChain extractor and the LangChain copilot get the same span names, so the two stacks line up side by side; LangGraph and LangChain add their own child runs under them.
- Metadata on every span: `engine`, `extractor_stack`, `copilot_stack`, `model`, `git_commit`. Tags mirror them (`engine:graph`). The git commit comes from `git rev-parse --short HEAD` once per process, or `INVOICE_DESK_COMMIT`, else `unknown`.
- Secrets: `process_inputs` and `process_outputs` on every span turn each value into plain data (objects become their type name, bytes become a size), blank any dict entry named `key`, `api_key` and similar, and replace any registered secret (the request key, `GEMINI_API_KEY`, `LANGSMITH_API_KEY`) wherever it appears in a string. The same function is the `hide_inputs`, `hide_outputs` and `hide_metadata` of the one shared `Client`, as a second layer.
- Limit to state honestly: runs that LangChain and LangGraph create themselves are sent by LangChain's own tracer. They sit under our spans and so use our client, but the key is also kept out of them at the source (it is only ever a `SecretStr` on the chat model, and the state and messages never hold it). A test serialises the chat model and checks.

### Dataset and evaluation (`tools/langsmith_eval.py`)

- `dataset`: uploads the 92 samples as dataset `invoice-desk-92`. Example ids are `uuid5` of the sample id, so a second run finds the same ids and creates nothing; examples whose content changed are updated.
  - inputs: `file`, `format`
  - outputs: `expected_status`, `expected_fields` (the scored fields, including `iban` and `po_number` where the key has them), `alt_names`, `correct_decision` (the copilot's right answer, from `evaluation.correct_decision`)
  - metadata: sample id, scenario, language
- Targets (`run <target>`), each one `evaluate()` over the dataset, experiment named `<target>-<commit>`:

| Target | Runs | Cost |
|---|---|---|
| `rules-classic`, `rules-graph` | all 92 through the built-in reader on that engine | free |
| `ai-raw`, `ai-langchain` | `--limit` (default 20) of the stratified sample, AI extraction through the graph engine, `--rpm` pacing (default 4) | Gemini |
| `copilot-raw`, `copilot-langchain` | `--limit` (default 10) of the stratified sample of review items, `--rpm` pacing | Gemini |

  The two AI targets use the same sample (`stratified_pick`, seed 1), and so do the two copilot targets. The AI targets inject the paced extractor through the desk's `extractor_factory` and pass no key to the graph, so the graph's own AI copilot does not run and spend calls: extraction is measured on its own. A failed AI call is an errored run, never a fallback to the built-in reader.
- Code evaluators (no LLM judge): `decision_correct`, `unsafe_auto_approval`, `false_rejection`, `field_accuracy`, `iban_po_filled`, `copilot_agreement`, `unsafe_approve_suggestion`, `copilot_deferred`, plus `tokens` and `latency_ms`. An evaluator that does not apply to a run (a copilot score on an extraction run, an agreement on a deferred item) returns no result, so it does not pull an average down. Latency leaves out the time spent waiting for `--rpm` pacing; retry back-off stays in.
- `report`: finds the latest experiment of each target, reads the per-run feedback, and writes `docs/plans/langsmith-results.md` (comparison table with p50 and p95, sample sizes, caveats).

### Tests (no network)

`tests/test_tracing.py` and `tests/test_langsmith_eval.py`: evaluators on hand-made runs, dataset idempotency against a fake client, key redaction against a mock client that records what would be sent, nothing sent when tracing is off, the core and classic engine never importing `langsmith` (subprocess), `evaluate()` mocked for the `run` command, and LangSmith's own `evaluate()` run locally with `upload_results=False` on the real evaluators to check their return shape.

## Order of work

1. `langsmith` in the `langchain` extra; `tracing.py` and its tests.
2. Decorate the hand-built and LangChain paths; metadata tests.
3. `tools/langsmith_eval.py`: dataset, evaluators, targets, report; tests.
4. Glossary in `docs/plans/langgraph.md`.
5. Quality gate, commit on `langgraph`, report with PowerShell commands.
