# MF Facts: a facts-only mutual fund assistant

A facts-only mutual fund assistant covering **26 schemes from 5 fund houses (AMCs)**: HDFC, ICICI Prudential, SBI, Axis and Bandhan. It answers factual questions (NAV, expense ratio, SIP minimum, exit load, holdings, returns) from a cited, dated knowledge base and declines to give investment advice or recommendations. A comparison tool and an analytics tab sit around the chat.

> Information only, not investment advice. Data is scraped from public Groww scheme pages and refreshed on a schedule.

## The problem

- Fund facts are scattered across factsheets, AMC sites and aggregators, so finding one number takes minutes.
- General chatbots state NAVs and expense ratios confidently and sometimes wrongly. They also drift into "you should buy this", which is a trust and compliance risk in finance.
- Dashboards show data but cannot answer long-tail questions such as "what is the exit load if I redeem after 8 months?" or "which funds hold Coforge?"

**Primary user:** a first-time retail investor (22–35) researching SIPs and comparing funds across AMCs.
**Secondary user:** a support, wealth, or business analyst who needs fast, accurate, exportable scheme data.

## How the product solves it

| Problem | Solution |
|---|---|
| Hallucinated numbers | Hybrid RAG + structured knowledge base over 26 scraped Groww schemes; every answer carries a source link |
| Risky advice | Guardrails refuse advice-seeking and unsupported AMCs |
| False diversification | **Portfolio Overlap Analyzer** computes shared stocks & weight overlap across any 2–3 funds |
| Casual / Hinglish wording | Dynamic AMC + category detection and query normalisation |
| "Can we trust the AI?" | **AI Analytics**: latency, outcome mix, engine split, entry-point funnel, thumbs feedback, and in-app Golden Eval Scorecard |

## Features

- **AI Chat Assistant** with Groww citations, conversation history follow-ups, copy/save, and thumbs up/down feedback
- **Overview Dashboard** with KPI cards, annualised returns comparison chart, and top sector allocation
- **Multi-AMC Fund Explorer** with AMC filter pills (HDFC, ICICI, SBI, Axis, Bandhan) and detailed attributes
- **Compare Schemes & Portfolio Overlap**: factual side-by-side metric table (no "winner") + shared-holdings overlap calculator + **Export CSV**
- **SIP & Expense-Ratio Calculator** with projected growth and fee drag
- **AI Analytics**: total queries, cited-answer rate, helpful rate, avg/P95 latency, engine split, entry-point funnel, AMC demand, data freshness, Golden Eval Scorecard, and **Export CSV**
- **Evaluation and safety** (`eval/`, `benchmark/`, `docs/`): 126-question golden set in 5 buckets, red-team and held-out sets, simulated persona sessions, a 50-question benchmark kit, and PM docs (PRD, metrics, rollout, cost model). Start with [eval/RESULTS.md](eval/RESULTS.md), [docs/EVAL_METHODOLOGY.md](docs/EVAL_METHODOLOGY.md) and the [case study](CASE_STUDY.md)

## Live, always-latest data

Answers never rely on a stale copy. For every question the backend refreshes the schemes involved before answering:

1. **Groww scheme page** (embedded JSON, plain HTTPS, no browser): NAV, NAV date, expense ratio, AUM, min SIP, returns, ranks, holdings, sector split, Sharpe/Sortino/Alpha/Beta/Std-Dev, ISIN, AMFI code.
2. **AMFI `NAVAll.txt`** (official): NAV and date if Groww is unreachable.
3. **Stored snapshot** (`phase6_ui/public/fund_data.json`): last resort, clearly labelled as a snapshot in the answer.

Live results are cached for 5 minutes (`LIVE_TTL_SECONDS`). Each chat response carries `data_as_of` and `data_source` (`live` / `live_partial` / `snapshot`), and the UI shows them. A GitHub Action (`.github/workflows/refresh-data.yml`) refreshes the committed snapshot daily, which triggers a Vercel redeploy. Manual refresh: `python scripts/refresh_live.py`, or `GET /api/refresh`.

## Deploy everything on Vercel

One Vercel project (Root Directory = repository root) serves the React build and the FastAPI backend (`api/index.py`).

1. Import the GitHub repo in Vercel; leave the Root Directory empty. `vercel.json` already sets the build, the `/api/*` rewrite and `maxDuration`.
2. Add the environment variable `GEMINI_API_KEY` (optional: without it the deterministic engine answers).
3. Deploy. Check `/health`, `/api/status` and `/api/refresh`.

Notes: analytics are stored in `/tmp` on Vercel, so they are ephemeral. Offline pipeline tooling (Playwright, ChromaDB) is in `requirements-ingest.txt` to keep the function small.

Tests: `python -m pytest tests -q` (offline) and `python -m eval.run_eval` (golden set).

## Run locally

```bash
pip install -r requirements.txt
# .env in project root (never commit it):
#   GEMINI_API_KEY=your_key
python -m uvicorn phase5_backend.main:app --port 8001

cd phase6_ui && npm install && npm run dev      # http://localhost:5173
python -m eval.run_eval                         # regenerate golden-set results
```
