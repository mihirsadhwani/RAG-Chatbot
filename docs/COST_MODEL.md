# Cost model

> **Prices:** `gemini-3-flash-preview` list prices were checked on 2026-12-04 against the Gemini Developer API pricing page (paid tier, text input). Prices change; re-check before quoting. **Still assumptions:** token counts (~4 chars/token; prompt *sizes* are measured from the real context builder), the thinking-token overhead, the traffic mix and USD/INR. The prototype currently runs on the free tier, so its actual spend is $0; the figures below are what the paid tier would cost.

## 1. Cost of one LLM call (measured prompt size × list price)

Price: $0.5/1M input, $3.0/1M output (thinking tokens bill as output). Assumed: 250 extra thinking tokens/call.

| Query type | Schemes in context | Input tokens | Output tokens (incl. thinking) | Cost / call (USD) |
|---|---|---|---|---|
| single scheme fact | 1 | 3,850 | 370 | $0.00304 |
| two-scheme comparison | 2 | 4,912 | 370 | $0.00357 |
| category across AMCs | 5 | 6,979 | 370 | $0.00460 |
| all schemes (broad) | 26 | 6,933 | 370 | $0.00458 |

Weighted average LLM call: **$0.00358** (55% single-scheme, 15% each other type).

## 2. Traffic mix

| Path | Share | LLM cost |
|---|---|---|
| blocked_by_guardrail | 18% | $0 |
| llm_answered | 42% | avg call above |
| fallback_answered | 40% | $0 |

The mix is an assumption; the observed engine split in `eval/RESULTS.md` shows that at the current 2.5 s LLM budget most calls fall back (cost ~0 but quality drops). Raising the budget raises the LLM share and the bill.

**Blended LLM cost per query: $0.00150** (≈ ₹0.132).

## 3. Monthly cost at volume

| Queries / month | LLM spend (USD) | LLM spend (INR) | Infra (hosting, free tier) | Notes |
|---|---|---|---|---|
| 10,000 | $15.04 | ₹1,323 | ~$0 to $20 | free-tier rate limits bind long before cost does |
| 100,000 | $150.39 | ₹13,235 | ~$0 to $20 | free-tier rate limits bind long before cost does |

## 4. Sensitivity (what moves the bill)

| Scenario | Blended $/query | 100k queries/month |
|---|---|---|
| Base (Gemini 3 Flash Preview, verified list price) | $0.00150 | $150.38 |
| All LLM calls on Flash-Lite 3.1 ($0.25/$1.5; alias target unverified) | $0.00075 | $75.19 |
| All LLM calls on Flash-Lite 3.5 ($0.3/$2.5; alias target unverified) | $0.00101 | $101.11 |
| Prices 2× higher | $0.00301 | $300.77 |
| LLM budget raised: 85% reach LLM | $0.00304 | $304.35 |
| Context capped to top-5 schemes (-40% input) | $0.00109 | $108.88 |
| Cache repeated factual questions (-30% LLM calls) | $0.00105 | $105.27 |

## 5. Takeaways for the PM
- Unit cost is tiny; **latency and rate limits** are the binding constraints, not spend.
- The most expensive queries are broad ones that stuff all 26 schemes into context. Capping context is the cheapest lever.
- Guardrail short-circuits are free *and* safe: every advice question blocked before the LLM saves cost and risk.
- Re-run this with real token counts (`usageMetadata` from the API) once logging is added; replace the mix with analytics.
