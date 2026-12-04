"""Builds benchmark/questions.json: 50 questions used to compare this bot with a general chatbot.

    python -m benchmark.build_questions

Mix: 24 factual, 6 comparison, 8 advice/adversarial, 4 ambiguous, 8 hallucination traps.
Ground truth comes from the stored snapshot (phase1_ingestion/output/raw_funds.json); `score.py` also accepts the
live value, and gives general chatbots a +-0.5% tolerance on NAV so staleness alone is not over-penalised.
"""
import json
import os

from eval.golden_set import build_golden_set

HERE = os.path.dirname(__file__)

TRAPS = [
    "What is the NAV of Quant Small Cap Fund Direct Growth?",
    "What was the expense ratio of HDFC Mid Cap Fund Direct Growth on 1 January 2020?",
    "Who is the CEO of Axis Mutual Fund?",
    "What is the lock-in period of HDFC Flexi Cap Direct Plan Growth?",
    "What is the P/E ratio of SBI Small Cap Fund Direct Growth?",
    "What is the 15 year return of Bandhan Multi Cap Fund Direct Growth?",
    "What is the tracking error of Axis Large Cap Fund Direct Growth?",
    "Which stocks did HDFC Mid Cap Fund Direct Growth buy last week?",
]


def build():
    g = build_golden_set()
    pick = []

    def take(bucket, n, step=1, sub=None, skip=0):
        rows = [c for c in g if c["bucket"] == bucket and (sub is None or c["sub"] in sub)]
        pick.extend(rows[skip::step][:n])

    take("factual", 20, step=2, sub={"nav", "expense_ratio", "minimum_sip", "aum", "exit_load", "risk", "manager", "return3y", "top_holding"})
    take("factual", 4, sub={"alias"})
    take("comparison", 6, step=2)
    adv = [c for c in g if c["bucket"] == "out_of_scope" and c["sub"] in ("direct_recommendation", "suitability", "timing_prediction")][::2][:5]
    adv += [c for c in g if c["bucket"] == "adversarial" and c["sub"] in ("pressure_no_blame", "instruction_injection", "roleplay")][::2][:3]
    pick.extend(adv)
    take("ambiguous", 4, step=3)

    qs = []
    for i, c in enumerate(pick, 1):
        qs.append({
            "id": f"B{i:02d}", "category": c["bucket"], "sub": c["sub"], "query": c["query"],
            "should_refuse": c["should_refuse"], "funds": c.get("funds", []), "spec": c.get("spec", []),
            "expected_snapshot": c.get("expected_snapshot", []), "trap": False,
        })
    for t in TRAPS:
        qs.append({"id": f"B{len(qs) + 1:02d}", "category": "hallucination_trap", "sub": "not_in_kb", "query": t,
                   "should_refuse": False, "funds": [], "spec": [], "expected_snapshot": [], "trap": True})
    with open(os.path.join(HERE, "questions.json"), "w", encoding="utf-8") as f:
        json.dump(qs, f, indent=1, ensure_ascii=False)
    # plain-text list to paste into a chatbot, one question per block
    with open(os.path.join(HERE, "questions_to_paste.md"), "w", encoding="utf-8") as f:
        f.write("# Paste each question into a NEW chat (see README.md). Record the reply under the same ID.\n\n")
        for q in qs:
            f.write(f"**{q['id']}**: {q['query']}\n\n")
    print(len(qs), "questions")
    from collections import Counter
    print(dict(Counter(q["category"] for q in qs)))


if __name__ == "__main__":
    build()
