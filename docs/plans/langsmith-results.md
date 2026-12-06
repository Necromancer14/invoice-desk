# LangSmith results

Written by `py tools/langsmith_eval.py report` on 2026-12-06 from the latest experiment of each target in the dataset `invoice-desk-92`. Do not edit by hand: run the command again.

## Experiments

| Target | Experiment | Commit | Examples | Errored |
|---|---|---|---|---|
| rules-classic | rules-classic-a209037-ee797dc3 | a209037 | 92 | 0 |
| rules-graph | rules-graph-a209037-677e833c | a209037 | 92 | 0 |
| ai-raw | ai-raw-8a8ce35-9d790f52 | 8a8ce35 | 20 | 0 |
| ai-langchain | ai-langchain-8a8ce35-b63591dc | 8a8ce35 | 20 | 1 |
| copilot-raw | copilot-raw-8a8ce35-3b05db08 | 8a8ce35 | 10 | 0 |
| copilot-langchain | copilot-langchain-8a8ce35-c06bdc66 | 8a8ce35 | 10 | 0 |

WARNING: scores are missing. Every example should have a score for each of these, so figures for them cover fewer examples than ran and are not comparable between targets: rules-classic unsafe_auto_approval has 91 of 92; rules-classic false_rejection has 93 of 92. Run the experiment again.

## Reading and deciding

| Target | Decision accuracy | Field accuracy | iban and po_number filled | Unsafe approvals | False rejections |
|---|---|---|---|---|---|
| rules-classic | 85.9% | 85.3% | 100.0% | 0 of 91 | 0 of 93 |
| rules-graph | 85.9% | 85.3% | 100.0% | 0 of 92 | 0 of 92 |
| ai-raw | 100.0% | 99.6% | 100.0% | 0 of 20 | 0 of 20 |
| ai-langchain | 100.0% | 99.6% | 100.0% | 0 of 19 | 0 of 19 |

## Copilot

| Target | Agreement with the reviewer decision (answered) | Deferred | Unsafe approve suggestions |
|---|---|---|---|
| copilot-raw | 90.0% (n=10) | 0 of 10 | 0 of 10 |
| copilot-langchain | 90.0% (n=10) | 0 of 10 | 0 of 10 |

## Tokens and latency

p50 / p95 over the examples of each experiment. Latency leaves out the time spent waiting for the `--rpm` pacing; retry back-off stays in.

| Target | Tokens (in + out) p50 / p95 | Latency p50 / p95 (seconds) |
|---|---|---|
| rules-classic | n/a | 0.02 / 0.16 |
| rules-graph | n/a | 0.06 / 0.23 |
| ai-raw | 1418 / 2032 | 2.37 / 3.45 |
| ai-langchain | 1323 / 1964 | 4.05 / 15.81 |
| copilot-raw | 12186 / 20346 | 9.35 / 37.80 |
| copilot-langchain | 14427 / 26272 | 6.19 / 11.20 |

## Sample sizes

- rules-classic: 92 scored of 92 run, all samples.
- rules-graph: 92 scored of 92 run, all samples.
- ai-raw: 20 scored of 20 run, stratified sample, seed 1, limit 20, 4 calls a minute.
- ai-langchain: 19 scored of 20 run, stratified sample, seed 1, limit 20, 4 calls a minute.
- copilot-raw: 10 scored of 10 run, stratified sample, seed 1, limit 10, 4 calls a minute.
- copilot-langchain: 10 scored of 10 run, stratified sample, seed 1, limit 10, 4 calls a minute.

## Caveats

- The data is synthetic: 92 made-up invoices from one generator, with an answer key written by the same people who wrote the rules. It shows whether the pipeline does what we designed, not how it would do on real invoices.
- The AI targets and the copilot targets are small samples (see above). With n this small, a difference of a few points is within noise; read these as a first look, not a ranking. A single invoice moves a percentage by 5 to 10 points.
- p95 over a few dozen values is close to the maximum. Treat it as the slowest case seen, not a stable estimate.
- Free-tier rate limits distort latency: the pacing wait is subtracted, but retries after a 429 (the raw extractor's own retry and LangChain's built-in retries) stay in, and they hit whichever stack happened to run into the limit.
- Tokens come from each provider's own count of the calls it saw. The raw extractor sends a PDF as a file; the LangChain extractor sends up to three rendered page images, so their token counts are not like for like on PDFs.
- Field accuracy here is the mean of each invoice's share of right fields, so it can differ a little from the pooled figure of `py -m invoice_desk.evaluation`. Unsafe approvals, false rejections, unsafe approve suggestions and deferrals are counts of examples.
- Errored examples (a failed AI call, a rate limit that stopped the run) are left out of every score, never replaced by a fallback. A run that stopped early has fewer scored examples than its limit.
- The copilot's right answer is our own table (`REVIEWER_DECISION` and `REVIEWER_OVERRIDES` in `evaluation.py`), written down so it can be argued with. Agreement is counted over the invoices it did not defer.
- The two copilot stacks do not see the same tool descriptions (LangChain builds them from docstrings); see the differences in `docs/plans/langgraph.md`.
- The copilot stacks differ in tool-schema size (the raw stack sends hand-written declarations, the LangChain stack sends the schemas it builds from the tool functions). That is the likely cause of the difference in tokens between them, and it is not a measurement of how much each one reasons.
- Latency on the free tier is not comparable between runs: Google's limits and queueing change with the time of day and with what else the key was used for, so two experiments run on different days or minutes can differ for reasons outside the code.
- An experiment name ending in `-dirty` was run from a working tree with uncommitted changes, so its commit does not fully describe the code.
