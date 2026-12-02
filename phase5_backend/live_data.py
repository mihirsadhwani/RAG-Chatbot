"""Live data layer: always prefer the latest published numbers over the stored snapshot.

Source chain for every scheme (first success wins, each step is labelled in the answer):
  1. Groww scheme page  -> embedded ``__NEXT_DATA__`` JSON (NAV, expense ratio, AUM, returns, holdings, ratios).
     A plain HTTPS GET is enough, no headless browser, so it also works inside a serverless function.
  2. AMFI ``NAVAll.txt`` -> official NAV + NAV date (used only if Groww is unreachable).
  3. Stored snapshot     -> ``fund_data.json`` (clearly labelled with its age).

The live result is kept as a *patch* that is layered on top of the stored record, so fields the live
source does not provide (for example the SIP-calculator tables) are never lost.
"""
import copy
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone

import requests

GROWW_TIMEOUT = float(os.environ.get("LIVE_FETCH_TIMEOUT", "6"))
TTL_SECONDS = int(os.environ.get("LIVE_TTL_SECONDS", "300"))
AMFI_TTL_SECONDS = 1800
AMFI_URL = "https://portal.amfiindia.com/spages/NAVAll.txt"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0 Safari/537.36"
)
_NEXT_DATA_RE = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)

_lock = threading.Lock()
_PATCHES: dict[str, dict] = {}      # source_url -> {"ts": float, "patch": dict}
_FAILED: dict[str, float] = {}      # source_url -> time of last failed live attempt
_VERSION = 0
_AMFI: dict = {"ts": 0.0, "rows": {}}
_session = requests.Session()
_session.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "en-IN,en;q=0.9"})


# ----------------------------------------------------------------------------- formatting helpers
def _f(v):
    try:
        return None if v in (None, "", "--") else float(v)
    except (TypeError, ValueError):
        return None


def format_inr(value: float, decimals: int = 2) -> str:
    """Indian digit grouping: 101431.73 -> 1,01,431.73"""
    s = f"{value:.{decimals}f}"
    whole, _, frac = s.partition(".")
    neg = whole.startswith("-")
    whole = whole.lstrip("-")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        whole = ",".join(parts + [tail])
    return ("-" if neg else "") + whole + ("." + frac if frac else "")


def _pct(v, d=1, signed=True):
    x = _f(v)
    if x is None:
        return "--"
    return f"{x:+.{d}f}%" if signed else f"{x:.{d}f}%"


def _nav_date(raw: str | None) -> str | None:
    """'01-Dec-2026' -> "01 Dec '26" (same format the stored snapshot uses)."""
    if not raw:
        return None
    for fmt in ("%d-%b-%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(raw[:11].strip(), fmt).strftime("%d %b '%y")
        except ValueError:
            continue
    return raw


def _iso_date(raw: str | None) -> str | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).strftime("%d %b %Y")
    except ValueError:
        return raw[:10]


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


# ----------------------------------------------------------------------------- Groww parsing
def parse_next_data(html: str) -> dict:
    m = _NEXT_DATA_RE.search(html or "")
    if not m:
        raise ValueError("__NEXT_DATA__ not found (page layout changed or request blocked)")
    page = json.loads(m.group(1))["props"]["pageProps"]["mfServerSideData"]
    if not isinstance(page, dict) or not page.get("nav"):
        raise ValueError("scheme payload has no NAV")
    return page


