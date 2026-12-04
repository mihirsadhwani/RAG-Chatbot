# Cost model

> **Every price below is an assumption**, not a quote. Edit the constants at the top of `scripts/cost_model.py` and re-run it. Prompt sizes are *measured* from the real context builder; token counts use ~4 chars/token.

## 1. Cost of one LLM call (measured prompt size × assumed price)

Assumed: $0.5/1M input, $3.0/1M output, 250 extra thinking tokens/call.

| Query type | Schemes in context | Input tokens | Output tokens (incl. thinking) | Cost / call (USD) |
|---|---|---|---|---|
| single scheme fact | 1 | 3,850 | 370 | $0.00304 |
| two-scheme comparison | 26 | 5,459 | 370 | $0.00384 |
| category across AMCs | 5 | 6,979 | 370 | $0.00460 |
| all schemes (broad) | 26 | 6,933 | 370 | $0.00458 |

Weighted average LLM call: **$0.00362** (55% single-scheme, 15% each other type).

## 2. Traffic mix

| Path | Share | LLM cost |
|---|---|---|
| blocked_by_guardrail | 18% | $0 |
| llm_answered | 42% | avg call above |
| fallback_answered | 40% | $0 |

The mix is an assumption; the observed engine split in `eval/RESULTS.md` shows that at the current 2.5 s LLM budget most calls fall back (cost ~0 but quality drops). Raising the budget raises the LLM share and the bill.

**Blended LLM cost per query: $0.00152** (≈ ₹0.134).

## 3. Monthly cost at volume

| Queries / month | LLM spend (USD) | LLM spend (INR) | Infra (hosting, free tier) | Notes |
|---|---|---|---|---|
| 10,000 | $15.21 | ₹1,339 | ~$0 to $20 | free-tier rate limits bind long before cost does |
| 100,000 | $152.12 | ₹13,386 | ~$0 to $20 | free-tier rate limits bind long before cost does |

## 4. Sensitivity (what moves the bill)

| Scenario | Blended $/query | 100k queries/month |
|---|---|---|
| Base | $0.00152 | $152.11 |
| Prices 2× higher | $0.00304 | $304.21 |
| LLM budget raised: 85% reach LLM | $0.00308 | $307.83 |
| Context capped to top-5 schemes (-40% input) | $0.00110 | $109.91 |
| Cache repeated factual questions (-30% LLM calls) | $0.00106 | $106.47 |

## 5. Takeaways for the PM
- Unit cost is tiny; **latency and rate limits** are the binding constraints, not spend.
- The most expensive queries are broad ones that stuff all 26 schemes into context. Capping context is the cheapest lever.
- Guardrail short-circuits are free *and* safe: every advice question blocked before the LLM saves cost and risk.
- Re-run this with real token counts (`usageMetadata` from the API) once logging is added; replace the mix with analytics.
