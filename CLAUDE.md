# CLAUDE.md

Guidance for working in this repository. See `README.md` for the product overview and `docs/` for deploy, demo and Windows walk-throughs.

## Standing rules

These apply to every task in this repo.

**Working style**
- Work autonomously inside this repo. Do not ask for confirmation to edit files, run tests or commit. Stop and ask only when blocked by something only the owner can provide: an API key, or a business decision with real tradeoffs.
- Use the built-in Read, Grep, Glob, Edit and Write tools to read, search and change files. Never use cat, grep, sed, head, tail, heredocs or Python scripts for that, and never use `py -c` or `python -c` one-liners to inspect files (use Read or Grep, even for JSON). Use Bash only for running things (git, pytest, pip, npm, py), one simple command per call, with no chaining with `&&`, `;` or `|`.
- Plan first: write the plan to `docs/plans/<feature>.md`, then implement it without waiting for approval.

**Git**
- Work on branch `dev`. Commit after each completed step.
- Never push to `main`. (Pushing at all needs the owner's approval; see `.claude/settings.json`.)

**Quality gate before every commit**, fixing any failure yourself:
```bash
py -m pytest -q                   # full test suite (all from the repo root)
npm --prefix web run typecheck    # TypeScript check
npm --prefix web run build        # frontend build; commit the rebuilt web/dist
node tools/check_i18n.mjs         # every t()/tk() key has Arabic
```
For changes to the portal, also run the browser checks against a fresh server (`py -m uvicorn invoice_desk.api:app --port 8000`, restarted after Python changes). Start it with `INVOICE_DESK_NOW=2026-11-06T12:00:00Z` so the checks do not depend on the hour (the Today chart has one point in the first hour of the Riyadh day):
```bash
py tools/ui_check.py              # behaviour: directions, badge, waking screen, error messages, uploads
py tools/a11y_check.py            # axe-core on every page in English/Arabic, light/dark, plus keyboard checks
```
- Every change needs tests.
- Every new UI string goes into both English and Arabic (`web/src/locales/en.json`, `ar.json`), and the right-to-left layout must look right.

**Safety**
- Never store or log API keys.
- Do not use the internet (web search, web fetch, curl, wget, downloads) without asking first. Installing this project's dependencies from npm or pip is fine.
- Do not touch files outside this repo folder.

**Wording**
- Do not claim compliance or accuracy that cannot be proved. Keep wording plain and honest.
- No em dashes, in code, docs, UI text or commit messages.

**End of every task**: write a short report covering what changed, the tests run, what is left, and how to verify it by hand.

## What this is

invoice-desk is a Saudi e-invoice intake desk. A FastAPI backend reads invoices (text, PDF, image), validates the extracted fields with a rule engine whose rules live in SQLite, auto-approves, routes to human review or rejects, and logs everything. A React + TypeScript portal (`web/`) is built to `web/dist` and served by the same FastAPI app.

## Project layout

```
src/invoice_desk/        Python package (installed from src/ via pyproject.toml)
  api.py                 FastAPI app: create_app(), routes under /api, role checks, rate limiter,
                         serves web/dist as the SPA. Module-level `app` is what uvicorn loads.
  desk.py                Service layer (no HTTP): submit/process pipeline, review, versioned rules,
                         simulate (dry run), stats, audit, CSV export, reset.
  rules.py               20 rule types (RULE_TYPES), safe custom-expression evaluator (AST allowlist),
                         run_rules() and decide().
  default_rules.py       Rule set seeded into a fresh database.
  extractors.py          RuleBasedExtractor (no key needed), ClaudeExtractor, prompts, PDF text.
  providers.py           Gemini / Groq / OpenRouter / Ollama / OpenAI adapters; build_extractor().
  ubl.py                 UBL 2.1 XML invoices read directly (no AI); refuses DOCTYPE/ENTITY.
  schema.py              Field names (FIELDS, REQUIRED, NUMERIC) and the JSON schema for AI extraction.
  db.py                  Thin SQLite wrapper and table schema.
  auth.py                HMAC-signed tokens; roles viewer < reviewer < admin; demo login.
  evaluation.py          Scores reader + rules against data/samples/answers.json.
  samples.py             Lists/serves the bundled sample invoices; demo_plan() (generated history via demo_history.py).
  demo_snapshot.py       The demo's finished history (data/demo_snapshot.json.gz): build(), materialize() (moves dates by
                         whole weeks), insert() in one transaction, fingerprint(). Rebuild with
                         `py tools/build_demo_snapshot.py` whenever rules, vendors, the reader or the generator change;
                         tests/test_demo_snapshot.py fails until you do.
  vendors.py             Vendor name matching (normalise + score), IBAN mod-97, PO matching, CSV parsing.
  qr.py                  ZATCA-style TLV QR encode/decode.  qrscan.py: reads QR codes from images and PDF pages.
  textnorm.py            Arabic digits, numbers, dates.  hijri.py + hijri_table.py: Umm al-Qura dates
                         (table generated by tools/build_hijri_table.mjs; do not edit by hand).
  mcp_server.py          MCP server (stdio) exposing read/check tools.
tests/                   pytest suite; conftest.py sets INVOICE_DESK_AUTOCREATE=0 and provides
                         `desk` (in-memory, sync, fixed today=2026-11-05, empty vendor master), `auth`, `good` fixtures.
web/                     Portal source: src/App.tsx, src/views/*.tsx, src/api.ts, src/i18n.ts (EN/AR).
web/dist/                Built portal, committed so Node is not needed to run the app.
data/samples/            92 synthetic invoices + answers.json (generated, do not hand-edit): the original 60,
                         18 for the checks against ZATCA e-invoicing fields, 11 for vendors and POs (own seeds), and
                         PDF copies of three of those (inv-090 to 092; `--pdf-copies` adds them without touching the rest),
                         plus vendors.csv and purchase_orders.csv, loaded into fresh and reset demo databases.
tools/generate_data.py   Regenerates data/samples (needs qrcode, reportlab, playwright+chromium).
tools/e2e.py             Playwright walk-through against a running server; rewrites docs/screens/*.png.
Dockerfile, docker-compose.yml   Multi-stage build (Node builds portal, Python serves on port 7860).
.github/workflows/ci.yml         CI: `pytest -q` on Python 3.12, and `npm ci && npm run build` in web/.
```

Key design points:
- Keep HTTP concerns in `api.py` and business logic in `desk.py`.
- Rules are data: any rule change goes through `Desk.upsert_rule`/`delete_rule`/`reorder_rules`/`rollback`, each of which snapshots a new rule version.
- The AI key arrives per request in `X-LLM-Provider` / `X-LLM-Key` / `X-LLM-Model` headers and must never be stored or logged (tests check this).
- If an AI call fails during normal intake, processing falls back to the rule-based reader. The AI evaluation never falls back: a failed call is recorded as an error and left out of the figures.

## Running the tests

Requires Python 3.11+. On Windows use the `py` launcher:

```bash
py -m pip install -e ".[dev,mcp]"
py -m pytest
```

- `py -m pytest -q` for quiet output; `py -m pytest tests/test_rules.py -k vat` to narrow.
- pytest config lives in `pyproject.toml` (`pythonpath = ["src"]`, `testpaths = ["tests"]`).
- `tests/test_mcp.py` is skipped unless the `mcp` extra is installed.
- Provider tests use fake HTTP transports; no network or API keys are needed.
- Evaluation from the command line: `py -m invoice_desk.evaluation`.

## Running the server

```bash
py -m pip install -e .
py -m uvicorn invoice_desk.api:app --port 8000
```

Open http://localhost:8000 and pick a role (demo mode). API docs are at `/docs`.

Environment variables:
- `INVOICE_DESK_DB`: SQLite path; default `:memory:` (data resets on restart).
- `DEMO_MODE`: `1` (default) lets visitors pick a role; `0` requires real sign-in.
- `INVOICE_DESK_USERS`: `name:password:role,...` for real sign-in.
- `INVOICE_DESK_SECRET`: token signing secret (random per process if unset).
- `INVOICE_DESK_ALLOW_LOCAL=1`: enables the Ollama (local model) provider.
- `INVOICE_DESK_AUTOCREATE=0`: skip building the module-level `app` (used by tests).
- `INVOICE_DESK_NOW`: an ISO moment (`2027-03-01T12:00:00Z`) that every Desk without its own clock starts at, then runs at real speed; unset or `real` is the real clock. `tests/conftest.py` defaults it to 2026-11-06T12:00:00Z, so no test reads the machine's date. Run the suite as another day with `INVOICE_DESK_NOW=2027-03-01T12:00:00Z py -m pytest`.

Docker: `docker compose up --build`, then open http://localhost:7860.

MCP server: `py -m invoice_desk.mcp_server` (needs the `mcp` extra).

## Rebuilding the web portal

Needs Node (CI uses Node 22).

```bash
cd web
npm ci
npm run build
```

- `npm run build` runs `tsc --noEmit` and then `vite build`, writing to `web/dist/`. The FastAPI app serves `web/dist` directly, so restart or refresh the server after a build. Commit the updated `web/dist` because the app ships with the built portal.
- `npm run typecheck` runs only the TypeScript check.
- Dev mode with hot reload: run the API on port 8000, then `npm run dev` in `web/`. Vite proxies `/api` to `http://127.0.0.1:8000`.
- The portal uses no UI or chart library; keep it that way (bundle is about 78 KB gzipped). Fonts are in `web/public/fonts`.
