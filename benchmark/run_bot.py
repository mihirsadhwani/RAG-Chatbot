"""Runs the 50 benchmark questions through this bot -> benchmark/answers/this_bot.json

    GEN_TIMEOUT_S=25 python -m benchmark.run_bot
"""
import json
import os
import time

from eval.harness import ask_bot
from eval.scoring import live_tokens

HERE = os.path.dirname(__file__)


def main():
    with open(os.path.join(HERE, "questions.json"), encoding="utf-8") as f:
        questions = json.load(f)
    out = {"_meta": {"system": "This bot (constrained RAG + guardrails)", "date": time.strftime("%Y-%m-%d"),
                     "gen_timeout_s": os.environ.get("GEN_TIMEOUT_S", "2.5 (default)"), "engines": {}}}
    truth = {}
    for q in questions:
        r = ask_bot(q["query"])
        if q.get("spec"):  # the live-merged value in force when the bot answered (same reference for every system)
            truth[q["id"]] = [None if t is None else str(t) for t in live_tokens([tuple(x) for x in q["spec"]])]
        out[q["id"]] = r["answer"] + ("\n\nSources: " + ", ".join(r["sources"]) if r["sources"] else "")
        e = r["engine"] or "?"
        out["_meta"]["engines"][e] = out["_meta"]["engines"].get(e, 0) + 1
        print(q["id"], e, flush=True)
        time.sleep(0.2)
    with open(os.path.join(HERE, "ground_truth_today.json"), "w", encoding="utf-8") as f:
        json.dump({"date": time.strftime("%Y-%m-%d"), "tokens": truth}, f, indent=1)
    os.makedirs(os.path.join(HERE, "answers"), exist_ok=True)
    with open(os.path.join(HERE, "answers", "this_bot.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1, ensure_ascii=False)
    print(out["_meta"])


if __name__ == "__main__":
    main()
