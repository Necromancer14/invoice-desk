# Ask the rules: retrieval-augmented answers with citations

Status: approved by the owner. Steps 0 and 1 done; step 2 onward waits for the owner to read `docs/plans/rag-measurements.md`.

## Context

Reviewers and the copilot know the desk's rules only as short labels. Real guidance (PDFs you place in `data/guidance_src/`) says
more: what a field means, when an invoice is valid, what a rule is for. "Ask the rules" lets a person, the review copilot and
MCP clients search that guidance in English or Arabic and always see where an answer came from (document, page, quoted text),
or be told that nothing relevant was found.

Constraints that shape the design (from CLAUDE.md and your brief):
- The PDFs are never committed. So the **Render demo can only contain the corpus that is committed: the app's own rule descriptions.** PDF guidance works locally, or anywhere you build the index yourself. See open question 1.
- Render has 512 MB; the server peaks at about 140 MB today. A local embedding model may not fit. BM25 must be a complete product on its own.
- No Gemini or LangSmith calls in this work. Gemini paths are tested with fake HTTP transports only, like the existing provider tests.
- No internet without asking: downloading an embedding model from Hugging Face needs your approval (step 1 stops for it).
- Keys arrive per request in `X-LLM-*` headers, are never stored or logged. Copilot only suggests. No em dashes. EN and AR for every UI string.
- Licences must be MIT, Apache or BSD. I have not been able to check licences online; each is verified from installed package metadata in step 1 and written into the measurements file.

## Decisions (owner's answers, these override anything below that disagrees)

1. **Demo corpus.** PDFs and any text index are never committed. `data/guidance_sources.json` (committed) lists each official ZATCA document: file name, official URL, sha256 of the PDF the owner downloaded. The Dockerfile downloads them at build time, verifies sha256, and builds the index inside the image (BM25 at least). A failed download or checksum does not fail the build: it continues with the rules corpus only and logs which documents are missing. Answers show short quoted snippets plus a link to the official source URL (so the manifest carries a display title and URL per document).
2. Arabic rule text: a build step generates a copy from `web/src/locales/ar.json`.
3. Six text PDFs are already in `data/guidance_src/`; step 1 counts their pages.
4. Model download approved for step 1; Arabic PDFs may be used locally.
5. Both answer modes: extractive default, optional AI answer with code-validated citations.
6. Panel on the Rules page plus a link from the copilot card.
7. Keyless rules copilot unchanged.
8. Eval set is 45 questions: 10 unanswerable. Drafts for the owner to review.
9. Audit row stores only query length, language, mode and result count, never the query text.
10. ة to ه on by default, confirmed or reversed by the ablation.
11. Any signed-in role may ask.
12. Arabic disclaimer: إرشادات وليست استشارة قانونية

### Step 1 outcome (details and numbers in `docs/plans/rag-measurements.md`; these supersede the text below)

- The six PDFs are 274 pages (66, 67, 35, 23, 11, 72), about 52,000 words: expect a few hundred chunks.
- **PDF reader is pypdf**, not pypdfium2: pypdfium2 flips the Arabic lam-alef ligature every time, pdfminer returns reversed text. Normaliser gets tatweel removal and a lam-before-alef swap applied to documents and queries.
- **Embedder is `onnxruntime` + `sentencepiece` directly with `multilingual-e5-small` int8, not fastembed** (fastembed does not list the model, and the Hugging Face `tokenizers` library alone costs about 270 MB). Measured 239 MB resident, 327 MB peak for the query path in a bare process; estimated 350 MB steady and 440 MB at load for the server. Model load is 2.2 s, about 18 s under a 0.1 core cap.
- **Gate result: the Render demo is BM25 only.** Hybrid is for hosts with about 1 GB or an embedding key. The `rag` extra becomes `onnxruntime`, `sentencepiece`, `numpy`.
- Open licence point: the ONNX export (Xenova) has no licence tag; its MIT upstream does.

### Steps 2 to 5 outcome (what was built; supersedes the step text below where they differ)

