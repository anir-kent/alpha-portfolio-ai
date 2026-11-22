# Portfolio Rebalancing

An advisor-assist platform for wealth management. It ingests research Reports, extracts cited Insights, and monitors synthetic Client Portfolios against their Target Allocations. A deterministic engine computes drift, a priority score and the Suitability Rule outcomes. A GenAI layer interprets the research, proposes a bounded Research Tilt and writes the rationale, the advisor memo and a "why this client, why now" narrative, and a grounding validator holds it to its citations. Humans decide through a tiered workflow (Advisor always, Compliance on a breach, Investment Committee when high-impact), and every step lands in one hash-chained audit trail. **Nothing is ever executed:** Approved means cleared to act on outside this system.

Vocabulary: `GLOSSARY.md`. Decisions: `docs/adr/`. Spec: `.scratch/ai-portfolio-rebalancing/spec.md`. Coding standards and checks: `CODING_STANDARDS.md`.

## Data stance

**Market data is real; Clients are synthetic** (ADR-0003). No real client data is used anywhere.

- **Market data snapshot** (`data/market_snapshot.json`, committed). About 30 real Instruments from Twelve Data: 13 equities, 11 sector ETFs covering the 11 GICS sectors, SPY, 4 bond ETFs and a cash proxy (SGOV). The committed snapshot was fetched on 2026-11-03 (prices as of the 2026-11-02 close, with 30 daily closes of history each). The app reads only this file, so it runs fully offline. The refresh script is the only code that uses the network.
- **Fund look-through** (`data/fund_lookthrough.json`, hand-built). Sector weights for every fund and ETF, because the free tier provides none. Sector ETFs are 100% their sector, bond funds are `Fixed Income` and the cash proxy is `Cash`.
- **Synthetic Clients** (`app.seeder`). 25 generated Clients across four Risk Profiles, with taxable and tax-advantaged accounts. Generation is deterministic: the same seed and snapshot give identical Clients, Accounts, Holdings, Target Allocations and Restrictions. Review-due dates are relative to the snapshot date. Names and emails are invented (`*.example.invalid`).
- **Research** (`app.research_seed`). Five sample Reports (the two provided PDFs plus three synthetic house views), the hand-transcribed p3 scorecard of the Q2 research update (`data/seed/q2_scorecard_p3.json`) and sample Insights. No LLM is involved: every seeded Insight is approved as human-verified, and the audit trail records that (actor `seed`, `human_verified: true`).
- **LLM calls** are always live (see The LLM layer below). The tests run offline on fake chat models, so they need no key.

### Planted scenarios

These are fixed by the seed and the committed snapshot. Tests and the walkthrough assert them.

| Client | Scenario | What the first Analysis Run produces |
| --- | --- | --- |
| C001 | Heavy tech | Sector concentration breach (SR-03) through look-through; drift in band, so no Recommendation |
| C002 | Overweight energy | A Recommendation still in breach after trading, so the Advisor's accept needs Compliance. When the model proposes a large enough Research Tilt, its turnover also reaches the high-impact threshold and it needs the Investment Committee as well |
| C003 | Cash drag | A clean but high-impact Recommendation (turnover 25%), so it needs the Investment Committee |
| C004 | Holds restricted XOM | Client Restrictions breach (SR-05) on what is held; drift in band, so no Recommendation |
| C005 | Clean | No breach, no drift and no Recommendation: the system does not over-recommend |

## Setup

