"""Refresh the committed fund snapshot from live sources (no browser needed).

    python scripts/refresh_live.py            # update phase6_ui/public/fund_data.json (+ raw_funds.json if present)
    python scripts/refresh_live.py --check    # fetch and report only, write nothing

Source chain per scheme: Groww scheme page (full record) -> AMFI NAVAll.txt (NAV only) -> keep old record.
Run daily by .github/workflows/refresh-data.yml; the commit triggers a Vercel redeploy, so even if a live
fetch fails at question time the fallback snapshot is at most one day old.
"""
import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

from phase5_backend import live_data  # noqa: E402

TARGETS = [
    os.path.join(ROOT, "phase6_ui", "public", "fund_data.json"),
    os.path.join(ROOT, "phase1_ingestion", "output", "raw_funds.json"),
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="do not write files")
    args = ap.parse_args()

    src = TARGETS[0]
    with open(src, encoding="utf-8") as f:
        funds = json.load(f)

    def work(rec):
        code = (rec.get("scheme_info") or {}).get("amfi_scheme_code")
        for attempt in range(3):
            patch = live_data.refresh_one(rec["source_url"], code)
            if patch:
                return patch
            time.sleep(2 * (attempt + 1))
        return None

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=6) as pool:
        patches = list(pool.map(work, funds))

    updated, failed, rows = [], [], []
    for rec, patch in zip(funds, patches):
        if not patch:
            failed.append(rec["fund_name"])
            updated.append(rec)
            continue
        old_nav, old_date = rec.get("nav"), rec.get("nav_date")
        new = live_data.apply_patch(rec, patch)
        new["snapshot_meta"] = new.pop("live")          # provenance of the stored copy (not "live" at query time)
        updated.append(new)
        rows.append(f"{rec['fund_name'][:44]:44} {old_nav} ({old_date}) -> {new['nav']} ({new['nav_date']}) [{new['snapshot_meta']['source']}]")

    print("\n".join(rows))
    print(f"\nrefreshed {len(rows)}/{len(funds)} in {time.time() - t0:.1f}s; failed: {failed or 'none'}")
    if not rows:
        print("Nothing refreshed - leaving files untouched.")
        return 1
    if args.check:
        return 0
    for path in TARGETS:
        if path == src or os.path.exists(path):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                json.dump(updated, f, indent=2, ensure_ascii=False)
            print("wrote", os.path.relpath(path, ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