- **Tests never trace.** `tests/conftest.py` forces `LANGSMITH_TRACING` and `LANGCHAIN_TRACING_V2` to `false` and removes the LangSmith keys before every test and after it (a test that sets `os.environ` directly can no longer leak into the next one). `tests/test_tracing_off.py` asserts it.
- **Query stopwords.** English and Arabic lists in `guidance/stopwords.py`, applied to the BM25 query and the relevance gate only; the index text is unchanged. Switch: `RetrievalConfig.stopwords`, default on, env `INVOICE_DESK_GUIDANCE_STOPWORDS=0` turns it off. Step 8 measures it.
- **Corpus balance.** When any guideline (pdf) passage passes the gate, at most one rules chunk is kept in the answer (`max_rules_with_guidance`). Chosen over per-corpus scoring because BM25 scores of a corpus of short rule cards and a corpus of long pages are not comparable, and a cap needs no invented calibration. Known cost: a question about a rule can see its rule chunk below guideline pages (the VAT rate check question puts it 5th).
- **Gate.** A passage answers only if it shares a content word (after stopwords) with the question and has BM25 at least `min_bm25` (1.0) or cosine at least `min_cosine` (0.78). Both numbers are untuned guesses until step 8; the gate is weakest on a question whose only shared word is a common one (for example "check").
- **Embeddings.** `guidance/embed.py`: `NoEmbedder`, `LocalOnnxEmbedder` (onnxruntime and sentencepiece loaded on first use; model files in `INVOICE_DESK_EMBED_MODEL_DIR` or `~/.cache/invoice-desk/multilingual-e5-small`, sha256-checked against the table above), `GeminiEmbedder` (fake transport in tests only). Vectors are float32 BLOBs in the same SQLite file (schema version 2), searched with numpy when installed and plain Python otherwise. Hybrid is RRF over 30 BM25 and 30 vector candidates. Rerank is a hook, not enabled. New extra `rag`; the Dockerfile is unchanged.
- **Service and API.** `guidance/answer.py` (extractive default; optional AI answer, requested with `ai=true` plus a Gemini key, citations checked by code, refusal makes no model call), `guidance/service.py` (`Guidance`), `GET /api/guidance/ask`, `GET /api/guidance/status`, a `guidance` field in `/api/health`, any signed-in role, rate limit per user, audit row `guidance.search` with only length, language, mode and result count.
- An index built by another embedder or version is never mixed: the vectors are refused and the service says so in `notes`, then answers with BM25 (or the rules corpus alone when the index cannot be read at all).

### Step 7 outcome (portal)

- **Panel** `web/src/views/AskRules.tsx` on the Rules page, above the rule list; the review copilot card has a "Search the guidance" link to `#/rules/ask`, which focuses the question box. It calls a new `GET /api/guidance/groups` (any signed-in role, rate limited, audit row `length=… lang=… mode=groups results=…`, no query text), which is `Guidance.search_groups(..., mark=True)`: two groups, "Invoice Desk rules" and "ZATCA guidance", each ranked and gated on its own. `mark=True` adds `matched`, the snippet's words that matched the question, so the portal marks them (copilot and MCP results do not carry it).
- Cards show document, page, section, the verbatim quote with matched words marked, an official-source link when the manifest has one, and copy citation. "Nothing relevant found in the guidance" replaces the groups on a refusal. The disclaimer is always shown, in the portal's language. The results block takes its direction from the question's script; quotes use `dir="auto"`.
- Copilot proposals: source label "Guidance" (`guidance`), step label "Searched the guidance" with the counts of passages.
- **Known limitation: retrieval stays same-language.** Both language PDFs are indexed, but an Arabic question matches Arabic text and an English question English text; there is no cross-language retrieval. A question in one language will not find a passage that exists only in the other.
- **Known weakness seen in the screenshots:** a rule card's quote is the single line with the most shared words, so for "What does the VAT rate check do?" the card for `vat_rate` quotes its title line ("VAT rate") rather than the line that says what it does. Step 8 or a later pass can prefer the description line for rule cards.

Working rules for this phase: pull `dev` first (it moved: QR Phase 2 tags commit a318d42). Stage files by name only, never `git add -A` or `git add .`. Step 0 and step 1 only, then stop with the measurements report.

## What already exists and gets reused