You need Python 3.13 with [uv](https://docs.astral.sh/uv/) and Node 22.

```bash
uv sync                                 # backend dependencies into .venv
source .venv/bin/activate
cp .env.example .env                    # then set APP_SEED_USER_PASSWORD (and the keys below, if you need them)
(cd frontend && npm ci && npm run gen:api)   # frontend dependencies and the typed API client
uv run pre-commit install               # optional: the lint, format and type checks on each commit
docling-tools models download           # one-off: the Docling layout, table and OCR models (about 0.7 GB, cached in ~/.cache/docling)
```

**Install size.** Docling brings PyTorch, so `uv sync` is large (about 1.8 GB in `.venv`) and the model download adds about 0.7 GB. Without the download step, the first uploaded PDF fetches the models itself, which is slow. The test suite needs neither the models nor a network: it uses Markdown fixtures, fake embeddings and a fake reranker.

Every setting is an `APP_*` variable, read from the environment or the git-ignored `.env` (`app/settings.py`). A variable exported in your shell outranks `.env`, so check `env | grep ^APP_` when a setting seems ignored. Secrets are never committed. Only three keys matter: `APP_TWELVE_DATA_API_KEY` for the market-data refresh, `APP_LLM_API_KEY` for every AI step, the Assistant and the embeddings, and `APP_COHERE_API_KEY` for reranking (needed whenever `APP_LLM_API_KEY` is set). The engine, the Queue and the approvals work without any of them.

The Report Index settings (all optional; `.env.example` lists the defaults):

| Variable | Default | Meaning |
| --- | --- | --- |
| `APP_VECTOR_STORE` | `chroma` | `chroma` or `qdrant` (`memory` is for tests) |
| `APP_CHROMA_DIR` | `data/chroma` | where embedded Chroma keeps its files |
| `APP_QDRANT_DIR` / `APP_QDRANT_URL` | `data/qdrant` / unset | embedded Qdrant on disk, or a Qdrant server when the URL is set |
| `APP_EMBEDDING_MODEL` | `openai/text-embedding-3-small` | embeddings, through the `APP_LLM_BASE_URL` gateway |
| `APP_RETRIEVAL_K` | `10` | candidate Chunks per Retrieval Query, before reranking |
| `APP_COHERE_API_KEY` | unset | Cohere key for reranking |
| `APP_RERANK_MODEL` | `rerank-v3.5` | the Cohere reranker |
| `APP_RERANK_TOP_N` | `4` | Chunks kept per Retrieval Query after reranking |

The vector store is disposable: the Chunks live in SQLite. Changing `APP_EMBEDDING_MODEL` or `APP_VECTOR_STORE` needs a re-index (below).

## Seed and run

A fresh seed starts from an empty database:

```bash
rm -f data/app.db                       # fresh start (the database is created on first use)
uv run python -m app.seeder             # 25 synthetic Clients; --seed N for another deterministic set
uv run python -m app.research_seed      # 5 Reports and the human-verified Insights; idempotent
uv run python -m scripts.reindex_reports   # optional: chunk and embed the seeded Reports (needs the keys); --rebuild re-embeds from SQLite
```

Then start the API and the UI in two terminals:

```bash
uv run uvicorn app.main:create_app --factory --port 8000
cd frontend && npm run dev              # http://localhost:5173, which proxies /api to port 8000
```

- Log in with any role name as the username (`advisor`, `relationship_manager`, `compliance_officer`, `investment_committee`, `auditor`, `research_analyst`, `platform_owner`, `portfolio_manager`). The password for every role is `APP_SEED_USER_PASSWORD`.
- As `research_analyst`, open Research and upload a PDF, DOCX, PPTX, Markdown or text Report (up to 20 MiB, and 50 pages for a PDF). It shows as pending while the background job runs Docling, indexes the Chunks and makes the one extraction call. The Insights then appear under To review. This needs `APP_LLM_API_KEY` and `APP_COHERE_API_KEY`.
- As `advisor`, start an Analysis Run from the Queue. You can also start one with `uv run python -m app.analysis` or `POST /api/analysis/runs`. The OpenAPI docs are at <http://localhost:8000/docs>.
- With `APP_LLM_API_KEY` set, the Analysis Run's AI steps and the Assistant call the model live. Without it each AI step is reported as failed, and the deterministic results still stand.

## Demo walkthrough

**Scripted:** `uv run python -m scripts.walkthrough`. It plays the planted scenarios from the Queue to the Auditor's evidence through the HTTP API. It runs live, on a fresh throwaway database (never `data/app.db`), against the model `APP_LLM_API_KEY`, `APP_LLM_BASE_URL` and `APP_LLM_MODEL` name, so its Analysis Run takes minutes. It prints each claim with its evidence and exits non-zero if any claim fails. The acts:

1. Queue: ranking, the four-part score breakdown, labels, the SLA flag, cited narratives, filter and sort.
2. Drill-down: look-through, sector concentration and Restriction breaches, approved research, RM masking.
3. Recommendation: Trade Lines, post-trade Suitability, the bounded Research Tilt, the grounded memo.
4. A single-approver accept, the Compliance exception on C002 and a Compliance block. The single-approver and block cases are picked from the Queue by approval route, since the Research Tilts shape the Trade Lines of every other Portfolio.
5. Modify C003 into a breach, then Compliance and the Investment Committee in order.
6. Access denied.
7. Auditor evidence: lineage, overrides, the human-verified marker, chain verification, governance, adversarial fixtures.
8. Supersession and the clean Portfolio.

`tests/test_walkthrough.py` plays the same acts on every test run, on a fake chat model.

**In the browser:** `docs/manual-e2e-guide.md` tells the same story role by role, with a tick list in `docs/manual-e2e-checklist.md`.

## Working UI roles

Navigation follows each role's permissions, and the server enforces every action.

- **Advisor** and **Relationship Manager**: Queue, Portfolio drill-down (with the approved research on what it holds) and Recommendations. The Relationship Manager sees Client fields masked.
- **Compliance Officer**: Approvals and LLM Exchanges. **Investment Committee**: Approvals.
- **Research Analyst**: the Research screen. It opens on To review (every Insight awaiting review, grouped by Report), with Upload Report and the Reports library. Each Insight is approved or rejected beside its cited page, by mouse or keyboard. Only approved Insights reach the Advisor.
- **Auditor**: Audit, Lineage, Governance and LLM Exchanges.
- **Platform Owner**: Governance, LLM Exchanges, Config and Health. It changes configuration through the API (`PATCH /api/config`, see `/docs`). **Portfolio Manager**: Config (read-only), and Portfolios and drift through the API.
- **Config** and **Health** (for the roles that can read them) are read-only screens of `GET /api/config` and `GET /api/health`; changes go through `PATCH /api/config`.
- Each role opens on its first screen.
- Every role has the Assistant, which answers questions about the screen in view.

## Refresh market data

```bash
APP_TWELVE_DATA_API_KEY=<free key> uv run python -m app.market_refresh
```

The refresh respects the free tier (8 symbols per minute, so it takes about 4 minutes) and leaves the existing snapshot untouched if any symbol fails. A refreshed snapshot changes the seeded Holdings' values and every prompt built from them. After refreshing, check the planted scenarios still hold (`uv run pytest`).

## The LLM layer

Every LLM call is live. `get_chat_model(settings)` in `app/chat_model.py` is the one place that names a provider; everything else runs on the LangChain chat model it returns. Prompts live in `app/prompts.py` and are versioned, every call logs its model and prompt version to the audit chain, and every model call is stored as an LLM Exchange (ADR-0004, ADR-0011).

- **Provider.** `APP_LLM_BASE_URL` and `APP_LLM_MODEL`; the default is OpenRouter (`https://openrouter.ai/api/v1/`, `anthropic/claude-sonnet-5.5`), so another model is a config change, and any other OpenAI-compatible URL (LiteLLM, say) gets the OpenAI integration. Through OpenRouter, calls are routed only to providers that support every parameter sent, so the reply's JSON schema is always enforced. SDK retries are off, so every request that reaches the wire is one an Exchange records. `APP_LLM_TEMPERATURE` is sent only when set: Claude 5 models accept none, and through OpenRouter a request carrying one finds no endpoint. The governance model card reports what is sent.
- **The pipeline graph** (`app/llm_graph.py`) runs Insight extraction, the Research Tilt proposal, the Recommendation narrative and the priority narrative. Nodes: `generate`. Edges: `START -> generate -> END`. `generate` makes one structured-output model call; there is no retry edge, so a reply that is not a JSON object fails the step and the step's own failure outcome handles it.
- **The Copilot graph** (`app/assistant_agent.py`) answers one Question. It is hand-built, with no prebuilt agent helpers. Nodes: `copilot` (one model request: call tools or reply), one node per read-only lookup (`look_up_queue`, `look_up_portfolio`, ...) and per Copilot Function (`run_analysis`, `who_needs_attention`, ..., `write_memo`), `validate` (the grounding and PII guard) and `budget_exhausted`. Edges: a conditional edge from `copilot` routes each tool call in the reply to its lookup's node, else `copilot -> validate`; the diagram generated from the compiled graph is in `docs/architecture/05-building-block-view.md`; several calls in one reply run in order, each lookup node going on to the next call's node; `START` and the last lookup node route to `copilot`, or to `budget_exhausted` when the request budget (`APP_ASSISTANT_REQUEST_LIMIT`, default 12) is spent; `validate -> END` when the draft is accepted, the one retry is used or a Client is named (the turn then fails), else back to `copilot` with the failing Claims (the Self-correction edge); `budget_exhausted -> END`.
- **Capture.** A callback (`ExchangeCapture` in `app/exchanges.py`) stores one Exchange per model call, with the Graph Node that made it, and the Exchange's id and hash go into the Audit Event. A call that cannot be stored fails closed.
- **Old Exchanges.** Exchanges stored before recorded mode was removed keep their stored `mode` ("recorded"), because it is part of their hash and chain verification must still pass. Nothing reads it any more.
- **Tests** never touch a network: the suite refuses real provider transports, and `tests/fake_chat.py` has the fakes (`FakeChatModel`, scripted per request; `DemoPipeline`, deterministic replies for the seeded demo run).
- **Live evals.** `uv run python -m tests.fixtures.assistant_eval` runs the Assistant guardrail eval live and writes `data/assistant_eval.json`, which the model card shows. `uv run python -m tests.fixtures.rebalancing_eval` runs the six Rebalancing Agent cases three times each against the configured model, reports pass^3 per case and the ship bar, and writes `data/rebalancing_eval.json`. Live smoke test: `LLM_LIVE=1 APP_LLM_API_KEY=... uv run pytest tests/test_research.py -k live`.

- **Optional RAGAS eval.** `uv run --extra eval python -m scripts.eval_ragas` runs the extraction graph on the labelled Reports and scores faithfulness, context precision and context recall with RAGAS, judged by the app's chat model and embeddings, into `.scratch/rag-insight-extraction/ragas.md`. `ragas` is the optional `eval` extra (`uv sync --extra eval`); the main install and the test suite do not need it. Its judge calls are not Exchanges and are not audited: they bypass the LLM layer, and the extraction runs against a throwaway database.

## Tests and checks

```bash
uv run pytest -n auto                   # the whole suite, offline, on fake chat models, one worker per CPU core
uv run pytest tests/test_copilot_graph.py  # while working: just the files the change touches
uv run ruff check && uv run ruff format --check && uv run mypy
cd frontend && npm run lint && npm run format:check && npm run typecheck
uv run python -m scripts.architecture_doc check       # the architecture document; --no-mermaid without Node
uv run python -m scripts.architecture_doc regenerate  # rewrite its code-derived tables (e.g. the RBAC matrix)
uv run python -m scripts.architecture_doc build       # per release, on a clean tree: the stamped PDF in build/architecture/
```

The architecture document lives in `docs/architecture/` (arc42, one file per section, Mermaid inline). Its tables between `BEGIN GENERATED` / `END GENERATED` markers are generated from the code, and CI's `check` fails when one is stale, a section or required heading is missing, a relative link or anchor is broken, or a Mermaid block does not render.

The suite tests behaviour at two seams (spec, Testing Decisions):

- **The HTTP API**, on seeded synthetic data and the committed snapshot. It covers:
  - the Queue and drift;
  - every Suitability Rule;
  - the Recommendation lifecycle and the tiered approvals, including the invariant that no Recommendation reaches Approved without a human Decision at every required step (`tests/test_approvals.py`);
  - RBAC and masking;
  - the audit chain and lineage;
  - the end-to-end walkthrough.
- **The chat model**, the only test double: LangChain fake chat models stand in for the provider (`tests/fake_chat.py`). It includes the grounding fixtures: a fabricated quote, a wrong number and an uncited asset call must each be flagged (`tests/test_grounding.py`, `tests/test_governance.py`).

CI (`.github/workflows/ci.yml`) runs every check on each push and pull request.

## Scoring reference

`GET /api/queue` returns the current Analysis Run. It filters by `label`, `risk_profile`, `review_due_from/to` and `sla_breached`, and sorts by `sort`/`order`.

The score (0-100) is a weighted sum of four components, each normalised to 0-100:

- **drift:** Portfolio Drift, full at 10 pp.
- **risk:** the worst Asset-Class Drift, as a share of the Risk Profile's breach threshold.
- **opportunity:** look-through exposure to sectors with an approved Insight.
- **urgency:** days past review-due, as a share of the SLA.

The labels are High >= 70, Medium >= 40, else Low. Weights, Tolerance Bands, tilt bounds, `sla_days` and the approval thresholds come from `/api/config`. Days are measured at the market snapshot date.
