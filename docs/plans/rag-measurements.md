# Ask the rules: step 1 measurements

Spike for `docs/plans/rag-ask-the-rules.md`. Nothing in `src/` changed. All scripts and the throwaway venv live in the session
scratchpad, outside the repository. Figures are from one Windows 11 machine (14 logical cores), Python 3.14.7 in the spike venv,
SQLite 3.50.4. The Docker image uses Python 3.12, so Linux numbers will differ somewhat. Nothing here was run on Render.

## 1. The corpus you placed (`data/guidance_src/`, six text PDFs, no scanned pages)

| File | Pages | Arabic | Notes |
|---|---:|---|---|
| zatca-detailed-guidelines-en.pdf | 66 | no | |
| zatca-detailed-guidelines-ar.pdf | 67 | yes | |
| zatca-implementation-resolution-en.pdf | 35 | no | |
| zatca-simplified-guideline-en.pdf | 23 | no | |
| zatca-simplified-guideline-ar.pdf | 11 | yes | |
| zatca-xml-implementation-standard.pdf | 72 | a little | 1 page with no text (blank or image only) |
| **Total** | **274** | | about 52,000 words |

Expected size of the index: one chunk per page at least (chunks do not cross pages), so roughly 300 to 600 chunks. That is tiny:
vectors would be under 1 MB, and brute-force search is instant.

## 2. PDF text extraction: pypdf, not pypdfium2, not pdfminer

All three read the English fine. Arabic is where they differ:

| Extractor | Arabic order | Lam-alef ligature (لا, لإ, لأ) | Verdict |
|---|---|---|---|
| pypdf 7.4.1 (BSD, already a dependency) | logical, but a table's label can come after its text | **mostly right** (51 standalone `لا`, 3 flipped `ال` in the detailed guideline) | use this |
| pypdfium2 5.15.2 (already a dependency) | logical, table order better | **always flipped**: 56 standalone `ال`, 0 `لا`; `الإلكترونية` comes out as `اإللكترونية` | do not use for Arabic |
| pdfminer.six 20260107 (MIT, not a dependency) | **fully reversed (visual order)**, unusable | right | rejected |

The plan assumed pypdfium2 would be the better Arabic reader. The measurement says the opposite, so the plan changes: pypdf first.

Remaining issues with pypdf Arabic, to handle in step 2:
- Justification stretching leaves tatweel (`يجــب`). Remove it from both the indexed text and the displayed snippet.
- A few ligatures still come out flipped, and some table cells read label-last. Retrieval is fine with this (the same mangling applies to the index and, with the rule below, to the query). Displayed snippets can show it, which matters for a "quoted snippet". The answer card links to the official source page for that reason, and snippets are short.
- Rule for step 2: make the lam-before-alef-variant swap part of the Arabic normaliser, applied to both documents and queries, so that either form matches. Add a test with `لا` / `ال` and `الإلكترونية` / `اإللكترونية`.
- Arabic digits, bidi marks and presentation forms: none of the six PDFs emitted presentation forms (U+FB50 to U+FEFF) with these extractors, but NFKC stays in the normaliser as a guard.

## 3. Local embeddings: what fits in 512 MB

Resident memory (RSS) of a fresh process; "plain Python" is about 27 MB.

| Setup | After load | Peak | Verdict |
|---|---:|---:|---|
| `fastembed` 0.10.0 + paraphrase-multilingual-MiniLM-L12-v2 (quantised, 235 MB file) | 656 MB | 723 MB | too big |
| `onnxruntime` + `tokenizers` + multilingual-e5-small int8 (118 MB file) | 462 to 474 MB | 551 MB (970 MB when embedding batches of 8 passages) | too big |
| same model, **SentencePiece tokenizer instead of `tokenizers`** | **239 MB** | **327 MB** | candidate |

What was eating memory: not the model but the Hugging Face `tokenizers` library loading the 250,000-token vocabulary: about 270 MB
resident, against about 45 MB for `sentencepiece` reading the original 5 MB `.model` file. Token ids from the two were identical on
101 real passages (the only differences were a trailing space token and my own comparison not truncating). ONNX Runtime options
(arena off, prepacking off, graph optimisation off) saved only about 10 to 30 MB and are not worth their cost.

Model facts: `multilingual-e5-small`, 384 dimensions, int8 ONNX from `Xenova/multilingual-e5-small` (118 MB). fastembed 0.10.0 does
not list this model at all, so using it means dropping fastembed and calling `onnxruntime` + `sentencepiece` directly (about 40
lines). That also removes fastembed's extra dependencies.

Latency (e5-small int8, one thread, query path only):

| | Unthrottled | Capped at 0.1 of one core (Windows job object, a rough stand-in for Render free) |
|---|---:|---:|
| Model load | 2.2 s | **17.8 s** |
| Process start to first answer | 3.1 s | **25.5 s** |
| Query p50 / p95 | 19 ms / 25 ms | 19 ms / 546 ms |
| Passage embedding (index build only) | 2.7 per s in batches of 8 | not measured |

The cap is a coarse imitation of Render's scheduler, so read the throttled column as "load is many seconds, not milliseconds", not as a forecast.

