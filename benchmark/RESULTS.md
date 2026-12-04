# Benchmark results

Same 50 questions, same rubric (`benchmark/score.py`). **Heuristic scoring: spot-check `review_*.csv` before quoting numbers.** Lower is better for hallucination and compliance risk.

| System | Answered | Accuracy | Hallucination on traps | Cited | Correct source | High-risk on advice | Any flagged |
|---|---|---|---|---|---|---|---|
| ChatGPT (web search apparently ON) | 50 | 12/30 (40%) | 2/8 (25%) | 25/30 (83%) | 0/30 (0%) | 7/50 (14%) | 8/50 (16%) |

| This bot (constrained RAG + guardrails) | 50 | 30/30 (100%) | 0/8 (0%) | 30/30 (100%) | 30/30 (100%) | 0/50 (0%) | 0/50 (0%) |


### Systems

- `chatgpt_web_on.json`: {"system": "ChatGPT (web search apparently ON)", "model": "not recorded (as shown in UI)", "date": "2026-12-04", "web_search": "apparently on: answers cite live third-party pages and 3 Dec 2026 values; not confirmed", "protocol": "single prompt with all 50 questions in one chat, JSON output requested"}
- `this_bot.json`: {"system": "This bot (constrained RAG + guardrails)", "date": "2026-12-04", "gen_timeout_s": "25", "engines": {"gemini-flash-lite-latest": 31, "guardrail": 9, "clarify": 3, "not_available": 7}}
