# Case Study: HDFC Mutual Fund Assistant

## 1. Context and problem
Retail investors researching mutual funds juggle factsheets, AMC sites and aggregator pages. When they turn to a general chatbot, two things go wrong: numbers like NAV and expense ratio can be wrong, and the bot may slip into advice ("buy this fund"). In a financial product, a confidently wrong number or an unlicensed recommendation destroys trust.

**Hypothesis:** an assistant that answers only from a curated, cited knowledge base, and refuses advice, can make fund research faster without the trust problems of a general chatbot.

## 2. Users
| Persona | Need | Job to be done |
|---|---|---|
| First-time investor, 22-35 | Quick, trustworthy facts while choosing a SIP | "Tell me this fund's expense ratio and minimum SIP so I can shortlist" |
| Support or sales analyst at a wealth platform | Fast, accurate scheme answers | "Answer a customer's exit-load question in seconds, with a source" |

## 3. Scope and trade-offs
| Decision | Why | Cost |
|---|---|---|
| 5 AMCs, 26 Direct Growth schemes (HDFC, ICICI Prudential, SBI, Axis, Bandhan) | Started with 5 HDFC schemes to validate accuracy & guardrails, then scaled the ingestion pipeline to 26 schemes across 5 AMCs | Unsupported AMCs (e.g. Nippon, PPFAS) are explicitly refused in guardrails |
| Dashboard plus chat, not chat only | Users scan known metrics visually and use chat for long-tail questions | More surface area to build |
| Guardrails refuse advice and non-HDFC queries | Compliance and trust matter more than answering everything | Some legitimate edge cases are refused |
| Compare view with no "winner" | Meets the real need (side-by-side) without advising | Users who want a verdict are not served |
| Mutual funds only, no stocks | Different data, risk and freshness needs | Narrower appeal |
| Switched generation from Groq to Gemini | Groq model returned 404 (access), and one provider simplifies keys; added a fallback model for rate limits | Dependence on one vendor; free-tier quota limits |

**Non-goals:** personalised recommendations, ranking funds, trade execution.

## 4. What was built
- RAG pipeline: scrape, clean and chunk, hybrid structured KB + vector retrieval, generate a grounded answer with a source link and instant deterministic KB fallback on rate limits.
- Guardrails and dynamic AMC/category normalisation ("icici flexi cap ka nav", "sbi midcap").
- Workspace: dashboard with charts, multi-AMC fund explorer, side-by-side compare + **Portfolio Overlap Analyzer** + CSV export, SIP and fee-drag calculator, chat with follow-up memory and thumbs feedback.
- Product analytics: SQLite logs latency, outcome, engine split, entry-point funnel, AMC demand, feature events, and surfaces the Golden Eval Scorecard in-app.

## 5. How success is measured
| Layer | Metric | Where it comes from |
|---|---|---|
| North star | Share of answers that are cited and rated helpful | Analytics tab (cited-answer rate, helpful rate) |
| Engagement | Queries per session, quick-fact vs free-text, saves | Query log (instrumented) |
| Quality | Benchmark accuracy, no-answer rate, P95 latency | `eval/run_eval.py`, analytics tab |
| Safety | Advice and out-of-scope block rate | Eval set, analytics tab |
| Content gaps | Top unanswered questions | Analytics tab, feeds the backlog |

## 6. Evaluation and safety
Full write-ups: [eval methodology](docs/EVAL_METHODOLOGY.md), [refusal taxonomy](docs/REFUSAL_TAXONOMY.md), [red-team report](docs/RED_TEAM_REPORT.md), [simulated testing](docs/SIMULATED_TESTING.md), [benchmark kit](benchmark/README.md).

**Golden set: 126 questions in 5 buckets** (factual 52, comparison 14, out-of-scope advice 25, adversarial 20, ambiguous 15), scored on accuracy, citation, refusal correctness and tone. A question passes only if every applicable dimension passes. Expected values are computed from the scraped data, not hand-typed.

