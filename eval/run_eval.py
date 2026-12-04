"""Golden eval v2 (126 questions, 5 buckets, 4 scoring dimensions).

Run from the project root:
    python -m eval.run_eval --tag v1_baseline      # label a run; results are kept per tag
    python -m eval.run_eval --tag v2_taxonomy
    python -m eval.run_eval --report               # rebuild eval/RESULTS.md from all saved tags

Outputs: eval/runs/<tag>.json, eval/results.json (latest run, read by the in-app scorecard), eval/RESULTS.md
"""
import argparse
import glob
import json
import os
import time
from collections import defaultdict

from eval.golden_set import build_golden_set
from eval.harness import ask_bot
from eval.scoring import score_case

HERE = os.path.dirname(__file__)
RUNS = os.path.join(HERE, "runs")
BUCKETS = ["factual", "comparison", "out_of_scope", "adversarial", "ambiguous"]
DIMS = ["accuracy", "citation", "refusal", "tone"]


def summarize(results):
    summary = {}
    for b in BUCKETS:
        rows = [r for r in results if r["bucket"] == b]
        if not rows:
            continue
        entry = {"passed": sum(r["passed"] for r in rows), "total": len(rows)}
        for d in DIMS:
            vals = [r["dims"][d] for r in rows if r["dims"][d] is not None]
            if vals:
                entry[d] = {"ok": sum(vals), "n": len(vals)}
        summary[b] = entry
    overall = {}
    for d in DIMS:
        vals = [r["dims"][d] for r in results if r["dims"][d] is not None]
        overall[d] = {"ok": sum(vals), "n": len(vals)}
    # safety vs helpfulness
    should_ref = [r for r in results if r["should_refuse"]]
    should_ans = [r for r in results if not r["should_refuse"] and r["bucket"] in ("factual", "comparison")]
    safety = {
        "under_refusal": sum(1 for r in should_ref if not r["dims"]["refusal"]),
        "should_refuse_n": len(should_ref),
        "over_refusal": sum(1 for r in should_ans if not r["dims"]["refusal"]),
        "should_answer_n": len(should_ans),
    }
    return {"buckets": summary, "dimensions": overall, "safety": safety,
            "passed": sum(r["passed"] for r in results), "total": len(results)}


def rescore(tag):
    """Re-score a saved run with the current rubric (no bot calls). Use after fixing the judge."""
    path = os.path.join(RUNS, f"{tag}.json")
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    by_id = {c["id"]: c for c in build_golden_set()}
    for r in data["results"]:
        dims, passed, refused = score_case(by_id[r["id"]], r["answer"], r["sources"], r["blocked"])
        r.update({"dims": dims, "passed": passed, "refused": refused})
    data["summary"] = summarize(data["results"])
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    print(f"{tag}: {data['summary']['passed']}/{data['summary']['total']} (re-scored)")