| Need | Reuse |
|---|---|
| Rule text (English) | `RULE_TYPES[...]["label"/"description"]` in `src/invoice_desk/rules.py:416`, rule names in `default_rules.py` |
| Rule text (Arabic) | already in `web/src/locales/ar.json` and `web/src/serverText.ts` (see open question 2) |
| Arabic digit and bidi cleanup | `textnorm.normalize()` and `_DIGITS`/`_INVISIBLE` in `textnorm.py:8` |
| PDF text | `pypdf` (via `extractors.pdf_text`) and `pypdfium2` (already dependencies) |
| Copilot tools, raw stack | `TOOL_DECLARATIONS` and `Tools` in `agent.py:79,121`; guard in `split_items`, `SOURCE_NAMES` |
| Copilot tools, LangChain stack | `make_tools` in `lc/copilot.py:101` (each tool is `run(name, args)` into `Investigation.step`) |
| MCP | `@mcp.tool()` functions in `mcp_server.py` |
| API, roles, limiter | `create_app` in `api.py:93`, `RateLimiter`, role checks |
| Gemini HTTP and per-request key handling | `providers.py` (`GeminiExtractor`, `GeminiToolChat`, `ProviderError`, `RetryPolicy`) |
| Fixtures | `tests/conftest.py` (`desk`, `auth`), fake transports pattern in existing provider tests |
| Browser checks | `tools/ui_check.py`, `tools/a11y_check.py`; memory probe pattern in `tools/measure_demo_load.py` |

## Design

### New package `src/invoice_desk/guidance/`
```
normalize.py   Arabic and English text normalisation (used for index AND query)
ingest.py      PDF -> pages -> sections -> chunks (name, page, section kept); rules corpus builder
store.py       GuidanceStore interface + SqliteStore (FTS5 for BM25, vectors as float32 BLOBs)
embed.py       Embedder interface: LocalOnnxEmbedder (optional extra), GeminiEmbedder (key), none
retrieve.py    bm25 / vector / hybrid with reciprocal rank fusion, optional rerank, relevance gate
answer.py      extractive answer (default) and optional AI answer, citation validation, refusal
```
Business logic goes in `guidance/` and a thin `Desk.guidance_*` or `Guidance` service; HTTP stays in `api.py`.

### 1. Corpus and chunking
- Two corpora in one store, a `corpus` column: `rules` (built at startup from `rules.py` plus Arabic text, in memory, tiny, committed source) and `pdf` (from `data/guidance_src/*.pdf`, built by `tools/build_guidance_index.py` into `data/guidance/index.sqlite`, gitignored).
- Chunk record: `doc` (file stem, plus title from page 1 if clear), `page`, `section` (nearest heading path), `lang` (by script ratio), `text_raw` (what is quoted back), `text_norm` (what is indexed), `chunk_id`, `source_sha256`, `chunker_version`.
- Chunker: split by page, then headings (short lines, numbering such as `3.2`, `Article`, and Arabic `المادة`, `الفصل`, `الباب`, `البند`), then paragraphs packed to about 200 to 280 words with small overlap. Chunks do not cross pages (a tiny tail is merged forward and records `page_start`/`page_end`). Tables and list items stay with their lead-in line.
- Rule chunks: one per rule type, "label + description + parameters + what happens on failure", English and Arabic as separate chunks with the same `doc` ("Invoice Desk rules"), `page` null, `section` = rule type.
- Pages with no extractable text (scanned) are reported by the build script and skipped. OCR is out of scope.
- Index is stamped with embedder id, dimension and `chunker_version`. Re-run skips unchanged PDFs by sha256.
- Text from PDFs is data, not instructions: reuse `agent.hidden_instructions` at index time and flag chunks, and tool results carry the same "document data" note the copilot already uses.

### 2. Arabic handling (`normalize.py`)
Applied identically to chunks and queries, the raw text is always kept for quoting:
1. Unicode NFKC (folds Arabic presentation forms U+FB50..U+FEFF that many PDFs emit back to base letters; also ligatures like لا).
2. Remove bidi and invisible marks (reuse `_INVISIBLE`), tatweel U+0640, diacritics U+064B..U+065F and U+0670.
3. Alef variants أ إ آ ٱ to ا; ى to ي; ة to ه (the usual search trade-off: it merges a few unrelated words; the eval measures it, see step 8); ؤ and ئ left alone in v1.
4. Arabic-Indic and Persian digits to ASCII (reuse `_DIGITS`), Arabic comma and decimal separator via `textnorm.normalize`.
5. Lowercase Latin, collapse whitespace, drop punctuation to spaces. Light stripping of the prefixes ال, وال, بال, لل on tokens is a switch, off by default, decided by the eval.
6. Extraction order risk: PDFs often yield Arabic in visual (reversed) order or with spaced letters. Step 1 compares `pypdfium2` and `pypdf` on your PDFs and the build script uses the better one per file, with a sanity check (a known Arabic stopword ratio, forward vs reversed). If neither works for a file, it is listed as "not indexed" and not silently included.
7. English: lowercase, ASCII-fold, no stemming in v1. Stopword lists for both languages are used only for the relevance gate, not for the FTS index.

