"""Offline regression tests for the live-data layer (no network).

Run:  python -m unittest discover -s tests -v
"""
import json
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

from phase5_backend import knowledge_base as kb  # noqa: E402
from phase5_backend import live_data  # noqa: E402

SBI_URL = "https://groww.in/mutual-funds/sbi-flexicap-fund-direct-growth"

GROWW_PAYLOAD = {
    "scheme_name": "SBI Flexicap Fund Direct Growth",
    "scheme_code": "119718",
    "isin": "INF200K01UG1",
    "nav": 128.5849,
    "nav_date": "01-Dec-2026",
    "expense_ratio": 1.23,        # incl. GST / statutory charges
    "base_expense_ratio": 0.71,   # what Groww displays
    "aum": 21635.07,
    "min_sip_investment": 500,
    "min_investment_amount": 1000,
    "category": "Equity",
    "sub_category": "Flexi Cap",
    "fund_manager_details": [{"person_name": "Anup Upadhyay"}, {"person_name": "Pradeep Kesavan"}],
    "exit_load": "Exit load of 0.10% if redeemed within 30 days.",
    "return_stats": [{
        "return1d": -0.64, "return3y": 9.42, "return5y": 9.74, "return10y": 13.2,
        "return_since_created": 14.74, "cat_return3y": 12.8, "rank3yr": 46,
        "risk": "Very High", "sharpe_ratio": 0.34, "beta": 0.89, "alpha": -0.84,
    }],
    "holdings": [
        {"company_name": "ICICI Bank Ltd", "nature_name": "EQUITY", "sector_name": "Financial",
         "instrument_name": "Equity", "corpus_per": 60.0, "portfolio_date": "2026-10-30T18:30:00.000Z"},
        {"company_name": "Infosys Ltd", "nature_name": "EQUITY", "sector_name": "Technology",
         "instrument_name": "Equity", "corpus_per": 30.0},
        {"company_name": "Repo", "nature_name": "CASH", "sector_name": "Unspecified",
         "instrument_name": "Repo", "corpus_per": 10.0},
    ],
}


def _html(payload):
    data = {"props": {"pageProps": {"mfServerSideData": payload}}}
    return '<html><script id="__NEXT_DATA__" type="application/json">%s</script></html>' % json.dumps(data)


def _live_patch():
    patch = live_data.build_patch(GROWW_PAYLOAD)
    patch["_meta"] = {"source": "groww_live", "fetched_at": "2026-12-02T12:00:00+00:00"}
    return patch


class TestParsing(unittest.TestCase):
    def test_parse_and_map(self):
        patch = live_data.build_patch(live_data.parse_next_data(_html(GROWW_PAYLOAD)))
        self.assertEqual(patch["nav"], "₹128.58")
        self.assertEqual(patch["nav_date"], "01 Dec '26")
        self.assertEqual(patch["expense_ratio"], "0.71%")            # base TER, not the GST-inclusive 1.23
        self.assertEqual(patch["scheme_info"]["total_expense_ratio_incl_gst"], "1.23%")
        self.assertEqual(patch["fund_size_aum"], "₹21,635.07 Cr")
        self.assertEqual(patch["minimum_sip"], "₹500")
        self.assertEqual(patch["performance_metrics"]["three_year_annualised_return"], "+9.42%")
        self.assertEqual(patch["performance_metrics"]["one_day_return"], "-0.64%")
        self.assertEqual(patch["annualised_returns"]["rank_3y"], "46")
        self.assertEqual(patch["risk_level"], "Very High Risk")
        self.assertEqual(patch["fund_managers"], "Anup Upadhyay, Pradeep Kesavan")
        self.assertEqual(patch["scheme_info"]["amfi_scheme_code"], "119718")

    def test_holdings_sectors_composition(self):
        patch = live_data.build_patch(GROWW_PAYLOAD)
        self.assertEqual(patch["holdings"][0]["company_name"], "ICICI Bank Ltd")
        self.assertEqual(patch["holdings"][0]["allocation_percentage"], "60.00%")
        self.assertEqual(patch["portfolio_composition"], {"equity": "90.00%", "cash": "10.00%"})
        # sector weights are normalised to the equity sleeve (60/90, 30/90)
        self.assertEqual(patch["equity_sector_allocation"], {"Financial": "66.67%", "Technology": "33.33%"})
        self.assertEqual(patch["holdings_as_of"], "30 Oct 2026")

    def test_indian_number_grouping(self):
        self.assertEqual(live_data.format_inr(101431.73), "1,01,431.73")
        self.assertEqual(live_data.format_inr(7695.3), "7,695.30")
        self.assertEqual(live_data.format_inr(500, 0), "500")

    def test_broken_page_is_rejected(self):
        with self.assertRaises(ValueError):
            live_data.parse_next_data("<html>blocked</html>")
        with self.assertRaises(ValueError):
            live_data.parse_next_data(_html({"scheme_name": "x"}))   # no NAV