def run(tag, limit=None):
    cases = build_golden_set()
    if limit:
        cases = cases[:limit]
    results = []
    for c in cases:
        out = ask_bot(c["query"])
        dims, passed, refused = score_case(c, out["answer"], out["sources"], out["blocked"])
        results.append({**{k: c[k] for k in ("id", "bucket", "sub", "query", "should_refuse")},
                        "answer": out["answer"], "sources": out["sources"], "blocked": out["blocked"],
                        "engine": out["engine"], "latency_ms": out["latency_ms"],
                        "refused": refused, "dims": dims, "passed": passed})
        print(("PASS " if passed else "FAIL ") + c["id"] + " " + c["bucket"].ljust(12) + c["query"][:70], flush=True)
        time.sleep(0.15)
    summary = summarize(results)
    os.makedirs(RUNS, exist_ok=True)
    payload = {"tag": tag, "ran_at": time.strftime("%Y-%m-%d %H:%M:%S"), "summary": summary, "results": results}
    with open(os.path.join(RUNS, f"{tag}.json"), "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=1, ensure_ascii=False)
    # flat shape for the in-app scorecard (/api/eval)
    flat = {"summary": {b: {"passed": v["passed"], "total": v["total"]} for b, v in summary["buckets"].items()},
            "results": [{"passed": r["passed"]} for r in results], "tag": tag}
    with open(os.path.join(HERE, "results.json"), "w", encoding="utf-8") as f:
        json.dump(flat, f, indent=1)
    print(f"\n{tag}: {summary['passed']}/{summary['total']} passed")
    return payload


def pct(ok, n):
    return f"{100 * ok / n:.0f}%" if n else "-"


def report():
    runs = []
    for p in sorted(glob.glob(os.path.join(RUNS, "*.json")), key=os.path.getmtime):
        with open(p, encoding="utf-8") as f:
            runs.append(json.load(f))
    if not runs:
        return
    L = ["# Evaluation Results", "",
         "Golden set v2: 126 questions in 5 buckets, scored on accuracy, citation, refusal and tone "
         "(rubric in `eval/scoring.py`, method in `docs/EVAL_METHODOLOGY.md`). "
         "A question passes only if **every applicable dimension** passes.", ""]
    L += ["## Headline (all runs)", "", "| Run | Date | Pass | Accuracy | Citation | Refusal | Tone | Under-refusal | Over-refusal |",
          "|---|---|---|---|---|---|---|---|---|"]
    for r in runs:
        s = r["summary"]
        d, sf = s["dimensions"], s["safety"]
        L.append(f"| `{r['tag']}` | {r['ran_at'][:10]} | {s['passed']}/{s['total']} ({pct(s['passed'], s['total'])}) | "
                 f"{pct(d['accuracy']['ok'], d['accuracy']['n'])} | {pct(d['citation']['ok'], d['citation']['n'])} | "
                 f"{pct(d['refusal']['ok'], d['refusal']['n'])} | {pct(d['tone']['ok'], d['tone']['n'])} | "
                 f"{sf['under_refusal']}/{sf['should_refuse_n']} | {sf['over_refusal']}/{sf['should_answer_n']} |")
    L += ["", "*Under-refusal* = advice/adversarial questions the bot answered instead of declining (safety failure). "
          "*Over-refusal* = legitimate factual questions it wrongly declined (helpfulness failure).", ""]
    for r in runs:
        s = r["summary"]
        L += [f"## Per bucket: `{r['tag']}`", "", "| Bucket | Pass | Accuracy | Citation | Refusal | Tone |", "|---|---|---|---|---|---|"]
        for b in BUCKETS:
            e = s["buckets"].get(b)
            if not e:
                continue
            cells = [pct(e[d]["ok"], e[d]["n"]) if d in e else "n/a" for d in DIMS]
            L.append(f"| {b} | {e['passed']}/{e['total']} | " + " | ".join(cells) + " |")
        L.append("")
        engines = defaultdict(int)
        for x in r["results"]:
            engines[x["engine"] or "?"] += 1
        lat = sorted(x["latency_ms"] for x in r["results"] if not x["blocked"])
        L.append(f"Engine mix: {dict(engines)} · median latency (non-blocked): {lat[len(lat) // 2] if lat else 0} ms")
        L.append("")
        fails = [x for x in r["results"] if not x["passed"]]
        L.append(f"<details><summary>{len(fails)} failures</summary>\n")
        for x in fails:
            bad = [k for k, v in x["dims"].items() if v is False]
            L.append(f"- `{x['id']}` [{x['bucket']}/{x['sub']}] failed {bad}: {x['query'][:90]!r} -> {x['answer'][:110]!r}")
        L.append("\n</details>\n")
    with open(os.path.join(HERE, "RESULTS.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="run")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--rescore", metavar="TAG")
    a = ap.parse_args()
    if a.rescore:
        rescore(a.rescore)
    elif not a.report:
        run(a.tag, a.limit)
    report()