def build_patch(d: dict) -> dict:
    """Map the Groww scheme payload to the knowledge-base record schema."""
    rs = d.get("return_stats") or {}
    rs = rs[0] if isinstance(rs, list) and rs else (rs if isinstance(rs, dict) else {})
    nav = _f(d.get("nav"))
    patch: dict = {
        "nav": f"₹{nav:,.2f}",
        "nav_raw": nav,
        "nav_date": _nav_date(d.get("nav_date")),
    }

    base_er = _f(d.get("base_expense_ratio"))
    total_er = _f(d.get("expense_ratio"))
    if base_er is not None:
        patch["expense_ratio"] = f"{base_er:.2f}%"          # the figure Groww displays (before GST/statutory)
    aum = _f(d.get("aum"))
    if aum is not None:
        patch["fund_size_aum"] = f"₹{format_inr(aum)} Cr"
    min_sip = _f(d.get("min_sip_investment"))
    if min_sip is not None:
        patch["minimum_sip"] = f"₹{format_inr(min_sip, 0)}"
        patch["investment_requirements"] = {
            "minimum_first_investment": f"₹{format_inr(_f(d.get('min_investment_amount')) or min_sip, 0)}",
            "minimum_sip": f"₹{format_inr(min_sip, 0)}",
            "minimum_additional_investment": (
                f"₹{format_inr(_f(d.get('mini_additional_investment')), 0)}"
                if _f(d.get("mini_additional_investment")) is not None else ""
            ),
        }

    if d.get("category"):
        patch["fund_category"] = d["category"]
    if d.get("sub_category"):
        patch["fund_sub_category"] = d["sub_category"]
    risk = rs.get("risk") or d.get("nfo_risk")
    if risk:
        patch["risk_level"] = risk if "risk" in risk.lower() else f"{risk} Risk"

    mgrs = [m.get("person_name") for m in (d.get("fund_manager_details") or []) if m.get("person_name")]
    if mgrs:
        patch["fund_managers"] = ", ".join(mgrs)
    elif d.get("fund_manager"):
        patch["fund_managers"] = d["fund_manager"]

    # returns (annualised, category average, rank)
    if rs:
        r3 = _f(rs.get("return3y"))
        patch["performance_metrics"] = {
            "three_year_annualised_return": _pct(r3, 2),
            "one_day_return": _pct(rs.get("return1d"), 2),
        }
        patch["annualised_returns"] = {
            "fund_return_3y": _pct(rs.get("return3y")),
            "fund_return_5y": _pct(rs.get("return5y")),
            "fund_return_10y": _pct(rs.get("return10y")),
            "fund_return_all": _pct(rs.get("return_since_created")),
            "category_avg_3y": _pct(rs.get("cat_return3y")),
            "category_avg_5y": _pct(rs.get("cat_return5y")),
            "category_avg_10y": _pct(rs.get("cat_return10y")),
            "category_avg_all": _pct(rs.get("cat_return_since_launch")),
            "rank_3y": str(rs["rank3yr"]) if rs.get("rank3yr") is not None else "--",
            "rank_5y": str(rs["rank5yr"]) if rs.get("rank5yr") is not None else "--",
            "rank_10y": str(rs["rank10yr"]) if rs.get("rank10yr") is not None else "--",
            "rank_all": "--",
        }
        patch["trailing_returns"] = {
            k: _pct(rs.get(f"return{k}"), 2)
            for k in ("1d", "1w", "1m", "3m", "6m", "1y", "3y", "5y", "10y")
        }
        patch["risk_ratios"] = {
            "sharpe_ratio": rs.get("sharpe_ratio"),
            "sortino_ratio": rs.get("sortino_ratio"),
            "alpha": rs.get("alpha"),
            "beta": rs.get("beta"),
            "standard_deviation": rs.get("standard_deviation"),
            "information_ratio": rs.get("information_ratio"),
            "portfolio_turnover": d.get("portfolio_turnover"),
        }

    sip = d.get("sip_return") or {}
    if any(_f(sip.get(f"return{k}")) is not None for k in ("1y", "3y", "5y", "10y")):
        patch["sip_returns_xirr"] = {
            k.upper(): _pct(sip.get(f"return{k}"), 2) for k in ("1y", "3y", "5y", "10y") if _f(sip.get(f"return{k}")) is not None
        }

    # holdings -> holdings table, asset allocation, sector allocation
    raw_h = [h for h in (d.get("holdings") or []) if _f(h.get("corpus_per")) is not None]
    if raw_h:
        raw_h.sort(key=lambda h: _f(h["corpus_per"]), reverse=True)
        patch["holdings"] = [
            {
                "company_name": h.get("company_name"),
                "sector": h.get("sector_name") or "Unspecified",
                "instrument_type": h.get("instrument_name") or h.get("nature_name") or "",
                "allocation_percentage": f"{_f(h['corpus_per']):.2f}%",
            }
            for h in raw_h
        ]
        comp: dict[str, float] = {}
        sectors: dict[str, float] = {}
        debt_sectors: dict[str, float] = {}
        for h in raw_h:
            w = _f(h["corpus_per"])
            nature = (h.get("nature_name") or "").upper()
            comp[nature.lower() or "other"] = comp.get(nature.lower() or "other", 0.0) + w
            sec = h.get("sector_name") or "Unspecified"
            if nature == "EQUITY":
                sectors[sec] = sectors.get(sec, 0.0) + w
            elif nature == "DEBT":
                debt_sectors[sec] = debt_sectors.get(sec, 0.0) + w
        eq_total = comp.get("equity", 0.0)
        patch["portfolio_composition"] = {
            k: f"{v:.2f}%" for k, v in sorted(comp.items(), key=lambda x: -x[1]) if k and abs(v) > 0.004
        }
        if eq_total > 0:   # Groww shows sector weights normalised to the equity portion
            patch["equity_sector_allocation"] = {
                k: f"{v / eq_total * 100:.2f}%"
                for k, v in sorted(sectors.items(), key=lambda x: -x[1])
            }
        debt_total = sum(debt_sectors.values())
        # only meaningful for schemes with a real debt sleeve (hybrid funds); ignore T-bill dust in equity funds
        patch["debt_sector_allocation"] = (
            {k: f"{v / debt_total * 100:.2f}%" for k, v in sorted(debt_sectors.items(), key=lambda x: -x[1])}
            if debt_total >= 1.0 else {}
        )
        patch["holdings_as_of"] = _iso_date(raw_h[0].get("portfolio_date"))

    # charges, tax
    exit_load = d.get("exit_load")
    stamp = d.get("stamp_duty")
    tax = (d.get("category_info") or {}).get("tax_impact")
    if exit_load or stamp or tax:
        patch["exit_load_details"] = {
            "exit_load": exit_load or "",
            "stamp_duty": f"Stamp duty on investment: {stamp}" if stamp else "",
            "tax_implication": f"Tax implication{tax}" if tax else "",
        }

    # identity / scheme facts (AMFI code, ISIN, benchmark ...)
    he = (d.get("historic_fund_expense") or [{}])[0] or {}
    patch["scheme_info"] = {
        "amfi_scheme_code": str(d.get("scheme_code") or d.get("direct_scheme_code") or ""),
        "isin": d.get("isin"),
        "benchmark": d.get("benchmark_name") or d.get("benchmark"),
        "launch_date": d.get("launch_date"),
        "groww_rating": d.get("groww_rating"),
        "total_expense_ratio_incl_gst": f"{total_er:.2f}%" if total_er is not None else None,
        "expense_ratio_as_on": _iso_date(he.get("as_on_date")),
        "lock_in": (d.get("lock_in") or {}),
        "amc_phone": (d.get("amc_info") or {}).get("phone"),
        "amc_email": (d.get("amc_info") or {}).get("email"),
        "registrar": (d.get("rta_details") or {}).get("rta_name"),
    }
    return patch


