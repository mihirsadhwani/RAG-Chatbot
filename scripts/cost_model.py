"""Cost model. Measures real prompt sizes from the KB context builder, applies EDITABLE price inputs.

    python scripts/cost_model.py          # prints and writes docs/COST_MODEL.md

PRICES ARE ASSUMPTIONS. Gemini pricing changes and the public pages disagree between API and Vertex tiers.
Confirm against https://ai.google.dev/gemini-api/docs/pricing and edit PRICE_* before quoting any figure.
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

from phase5_backend import knowledge_base as kb  # noqa: E402
from phase5_backend.rag_service import SYSTEM_INSTRUCTION  # noqa: E402

# ---- editable assumptions ---------------------------------------------------------------------------------
PRICE_IN_PER_M = 0.50       # USD per 1M input tokens  (assumed for gemini-3-flash-preview; verify)
PRICE_OUT_PER_M = 3.00      # USD per 1M output tokens (assumed; verify). Thinking tokens bill as output.
CHARS_PER_TOKEN = 4.0       # rough; Indian-language text and tables tokenise worse
OUT_TOKENS_ANSWER = 120     # typical short factual answer
THINKING_OVERHEAD = 250     # extra billed reasoning tokens per call on a thinking model (assumption)
USD_INR = 88.0              # assumption
VOLUMES = [10_000, 100_000]

# Mix of traffic. Edit from analytics once real data exists. Blocked queries never reach the LLM.
MIX = {
    "blocked_by_guardrail": 0.18,   # advice / off-scope: free
    "llm_answered": 0.42,           # reaches the LLM
    "fallback_answered": 0.40,      # LLM too slow or rate-limited: deterministic engine, ~free
}

SAMPLES = {
    "single scheme fact": "What is the expense ratio of HDFC Mid Cap Fund Direct Growth?",
    "two-scheme comparison": "Compare the expense ratio of HDFC Mid Cap Fund Direct Growth and ICICI Prudential Mid Cap Direct Plan Growth",
    "category across AMCs": "What is the expense ratio of the mid cap funds?",
    "all schemes (broad)": "Which scheme has the lowest expense ratio?",
}


def tokens(chars):
    return chars / CHARS_PER_TOKEN


def main():
    rows = []
    for name, q in SAMPLES.items():
        ctx, used, _ = kb.build_context(q)
        in_tok = tokens(len(ctx) + len(SYSTEM_INSTRUCTION) + len(q) + 200)
        out_tok = OUT_TOKENS_ANSWER + THINKING_OVERHEAD
        cost = in_tok / 1e6 * PRICE_IN_PER_M + out_tok / 1e6 * PRICE_OUT_PER_M
        rows.append((name, len(used), int(in_tok), int(out_tok), cost))

    # weighted average cost of an LLM call, assuming mostly single-scheme and some broad queries
    weights = [0.55, 0.15, 0.15, 0.15]
    avg_llm = sum(w * r[4] for w, r in zip(weights, rows))
    blended = MIX["llm_answered"] * avg_llm  # fallback + blocked cost ~0 in LLM spend

    L = ["# Cost model", "",
         "> **Every price below is an assumption**, not a quote. Edit the constants at the top of "
         "`scripts/cost_model.py` and re-run it. Prompt sizes are *measured* from the real context builder; "
         "token counts use ~4 chars/token.", "",
         "## 1. Cost of one LLM call (measured prompt size × assumed price)", "",
         f"Assumed: ${PRICE_IN_PER_M}/1M input, ${PRICE_OUT_PER_M}/1M output, {THINKING_OVERHEAD} extra thinking tokens/call.", "",
         "| Query type | Schemes in context | Input tokens | Output tokens (incl. thinking) | Cost / call (USD) |",
         "|---|---|---|---|---|"]
    for n, k, i, o, c in rows:
        L.append(f"| {n} | {k} | {i:,} | {o} | ${c:.5f} |")
    L += ["", f"Weighted average LLM call: **${avg_llm:.5f}** (55% single-scheme, 15% each other type).", "",
          "## 2. Traffic mix", "", "| Path | Share | LLM cost |", "|---|---|---|"]
    for k, v in MIX.items():
        L.append(f"| {k} | {v:.0%} | {'$0' if k != 'llm_answered' else 'avg call above'} |")
    L += ["", "The mix is an assumption; the observed engine split in `eval/RESULTS.md` shows that at the current 2.5 s "
          "LLM budget most calls fall back (cost ~0 but quality drops). Raising the budget raises the LLM share and the bill.", "",
          f"**Blended LLM cost per query: ${blended:.5f}** (≈ ₹{blended * USD_INR:.3f}).", "",
          "## 3. Monthly cost at volume", "",
          "| Queries / month | LLM spend (USD) | LLM spend (INR) | Infra (hosting, free tier) | Notes |", "|---|---|---|---|---|"]
    for v in VOLUMES:
        L.append(f"| {v:,} | ${blended * v:,.2f} | ₹{blended * v * USD_INR:,.0f} | ~$0 to $20 | free-tier rate limits bind long before cost does |")
    L += ["", "## 4. Sensitivity (what moves the bill)", "",
          "| Scenario | Blended $/query | 100k queries/month |", "|---|---|---|"]
    scenarios = [
        ("Base", 1.0, 1.0, 1.0),
        ("Prices 2× higher", 1.0, 2.0, 1.0),
        ("LLM budget raised: 85% reach LLM", 0.85 / MIX["llm_answered"], 1.0, 1.0),
        ("Context capped to top-5 schemes (-40% input)", 1.0, 1.0, 0.6),
        ("Cache repeated factual questions (-30% LLM calls)", 0.7, 1.0, 1.0),
    ]
    for name, shareX, priceX, ctxX in scenarios:
        b = 0
        for w, r in zip(weights, rows):
            in_tok, out_tok = r[2] * ctxX, r[3]
            c = (in_tok / 1e6 * PRICE_IN_PER_M + out_tok / 1e6 * PRICE_OUT_PER_M) * priceX
            b += w * c
        b *= MIX["llm_answered"] * shareX
        L.append(f"| {name} | ${b:.5f} | ${b * 100_000:,.2f} |")
    L += ["", "## 5. Takeaways for the PM",
          "- Unit cost is tiny; **latency and rate limits** are the binding constraints, not spend.",
          "- The most expensive queries are broad ones that stuff all 26 schemes into context. Capping context is the cheapest lever.",
          "- Guardrail short-circuits are free *and* safe: every advice question blocked before the LLM saves cost and risk.",
          "- Re-run this with real token counts (`usageMetadata` from the API) once logging is added; replace the mix with analytics."]
    out = "\n".join(L) + "\n"
    with open(os.path.join(ROOT, "docs", "COST_MODEL.md"), "w", encoding="utf-8") as f:
        f.write(out)
    print(out)


if __name__ == "__main__":
    main()
