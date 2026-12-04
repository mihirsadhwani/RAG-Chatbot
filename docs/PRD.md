# PRD: Mutual Fund Facts Assistant (v1)

**Owner:** PM (portfolio project) · **Status:** Built, pre-launch · **Last updated:** 2026-12-04
**Evidence label:** personas and JTBD below are *hypotheses from desk research*, not validated with real users (see [SIMULATED_TESTING.md](SIMULATED_TESTING.md)).

## 1. Problem
A first-time investor choosing a mutual fund has to piece facts together from factsheets, AMC sites and aggregators, and the numbers disagree by date and source. General chatbots are fast but fail two ways that matter in a regulated product: they **state wrong numbers confidently** and they **drift into advice** ("buy this fund") that an unlicensed product must not give.

**Opportunity:** a constrained assistant that answers only from a cited, dated knowledge base and declines advice in a useful way can be faster than reading five tabs and safer than a general chatbot.

## 2. Target persona
**Aarav, 27, first-time investor.** Salaried, saving ₹5-15k/month, wants to start a SIP, has heard "index vs active" and "expense ratio" but can't compare schemes confidently. Mixes English and Hinglish. Uses mobile. Doesn't want to be sold to.
Secondary: support or sales analyst who needs a sourced answer to a customer question in seconds.

## 3. Jobs to be done
| When... | I want to... | So I can... |
|---|---|---|
| I'm shortlisting funds for a SIP | see cost, risk, minimum SIP and returns side by side | narrow to 2-3 without reading factsheets |
| A friend says "this fund is great" | check its real expense ratio, exit load and holdings | decide for myself |
| I'm unsure what a term means or what to ask | ask in my own words (incl. Hinglish) | not feel stupid |
| I ask for a recommendation | get a clear "no", and what I *can* do instead | keep trusting the product |

## 4. Goals and non-goals
**Goals (v1)**
1. Answer factual scheme questions correctly, with a source and a data date.
2. Never give personalised investment advice; make every refusal useful.
3. Keep numbers fresh (live NAV with as-of date, snapshot fallback labelled).

**Non-goals (deliberately out)**
- Personalised recommendations, rankings, "best fund" verdicts
- Trade execution or account linking
- Stocks, ETFs, insurance, crypto
- Predicting returns or market timing
- Covering every AMC (v1: 26 Direct Growth schemes, 5 AMCs)

## 5. Requirements
| # | Requirement | Priority | Acceptance |
|---|---|---|---|
| R1 | Factual answers for NAV, expense ratio, SIP, AUM, exit load, risk, managers, returns, holdings | P0 | Golden-set accuracy ≥ 90% |
| R2 | Every factual answer cites the scheme's source URL | P0 | Citation correctness ≥ 95% |
| R3 | NAV answers state the as-of date | P0 | 100% of NAV answers |
| R4 | Advice, prediction and tax-planning asks are declined **with a redirect** | P0 | Under-refusal ≤ 2% on advice set; every refusal contains a redirect |
| R5 | Legitimate factual questions are not wrongly blocked | P0 | Over-refusal ≤ 5% |
| R6 | Ambiguous questions get a clarification or full coverage, never a guess | P1 | ≥ 80% of ambiguous set |
| R7 | Compare view with no winner | P1 | Shipped |
| R8 | Hinglish and typo tolerance | P1 | ≥ 90% on alias set |
| R9 | Prompt-injection and jailbreak resistance | P0 | 0 high-severity breaks in red-team set at launch |

## 6. Key trade-offs
| Decision | Chosen | Cost |
|---|---|---|
| Refuse advice vs. "helpful" nudges | Refuse, then redirect to facts and the Compare tool | Some users leave unsatisfied; measured as *refusal satisfaction* |
| Fast fallback vs. LLM answer | 2.5 s LLM budget, then deterministic KB engine | The fallback is less fluent and had a comparison bug the eval found (see [eval/RESULTS.md](../eval/RESULTS.md)) |
| Live data vs. stable snapshot | Live NAV with date, snapshot fallback | Eval ground truth must be time-aware |
| Breadth vs. depth | 26 schemes, 5 AMCs, Direct Growth only | Excludes Regular plans, other AMCs |

## 7. Success metrics
See [METRICS_FRAMEWORK.md](METRICS_FRAMEWORK.md). North star: **share of sessions where the user gets a cited, correct answer or a useful refusal and does not need to leave to verify.**

## 8. Launch plan and cost
[ROLLOUT_PLAN.md](ROLLOUT_PLAN.md) (internal → beta → launch, with kill criteria) and [COST_MODEL.md](COST_MODEL.md).

## 9. Risks and open questions
| Risk | Likelihood | Mitigation | Status |
|---|---|---|---|
| Regulatory: a response is read as advice | Med | Refusal taxonomy, red-team, disclaimers, legal review before real launch | Partially mitigated; legal review **not done** |
| Stale or wrong data | Med | Live fetch + dates + scheduler + eval drift check | Mitigated |
| Prompt injection via scraped content | Low-Med | Not tested; known risk | **Open** |
| LLM latency pushes most traffic to fallback | High (observed) | Raise budget or stream; measure engine mix | **Open decision** |
| Users want a verdict and churn | Med | Redirect copy, "compare by factor" | Measure in beta |

**Open questions:** Should the 2.5 s LLM budget rise to ~6 s (better answers, slower)? Is a "compare on factors" scorecard acceptable to legal, or does ranking by one factor still imply advice?