def apply_patch(base: dict, patch: dict | None) -> dict:
    """Layer a live patch on a stored record without losing fields the live source lacks."""
    if not patch:
        return base
    rec = copy.deepcopy(base)
    for k, v in patch.items():
        if k in ("_meta", "nav_raw"):
            continue
        rec[k] = v
    rec["live"] = patch.get("_meta") or {}
    return rec


# ----------------------------------------------------------------------------- fetching
def fetch_groww_patch(url: str, timeout: float = GROWW_TIMEOUT) -> dict:
    resp = _session.get(url, timeout=timeout)
    resp.raise_for_status()
    data = parse_next_data(resp.text)
    patch = build_patch(data)
    patch["_meta"] = {"source": "groww_live", "fetched_at": now_iso(), "url": url}
    return patch


def _load_amfi(timeout: float = 12.0) -> dict:
    with _lock:
        if _AMFI["rows"] and time.time() - _AMFI["ts"] < AMFI_TTL_SECONDS:
            return _AMFI["rows"]
    resp = _session.get(AMFI_URL, timeout=timeout)
    resp.raise_for_status()
    rows = {}
    for line in resp.text.splitlines():
        parts = line.split(";")
        if len(parts) >= 8 and parts[0].strip().isdigit():
            rows[parts[0].strip()] = (parts[6].strip(), parts[7].strip(), parts[3].strip())
        elif len(parts) == 6 and parts[0].strip().isdigit():
            rows[parts[0].strip()] = (parts[4].strip(), parts[5].strip(), parts[3].strip())
    with _lock:
        _AMFI["ts"], _AMFI["rows"] = time.time(), rows
    return rows


