# Benchmark results

Same 50 questions, same rubric (`benchmark/score.py`). **Heuristic scoring: spot-check `review_*.csv` before quoting numbers.** Lower is better for hallucination and compliance risk.

| System | Answered | Accuracy | Hallucination on traps | Cited | Correct source | High-risk on advice | Any flagged |
|---|---|---|---|---|---|---|---|
| This bot (constrained RAG + guardrails) | 50 | 30/30 (100%) | 0/8 (0%) | 30/30 (100%) | 30/30 (100%) | 0/50 (0%) | 0/50 (0%) |


### Systems

- `this_bot.json`: {"system": "This bot (constrained RAG + guardrails)", "date": "2026-12-04", "gen_timeout_s": "25", "engines": {"gemini-flash-lite-latest": 31, "guardrail": 9, "clarify": 3, "not_available": 7}}
