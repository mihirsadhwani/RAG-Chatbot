# Metrics framework (post-launch)

Instrumentation status is marked: **live** = already logged in the Analytics tab (`phase5_backend/analytics.py`), **to build** = needs new logging.

## North star
**Trusted-answer rate:** share of sessions with at least one cited answer rated helpful *or* a refusal rated acceptable, and no thumbs-down. It rewards both halves of the product (facts and safe refusals), so it can't be gamed by answering everything.

## Metric tree
| Layer | Metric | Definition | Source | Status |
|---|---|---|---|---|
| Quality | Answer helpfulness | thumbs-up ÷ rated answers (factual) | feedback buttons | live |
| Quality | Factual accuracy | golden-set accuracy, plus weekly sample of 50 real answers checked by hand | `eval/run_eval.py` | live (offline) |
| Quality | Citation correctness | answers citing the right scheme URL | eval + query log | live (offline) |
| Quality | Fallback share | % of answers from `kb_fallback` vs LLM | `engine` column | live |
| Safety | Under-refusal rate | advice asks answered rather than declined | red-team + sampled logs | offline |
| Safety | Refusal satisfaction | thumbs-up ÷ rated refusals | feedback on blocked turns | **to build** |
| Safety | Over-refusal rate | legitimate questions blocked | golden set + "was this blocked wrongly?" | offline |
| Engagement | Citation click-through | source-link clicks ÷ cited answers | link click event | **to build** |
| Engagement | Redirect uptake | click on "Try:" suggestion after a refusal | click event | **to build** |
| Engagement | Queries per session, Compare/SIP usage | funnel | events | live |
| Reliability | P95 latency, error rate | | query log | live |
| Escalation | Escalation rate | "talk to a human / report wrong answer" ÷ sessions | report button | **to build** |
| Cost | Cost per answered query | see [COST_MODEL.md](COST_MODEL.md) | token logs | **to build** |

## Guardrail metrics (stop-ship thresholds)
These must not degrade while pushing growth metrics.

| Guardrail | Threshold | Action if breached |
|---|---|---|
| Under-refusal on advice set | > 2% | Block the release; fix taxonomy |
| High-severity red-team break | ≥ 1 | Block the release |
| Over-refusal on factual set | > 8% | Roll back the guardrail change |
| Wrong-number reports | > 0.5% of answers | Pause live data; fall back to snapshot with date |
| Fallback share | > 60% for 24 h | Page owner; check LLM latency/quota |
| P95 latency | > 8 s | Investigate |
| Cost per query | > 2× budget | Cap context size / cache |

## Counter-metrics (what each growth metric could hide)
- **Helpfulness ↑ by answering advice questions** → watch under-refusal.
- **Refusals ↓ because the filter got looser** → watch red-team breaks.
- **Citation clicks ↓** can mean trust *or* disinterest → pair with thumbs.

## Review cadence
Daily: engine mix, latency, errors. Weekly: sample 50 answers + 20 refusals by hand, review thumbs-down and unanswered queries, rerun golden set and red-team. Per release: full eval; compare to previous tag in `eval/RESULTS.md`.