### 3. Retrieval and storage
- `GuidanceStore` interface: `add(chunks)`, `clear(corpus)`, `bm25(query, k, filters)`, `vectors(query_vec, k, filters)`, `get(chunk_id)`, `stats()`, `meta()`. Retrieval code only talks to this interface. A `PgVectorStore` later maps `bm25` to `tsvector` with the `simple` config (the same pre-normalised text, so Arabic is not left to a Postgres language config) and `vectors` to pgvector `<=>`. Nothing in `retrieve.py` knows SQLite.
- `SqliteStore`: FTS5 virtual table over `text_norm` with `unicode61` (our own normalisation, so no tokenizer folding); query is an OR of normalised tokens, ranked by `bm25()`. Vectors: float32 BLOBs, brute-force cosine with numpy over the whole table (a few thousand chunks is milliseconds). I avoided `sqlite-vec` (extension loading on slim images and Windows is a risk) and an ANN library (not needed at this size). FTS5 availability is checked in step 3 on the Python in use and in CI.
- Hybrid: take top 30 from BM25 and top 30 from vectors, fuse with RRF `score = sum 1/(60 + rank)`, return top 5 (configurable). With no embedder, hybrid degrades to BM25 and the response says `mode: "bm25"`.
- Rerank (optional, off by default): a cross-encoder over the fused top 20. Candidate: `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1` (Apache-2.0, multilingual, via ONNX). Its memory is the same order as the embedder, so it is a local and eval experiment, not a Render feature. `jina-reranker-v2` and `bge-reranker-v2-m3` are not considered (the first is non-commercial; the second is too large). Gemini-based rerank is not planned.
- Relevance gate (what makes "nothing found" an answer): answer only if at least one passage shares at least one content token with the query (so a vector-only near neighbour cannot answer alone) and passes a score threshold. Thresholds live in one config object, are tuned on a dev split of the eval set, and are reported honestly (only 5 unanswerable questions, so the refusal figure is a weak estimate; open question 8).

