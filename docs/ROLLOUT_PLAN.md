# Rollout plan

Each stage has an **entry gate**, a **success bar** to advance, and **kill criteria** that stop or roll back. Numbers are proposed thresholds, to be tuned with real data.

| Stage | Who | Duration | Entry gate | Advance when | Kill / roll back if |
|---|---|---|---|---|---|
| 0. Internal dogfood | Team + 10 friendly testers | 1-2 weeks | Eval + red-team pass launch bars; disclaimers in UI | 200+ queries reviewed by hand; no high-severity break; helpfulness ≥ 70% | Any answer that reads as advice and gets past the guardrail; any wrong-number report that can't be explained |
| 1. Closed beta | ~100 invited first-time investors | 3-4 weeks | Stage 0 exit; feedback + report buttons live; legal skim of copy | Trusted-answer rate ≥ 75%; refusal satisfaction ≥ 50%; fallback share < 40%; cost/query within budget | Under-refusal > 2% on sampled logs; ≥ 3 independent wrong-number reports; refusal satisfaction < 30% (users feel stonewalled) |
| 2. Public launch (staged) | 10% → 50% → 100% of traffic | 2-3 weeks | Stage 1 exit; **legal review complete**; on-call owner named | Guardrail metrics green for 7 days at each step | Any guardrail threshold in [METRICS_FRAMEWORK.md](METRICS_FRAMEWORK.md) breached for 24 h; regulator or press contact |
| 3. Steady state | All | ongoing | | Weekly review cadence | Quarterly: re-evaluate scope (more AMCs? Regular plans?) |

## Rollback mechanics
- Feature flag for the whole chat panel; dashboard and compare keep working.
- Guardrail rules are config-like (single module): can be tightened in minutes without a model change.
- Live data can be switched to the dated snapshot (`kb_fallback` path) independently.

## What would make me *not* launch
1. Legal says even "compare by factor" implies a recommendation.
2. Beta refusal satisfaction stays below 30% after two copy iterations (the product's core promise is unwelcome).
3. Cost per query can't be brought under budget at 10k queries/month without cutting accuracy.

## Dependencies and owners (placeholders)
Legal/compliance review · Data refresh scheduler (GitHub Action) · LLM provider quota · On-call for stage 2.