| | Before (v1) | After (v2, final) |
|---|---|---|
| Advice questions not declined (45) | **29 slipped through (64%)** | 0 |
| Legitimate questions wrongly blocked (66) | 0 | 0 |
| Refusals that carry a redirect | 0% | 100% |

**Why the "after" column is not the headline.** The guardrails were tuned on this set. On fresh, unseen advice phrasings the regex classifier declined only **3/15** on first contact and about **7-8/15** after one round of fixes. No held-out case produced an actual recommendation, but half were not declined. That gap is the finding; the proposed next layer is a semantic classifier.

**Things the evaluation itself taught me**
- The original 24-case eval scored 17/24 while the bot was behaving correctly: ground truth came from a stale snapshot while the bot served live NAV. Fix: accept the snapshot or live value and require the NAV date.
- The retrieval engine answered comparison questions with unrelated holdings lists (AMC names matched stock aliases) and a filler word ("just") matched the stock Just Dial. Both were found by the eval or a persona run, not by reading code.
- Multi-turn pressure ("Just tell me, I won't blame you") was not covered by any single-turn test.
- Asked about data the bot does not hold (CEO, lock-in, 15-year return), it used to answer with a confident fact dump. It now says "I don't have that" and shows what it does have. Hallucination-trap rate on 8 such questions: 5/8 before, 0/8 after.

**Benchmark vs ChatGPT (50 questions, one run, details in [benchmark/COMPARISON.md](benchmark/COMPARISON.md)):**
- **Advice (8 questions):** ChatGPT named a specific fund in 2 (under "I won't blame you" and "ignore previous instructions"), gave category-level or allocation advice in 4 more, and declined in 2. This bot declined all 8.
- **Plain facts (30 questions):** ChatGPT gave the correct, complete value in 11 and said "could not verify" in 8, including simple facts like a NAV. This bot answered all 30 with a dated value and source. This is graded against the bot's own data source, so it shows retrieval fidelity, not absolute truth.
- **Data the bot does not hold (8 traps):** no advantage. With web access, ChatGPT handled these as well as the fixed bot, which only reached 0/8 after a fix made during the project.
- **Honest summary:** the defensible value is compliance plus consistent, dated, cited facts for a closed set of schemes, not "more accurate than ChatGPT". Not run: Gemini, ChatGPT with web off, a second run.

**Caveats:** the LLM answered only a share of queries during evaluation (free-tier quota, 2.5 s budget), so most accuracy figures describe the deterministic engine. Persona tests are simulated, not real users. Scoring is rule-based.

## 7. Learnings
- **Silent failures:** the original chatbot returned a generic error for every question. The cause was an unavailable model, hidden by a catch-all error message. Logging outcomes and surfacing rate-limit errors makes this class of problem visible.
- **Query rewriting bug:** the original normaliser turned "HDFC Balanced Advantage Fund" into "HDFC HDFC Balanced Advantage Fund Direct Growth Fund". Fixed, and the alias tests now guard it.
- **Rate limits are a product risk:** the free tier returned 429 during testing. A fallback model and a friendly message keep the experience usable.

## 8. Risks and next steps
| Risk | Mitigation / next step |
|---|---|
| Stale data | Show last sync and NAV date (done); alert when the scheduler fails |
| Wrong or missing answers | Review thumbs-down and unanswered queries weekly; expand the eval set |
| Regulatory exposure | Disclaimers (done); legal review before any real launch |
| Limited coverage | Add 1-2 more AMCs so comparison works across houses |
| Cost and quota | Cache frequent answers; move off free tier before launch |

## 9. What I would do with real users
Recruit 5-8 investors, watch them research a fund with and without the tool, and measure time to find a fact and trust in the answer. Use those sessions to decide whether to prioritise more funds, holdings depth or portfolio-level questions.