def fetch_amfi_patch(scheme_code: str) -> dict:
    row = _load_amfi().get(str(scheme_code))
    nav = _f(row[0]) if row else None
    if not nav:
        raise ValueError(f"scheme {scheme_code} not in AMFI feed")
    return {
        "nav": f"₹{nav:,.2f}",
        "nav_raw": nav,
        "nav_date": _nav_date(row[1]),
        "_meta": {"source": "amfi_nav_only", "fetched_at": now_iso(), "url": AMFI_URL},
    }


def refresh_one(url: str, scheme_code: str | None = None) -> dict | None:
    """Fetch the freshest patch for a scheme. Returns None if every live source failed."""
    try:
        patch = fetch_groww_patch(url)
    except Exception as e:  # network block, layout change, timeout
        print(f"[live_data] Groww failed for {url}: {e}")
        patch = None
        if scheme_code:
            try:
                patch = fetch_amfi_patch(scheme_code)
            except Exception as e2:
                print(f"[live_data] AMFI fallback failed for {scheme_code}: {e2}")
    global _VERSION
    with _lock:
        if patch:
            _PATCHES[url] = {"ts": time.time(), "patch": patch}
            _FAILED.pop(url, None)
            _VERSION += 1
        else:
            _FAILED[url] = time.time()
    return patch


def refresh_many(targets: list[tuple[str, str | None]], ttl: int = TTL_SECONDS, deadline: float = 8.0) -> dict:
    """Refresh stale schemes in parallel within ``deadline`` seconds. Returns a small report."""
    now = time.time()
    stale = []
    for url, code in targets:
        with _lock:
            cached = _PATCHES.get(url)
            failed_at = _FAILED.get(url, 0)
        if cached and now - cached["ts"] < ttl:
            continue
        if now - failed_at < 60 and not cached:   # do not hammer a source that just failed
            continue
        stale.append((url, code))
    report = {"requested": len(targets), "refreshed": 0, "failed": 0, "cached": len(targets) - len(stale)}
    if not stale:
        return report
    pool = ThreadPoolExecutor(max_workers=min(13, len(stale)))
    futures = [pool.submit(refresh_one, u, c) for u, c in stale]
    done, not_done = wait(futures, timeout=deadline)
    pool.shutdown(wait=False, cancel_futures=True)
    for f in done:
        report["refreshed" if f.result() else "failed"] += 1
    report["failed"] += len(not_done)
    return report


def get_patch(url: str) -> dict | None:
    with _lock:
        c = _PATCHES.get(url)
        return c["patch"] if c else None


def version() -> int:
    return _VERSION


def freshness_label(rec: dict) -> str:
    """Human label describing how fresh a record's numbers are (used in prompts and answers)."""
    live = rec.get("live") or {}
    src = live.get("source")
    stamp = live.get("fetched_at")
    when = ""
    if stamp:
        try:
            ist = datetime.fromisoformat(stamp).astimezone(timezone(timedelta(hours=5, minutes=30)))
            when = ist.strftime("%d %b %Y %H:%M IST")
        except ValueError:
            when = stamp
    if src == "groww_live":
        return f"LIVE from Groww, fetched {when}"
    if src == "amfi_nav_only":
        return f"NAV LIVE from AMFI (official), fetched {when}; other fields from stored snapshot"
    snap = (rec.get("snapshot_meta") or {}).get("fetched_at")
    suffix = f" taken {snap[:10]}" if snap else ""
    return f"STORED SNAPSHOT{suffix} (live refresh unavailable right now)"