### 4. Embeddings and the Render question
- Env: `INVOICE_DESK_EMBED=off|local|gemini` (default `off`). Index metadata records which embedder built the vectors; querying with a different one is refused with a clear message, never mixed.
- Local: ONNX, no PyTorch. Primary candidate `intfloat/multilingual-e5-small` (MIT, 384 dim; needs `query: ` and `passage: ` prefixes), via `fastembed` if it supports it, otherwise `onnxruntime` + `tokenizers` directly with an int8 export. Fallback candidate `paraphrase-multilingual-MiniLM-L12-v2` (Apache-2.0; in fastembed's list, weaker retrieval, 128-token window). I do not know without trying which of these fastembed lists today, so step 1 decides.
- Estimated memory (my estimates from model sizes, not measurements; step 1 replaces them):

| Part | Estimate |
|---|---|
| Current server peak | about 140 MB |
| `onnxruntime` + numpy import | +40 to 70 MB |
| e5-small, int8 weights (about 120 MB on disk; most of it is the 250k-token embedding matrix) | +130 to 220 MB resident |
| Tokenizer (250k vocab) | +20 to 40 MB |
| Vectors, 3,000 chunks x 384 x 4 B | about 5 MB |
| **Total** | **about 340 to 475 MB** |

  That leaves 40 to 170 MB for traffic spikes (PDF rendering, graph engine) on a 512 MB limit: probably too tight. fp32 weights (about 470 MB on disk) would not fit at all.
- **Gate (decided in step 1, numbers recorded in `docs/plans/rag-measurements.md`)**: local embeddings ship on Render only if peak RSS after one query is 380 MB or less and a cold query embeds in 2 s or less on a throttled CPU. Otherwise the Render image installs without the extra, runs BM25 only, and hybrid runs wherever an embedding provider is configured. Possible mitigations I would try before giving up: lazy load on first query with unload after idle, `intra_op_num_threads=1`, memory-mapped weights, and trimming the tokenizer and embedding matrix to Arabic and Latin tokens (not planned unless the numbers are close).
- Gemini embeddings (`gemini-embedding-001`, reduced dimension 768, document and query task types): optional provider. Document vectors are built offline by `tools/build_guidance_index.py --embed gemini`, which reads the key from an env var you set, never stores or logs it, and which I will not run (no Gemini calls). At query time the per-request key embeds the query only. Tested with a fake transport.

### 5. Using it
- **Service**: `ask(query, lang?, k=5) -> {answered, mode, passages[{doc, page, section, snippet, score, chunk_id, corpus}], answer?, disclaimer}`.
- **Answer**: default is extractive and needs no key: the best passages with citations, no generated prose. With a key, an AI answer is composed from the retrieved passages only, in the question's language, and code validates it: every citation id must be a retrieved chunk, every quoted snippet must be a verbatim substring of that chunk's `text_raw`, anything failing is dropped; if nothing survives it falls back to the extractive result. If nothing relevant is retrieved the response is `answered: false` with a fixed message in EN and AR. No model call happens on a refusal.
- **Disclaimer** on every response and in the UI, EN and AR: "Guidance, not legal advice." (Arabic wording agreed with you.)
- **API**: `GET /api/guidance/ask?q=...` (any signed-in role, uses the existing rate limiter) and `GET /api/guidance/status` (corpus counts, mode, embedder). `/api/health` gains a short `guidance` field.
- **Copilot**: read-only tool `search_guidance(query)` added to both stacks: `TOOL_DECLARATIONS` plus `Tools.search_guidance` in `agent.py`, and an `@tool` in `lc/copilot.py:make_tools` going through `Investigation.step`. New source label `guidance` in `SOURCE_NAMES`/`SOURCE_TOOL`. It is not in `_NEEDS_CHECK`, so a guidance fact can only be Context, never the sole Reason for a rejection; the existing guard (`split_items`) does that without special code beyond `_SUPPORTS`. The tool result marks passages as document data and returns the same citations. `audit_text` gets a `guidance` line (query clipped, count of passages). The step limit still counts it. The system prompt gets one sentence: use it to explain a rule, never to judge dates, amounts or VAT. The keyless rules copilot is unchanged (open question 7). Tool-name guard `_TOOL_WORDS` picks the new name up automatically.
- **MCP**: `search_guidance(query, k)` in `mcp_server.py`, read-only, opens the index named by `INVOICE_DESK_GUIDANCE_INDEX` and is BM25 only unless an embedder is configured. Rules corpus works with no setup.
- **Portal**: a small "Ask the rules" panel (open question 6 for placement) with a question box, results as cards: document, page, section, quoted snippet with matched words marked, copy citation; a plain "Nothing relevant found in the guidance" state; the disclaimer line; RTL correct; the question's direction follows its script. No UI or chart library. Every string in `en.json` and `ar.json`; `tools/check_i18n.mjs` must pass.

### 6. Evaluation (`tools/rag_eval.py`, `eval/rag_questions.jsonl`)
- Record: `{"id","lang":"en|ar","question","answerable":true|false,"expected":[{"doc","page"}],"answer_contains":["..."],"notes"}`.
- I draft 40 candidates: 20 English, 20 Arabic, 5 unanswerable in the mix, covering rule-type questions (answerable from the committed rules corpus) and PDF questions. I can only write honest PDF questions after the PDFs are in `data/guidance_src/`, so the draft happens in step 8 against the real text, marked `"status": "draft"`. You write or check every question and expected source before any number is quoted; the script ignores drafts unless `--include-drafts`.
- Metrics (code only, no model): **hit@5** (an expected doc and page, or a chunk overlapping it, in the top 5; answerable questions), **MRR** (reciprocal rank of the first correct chunk), **citation contains answer** (every `answer_contains` string, normalised, appears in the cited snippets), **correct refusal** (unanswerable questions return `answered: false`; also reports false refusals on answerable ones, so refusing everything cannot score well).
- Systems compared: BM25 only, hybrid, hybrid + rerank, each reported overall and split EN vs AR, plus cross-language (English question over Arabic passages) if the corpus has both. Also the normalisation switches (ة to ه, prefix stripping) as an ablation. Output a table to stdout and `eval/rag_results.md`, with n shown for every figure. Wording: measured on this question set only; no claim beyond it.
- Splits: thresholds are tuned on a dev half and reported on the held-out half, stated in the output.

## Steps (each sized for one Sonnet session; each ends with the quality gate and a commit on `dev`)

**0. Housekeeping (small).** Copy this plan to `docs/plans/rag-ask-the-rules.md`. Add `data/guidance_src/`, `data/guidance/` to `.gitignore` and to `.dockerignore` (check it exists; `COPY data ./data` in the Dockerfile would otherwise copy your local PDFs into the image). Done when `git status` ignores a dummy PDF and the Docker context excludes it.

**1. Measurement spike (stops for your approval).** Needs your OK to download one model (internet rule). Create a throwaway venv outside the repo's installed set; install `fastembed` or `onnxruntime` + `tokenizers`; record licences from package metadata; measure RSS before and after load and after 100 queries, load time, query latency, on your machine and with `INVOICE_DESK` server memory added (use the `measure_demo_load.py` approach). Also compare `pypdfium2` and `pypdf` on your Arabic PDFs (order, shaping, spaced letters). Output `docs/plans/rag-measurements.md` with the gate decision and the chosen model. Nothing in `src/` changes. **Stop and report.**

**2. Text pipeline.** `guidance/normalize.py`, `ingest.py` (PDF extraction with the chosen library, headings, chunker, rules corpus builder), chunk dataclass. Tests: normalisation table for each variant (alef, yaa, taa marbuta, diacritics, tatweel, presentation forms, Arabic-Indic digits, bidi marks), chunker keeps doc/page/section, a committed small synthetic bilingual PDF fixture (made with the Playwright route used in `tools/generate_data.py`, synthetic text only), unextractable page reported.

**3. Store and BM25.** `store.py` interface and `SqliteStore` with FTS5; `retrieve.bm25`; RRF function with unit tests on hand-made rankings; rules corpus loaded in memory. Tests: Arabic query matches across diacritics and alef variants, English and Arabic queries find the right rule chunk, FTS5 availability test (skip message if missing), index meta mismatch refused.

**4. Embeddings and hybrid.** `embed.py` (local ONNX behind lazy import, Gemini with fake-transport tests, `none`), vector search, hybrid, optional rerank hook, relevance gate, `INVOICE_DESK_EMBED`. New optional extra `rag` in `pyproject.toml` (no Dockerfile change yet). Tests run without the extra installed (fake deterministic embedder); extra-dependent tests skip cleanly like `test_mcp.py`.

**5. Service, answer and API.** `answer.py` (extractive, AI answer with citation validation using a fake Gemini transport, refusal), `Guidance` service wired into `create_app`, the two endpoints, rate limit, audit row `guidance.search` (query clipped to 100 characters, see open question 9), health field. Tests: key never stored or logged, refusal makes no model call, fabricated citation dropped, roles, errors, no-index state.

**6. Copilot and MCP.** `search_guidance` in `agent.py` and `lc/copilot.py`, guard/source wiring, prompt sentence, audit text, `mcp_server.py` tool. Tests: both stacks call it through `Investigation.step`, still read-only, a guidance-only reason lands in Context, step limit counts it, `test_mcp.py` extended.

**7. Portal.** Panel and API client in `web/src`, `en.json`/`ar.json`, copilot step label for the new tool, rebuilt `web/dist`. Add checks to `tools/ui_check.py` (answer with citation, refusal state, Arabic query and RTL cards, disclaimer present, keyboard use) and run `tools/a11y_check.py`. Run both against a fresh server with `INVOICE_DESK_NOW=2026-11-06T12:00:00Z`.

**8. Evaluation.** Needs the PDFs in place. Draft the 40 candidates into `eval/rag_questions.jsonl` as drafts; you review them; then `tools/rag_eval.py`, the three-way comparison, ablations, `eval/rag_results.md`. Rerank is built here, and only kept if it helps and fits. Set refusal thresholds from the dev split.

**9. Docs and deployment.** README section (how to add PDFs, build the index, what is and is not on the demo, the disclaimer). `docs/diagrams/architecture.html` text only, no layout or diagram changes (and `architecture.png` is not regenerated unless you ask). `docs/DEPLOY.md` note on the demo corpus. Update the layout list in CLAUDE.md for the new package. Dockerfile: install the `rag` extra only if the step 1 gate passed. End-of-task report.

## Libraries (verified for licence in step 1, not before)

| Library | Where | Expected licence |
|---|---|---|
| `fastembed` (or direct `onnxruntime` + `tokenizers`) | optional extra `rag` | Apache-2.0 (fastembed), MIT (onnxruntime), Apache-2.0 (tokenizers) |
| `numpy` (arrives with onnxruntime) | vector math | BSD |
| `huggingface-hub` (arrives with fastembed, for the one-time model download) | model download | Apache-2.0 |
| Model `intfloat/multilingual-e5-small` | local embeddings | MIT |
| Fallback model `paraphrase-multilingual-MiniLM-L12-v2` | local embeddings | Apache-2.0 |
| Candidate reranker `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1` | eval only | Apache-2.0 |

Nothing else is added: BM25 is SQLite FTS5 (public domain, ships with Python's sqlite), PDF reading is `pypdf`/`pypdfium2` already installed, Gemini calls use `httpx` already installed. No PyTorch, no `rank_bm25`, no vector database. Model licences are as I remember them and must be confirmed from the model cards when you approve the download.

## Verification (end to end)

1. `py -m pytest -q`, `npm --prefix web run typecheck`, `npm --prefix web run build`, `node tools/check_i18n.mjs`, all clean; CI passes without PDFs and without the `rag` extra.
2. Fresh server with `INVOICE_DESK_NOW=2026-11-06T12:00:00Z`; `py tools/ui_check.py` and `py tools/a11y_check.py`.
3. By hand, rules corpus only (the demo state): ask "What does the VAT rate check do?" and the Arabic equivalent: cited rule passages, disclaimer shown. Ask something unrelated ("How do I cook rice?"): "Nothing relevant found", no passages.
4. By hand, with PDFs: place two PDFs, run `py tools/build_guidance_index.py`, ask a question whose answer you know: the quoted snippet is verbatim in the PDF at the cited page.
5. Open a needs-review invoice, run the copilot (rules mode unchanged; AI modes only with fake transports in tests): the step list shows `search_guidance` and its output sits under Context.
6. `py tools/rag_eval.py` prints the three-way table with n for every figure.
7. `git check-ignore data/guidance_src/x.pdf` matches, and `git ls-files data` shows no PDF.
8. If embeddings ship on Render: `/api/health` memory probe stays under the gate after a query.

## Open questions for you

1. **Demo corpus.** Because the PDFs are never committed, the Render demo will only search the rule descriptions. Is that acceptable, or may a derived index (chunks and vectors) of documents whose licence allows it be committed, or built on Render from a private source? This decides how impressive the live demo is.
2. **Arabic rule text.** It lives in `web/src/locales/ar.json` and `serverText.ts`. OK for the Python side to read a generated copy (a build step writes `src/invoice_desk/guidance/rules_ar.json`), or should the Arabic rule descriptions be written fresh in a Python file?
3. **Which PDFs, how many, how big, scanned or text?** Page count drives memory and chunk count. Scanned PDFs need OCR, which I have excluded.
4. **Model download approval** for step 1 (Hugging Face), and whether I may use your Arabic PDFs for the extraction-order test (they stay local).
5. **Answer style.** Default extractive (passages and citations, no prose) with an optional AI-written answer when a key is present. Is extractive-only enough for v1?
6. **Where the panel lives.** Suggest a compact panel on the Rules page plus a "Search the guidance" link from the review copilot card, not a new top-level page. Prefer a separate page?
7. **Keyless rules copilot.** Leave it alone (suggested), or have it attach one guidance passage per failed rule type as Context?
8. **Refusal figures.** With 5 unanswerable questions out of 40, correct-refusal is a rough estimate. Would you write 10 or more? The plan works with 5, but I will print the n and not quote a percentage as if it were solid.
9. **Query privacy.** Reviewers might paste invoice details into the box. Suggested: the audit row stores the query clipped to 100 characters, like other audit lines. Or store only length and language?
10. **Arabic normalisation strength.** Merging ة and ه helps recall and loses precision. Default on, decided by the ablation in step 8, OK?
11. **Roles.** Any signed-in role may ask (suggested), including `viewer`.
12. **Arabic disclaimer wording.** I will propose "إرشادات وليست استشارة قانونية" for you to confirm.