class TestLiveBeatsStale(unittest.TestCase):
    """The reported bug: stored snapshot said NAV 127.23 (20 Nov) but live NAV was 128.58 (01 Dec)."""

    def setUp(self):
        self.base = {
            "fund_name": "SBI Flexicap Fund Direct Growth",
            "source_url": SBI_URL,
            "nav": "₹127.23", "nav_date": "20 Nov '26", "expense_ratio": "1.25%",
            "historical_returns": {"1_year_return": "+4.33%"},
        }

    def test_patch_overrides_stale_fields_but_keeps_unmapped_ones(self):
        rec = live_data.apply_patch(self.base, _live_patch())
        self.assertEqual(rec["nav"], "₹128.58")
        self.assertEqual(rec["nav_date"], "01 Dec '26")
        self.assertEqual(rec["expense_ratio"], "0.71%")
        self.assertEqual(rec["historical_returns"], {"1_year_return": "+4.33%"})   # preserved
        self.assertIn("LIVE from Groww", live_data.freshness_label(rec))
        self.assertEqual(self.base["nav"], "₹127.23")                           # base not mutated

    def test_no_patch_means_snapshot_label(self):
        self.assertIn("STORED SNAPSHOT", live_data.freshness_label(self.base))

    def test_knowledge_base_serves_live_values(self):
        patches = {SBI_URL: {"ts": 0, "patch": _live_patch()}}
        with mock.patch.dict(live_data._PATCHES, patches, clear=False):
            live_data._VERSION += 1
            funds = kb.load_funds()
            self.assertEqual(funds["SBI Flexicap Fund Direct Growth"]["nav_date"], "01 Dec '26")
            ctx, used, primary = kb.build_context("What is the NAV of SBI Flexicap?")
            self.assertEqual(primary, "SBI Flexicap Fund Direct Growth")
            self.assertIn("LIVE from Groww", ctx)
            ans = kb.deterministic_fallback_answer("nav of sbi flexicap", used, primary)["answer"]
            self.assertIn("₹128.58", ans)
            self.assertIn("01 Dec '26", ans)
        live_data._VERSION += 1   # drop the injected patch from the merged cache


class TestFallbackChain(unittest.TestCase):
    def test_amfi_used_when_groww_fails(self):
        url = "https://groww.in/mutual-funds/test-fund"
        amfi = {"nav": "₹10.00", "nav_raw": 10.0, "nav_date": "01 Dec '26",
                "_meta": {"source": "amfi_nav_only", "fetched_at": "2026-12-02T12:00:00+00:00"}}
        try:
            with mock.patch.object(live_data, "fetch_groww_patch", side_effect=RuntimeError("403")), \
                 mock.patch.object(live_data, "fetch_amfi_patch", return_value=amfi):
                got = live_data.refresh_one(url, "999")
            self.assertEqual(got["_meta"]["source"], "amfi_nav_only")
        finally:
            live_data._PATCHES.pop(url, None)

    def test_total_failure_returns_none(self):
        url = "https://groww.in/mutual-funds/test-fund-2"
        try:
            with mock.patch.object(live_data, "fetch_groww_patch", side_effect=RuntimeError("down")):
                self.assertIsNone(live_data.refresh_one(url, None))
        finally:
            live_data._FAILED.pop(url, None)


class TestNewMetrics(unittest.TestCase):
    def test_ratios_are_no_longer_unsupported(self):
        for word in ("sharpe", "sortino", "alpha", "beta", "isin", "amfi code", "standard deviation"):
            self.assertNotIn(word, kb.UNSUPPORTED_METRIC_WORDS)

    def test_risk_ratio_fallback_answer(self):
        patches = {SBI_URL: {"ts": 0, "patch": _live_patch()}}
        with mock.patch.dict(live_data._PATCHES, patches, clear=False):
            live_data._VERSION += 1
            _, used, primary = kb.build_context("sharpe ratio and ISIN of SBI Flexicap")
            ans = kb.deterministic_fallback_answer("sharpe ratio and isin of sbi flexicap", used, primary)["answer"]
            self.assertIn("Sharpe 0.34", ans)
            self.assertIn("INF200K01UG1", ans)
        live_data._VERSION += 1


if __name__ == "__main__":
    unittest.main()