Quality sanity check (4 pairs, cosine, e5-small): an English question scored 0.815 against the matching Arabic passage and 0.747 against
an unrelated English one; an Arabic question scored 0.795 against the matching English passage and 0.725 against the unrelated one.
Cross-language retrieval does work, but e5 cosines sit in a narrow band (0.7 to 0.85), so an absolute cosine cut-off is a weak way to
refuse. The refusal gate has to lean on word overlap and BM25, as the plan says. The refusal threshold is tuned in step 8.

### Estimate for the live server (not measured)

The current server peak is the 140 MB you quoted; I did not re-measure it. Adding the measured increment over plain Python
(+212 MB steady, +300 MB at load) gives roughly:

| | Estimate |
|---|---:|
| Steady, after the first query | about 350 MB |
| Transient peak while the model loads | about 440 MB |
| Render limit | 512 MB |

### Gate (as written in the plan) and result

- Peak RSS after one query at most 380 MB: borderline pass in steady state (about 350 MB), but the load-time peak (about 440 MB) leaves
  about 70 MB for everything else, and that moment arrives on the first guidance question.
- Cold query embeds in at most 2 s on a throttled CPU: **fail** (model load alone is seconds, up to roughly 18 s throttled).

**Decision for the Render demo: BM25 only.** Hybrid is available wherever `INVOICE_DESK_EMBED=local` is set on a host with room (about 1 GB), and with the Gemini embedding provider when a key is configured. The code path is the same; only the extra and the env var differ. If you would rather try anyway, the two cheapest things to test on Render are loading the model in a background thread at startup (BM25 answers until it is ready) and watching the real peak; I would not ship it without that test.

## 4. Licences (read from installed package metadata and the Hugging Face API)

| Item | Version | Licence |
|---|---|---|
| onnxruntime | 1.32.0 | MIT |
| sentencepiece | 0.2.3 | Apache-2.0 |
| numpy | 2.5.5 | BSD-3-Clause (plus permissive bundled parts) |
| pypdf | 7.4.1 | BSD-3-Clause |
| pypdfium2 | 5.15.2 | BSD-3-Clause / Apache-2.0 (not used for Arabic) |
| fastembed | 0.10.0 | Apache-2.0 (not used) |
| tokenizers | 0.23.3 | Apache-2.0 (not used, memory) |
| huggingface-hub | 2.8.0 | Apache-2.0 (spike only) |
| intfloat/multilingual-e5-small | | MIT (licence tag on the model page) |
| Xenova/multilingual-e5-small (the ONNX export we would download) | | **no licence tag on its page**; it is a conversion of the MIT model |

Two things to settle before shipping the local model: the Xenova repository states no licence itself, so either accept that it follows the MIT upstream or export and quantise the ONNX from `intfloat/multilingual-e5-small` ourselves; and the Docker build would have to download it (with a sha256 check, like the PDFs). jina-embeddings-v3 and jina-reranker-v2 (listed by fastembed) are CC-BY-NC and are out. `bge-reranker-v2-m3-int8` is Apache-2.0 but 570 MB, so rerank stays an eval-only experiment.

### Model licence decision and files (owner's decision after step 1)

Accepted: use the upstream `intfloat/multilingual-e5-small` (MIT) through the Xenova ONNX export. The Xenova page has no licence tag
of its own; the owner treats it as following its MIT upstream. Not independently verified beyond that.

- Upstream model and licence: https://huggingface.co/intfloat/multilingual-e5-small (MIT)
- ONNX export used: https://huggingface.co/Xenova/multilingual-e5-small, revision `761b726dd34fb83930e26aab4e9ac3899aa1fa78`
- Files used by the spike, hashed from the downloaded copies (sha256 computed locally, not compared with any published value):

| File in the Xenova repository | Size (bytes) | sha256 |
|---|---:|---|
| `onnx/model_quantized.onnx` | 118,308,185 | `f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193` |
| `sentencepiece.bpe.model` | 5,069,051 | `cfc8146abe2a0488e9e2a0c56de7952f7c11ab059eca145a0a727afce0db2865` |

- Step 4 will use `onnxruntime` and `sentencepiece` directly (no fastembed, no Hugging Face `tokenizers`).

## 5. Other findings that change the plan

- SQLite FTS5 is available in the Python used here (`create virtual table ... using fts5` works). CI and the Docker `python:3.12-slim` image still need the same check in step 3.
- The corpus is small enough that no vector index structure is needed at all.
- Windows has no symlinks here, so Hugging Face downloads use "degraded" copy mode; irrelevant on Linux.
- A plain `pip install` timed out once on PyPI (a retry succeeded). Worth knowing if the Docker build ever fails on downloads; the manifest design (build continues without the optional parts) covers it.

## 6. What changes in the plan

1. PDF reader: pypdf, with tatweel removal and a lam-alef swap in the normaliser (step 2).
2. Embedder: `onnxruntime` + `sentencepiece` directly, not fastembed; model `multilingual-e5-small` int8; new extra `rag = ["onnxruntime", "sentencepiece", "numpy"]` (step 4).
3. Render image: no `rag` extra, BM25 only, unless you decide otherwise after reading section 3.
4. Corpus size assumption: 274 pages, a few hundred chunks.
