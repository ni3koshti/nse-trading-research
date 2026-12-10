"""Tests for annual equity-return reconciliation and report semantics."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

NSE_DIR = Path(__file__).resolve().parents[1] / "nse-trader"
if str(NSE_DIR) not in sys.path:
    sys.path.insert(0, str(NSE_DIR))

from backtest.annual_reconciliation import (
    annual_rows_from_equity,
    audit_walk_forward_results,
    corrected_attribution_frame,
)


class AnnualReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.equity = pd.DataFrame({
            "date": ["2021-12-06", "2021-12-31", "2022-12-30", "2023-12-29",
                     "2024-12-31", "2025-12-31", "2026-12-04"],
            "equity": [1_000_000, 1_000_000, 1_100_000, 990_000, 1_089_000,
                       1_200_000, 1_140_000],
            "realized_pnl_cumulative": [0, 0, 50_000, 60_000, 100_000, 150_000, 170_000],
            "unrealized_pnl": [0, 0, 50_000, -70_000, -11_000, 50_000, -30_000],
        })

    def test_2021_uses_initial_capital_and_partial_2026_is_not_annualized(self):
        rows = annual_rows_from_equity(
            self.equity, 1_000_000, "2021-12-06", "2026-12-04"
        ).set_index("year")
        self.assertEqual(rows.loc[2021, "annual_start_equity_inr"], 1_000_000)
        self.assertEqual(rows.loc[2021, "annual_equity_return_pct"], 0.0)
        self.assertEqual(rows.loc[2021, "year_status"], "PARTIAL_YEAR")
        self.assertAlmostEqual(rows.loc[2026, "annual_equity_return_pct"], -5.0)
        self.assertAlmostEqual(rows.loc[2026, "cumulative_return_pct_from_initial"], 14.0)
        self.assertEqual(rows.loc[2026, "year_status"], "PARTIAL_YEAR")
        self.assertEqual(rows.loc[2026, "year_end_date"], "2026-12-04")
        # A 5% partial-year loss is reported directly, not annualized to a full year.
        self.assertNotAlmostEqual(rows.loc[2026, "annual_equity_return_pct"],
                                  (0.95 ** (365 / 338) - 1) * 100)

    def test_annualized_and_cumulative_return_and_realized_unrealized_are_separate(self):
        rows = annual_rows_from_equity(
            self.equity, 1_000_000, "2021-12-06", "2026-12-04"
        ).set_index("year")
        self.assertAlmostEqual(rows.loc[2022, "annual_equity_return_pct"], 10.0)
        self.assertAlmostEqual(rows.loc[2022, "cumulative_return_pct_from_initial"], 10.0)
        self.assertAlmostEqual(rows.loc[2023, "annual_equity_return_pct"], -10.0)
        self.assertAlmostEqual(rows.loc[2023, "cumulative_return_pct_from_initial"], -1.0)
        self.assertAlmostEqual(rows.loc[2026, "annual_realized_pnl_inr"], 20_000)
        self.assertAlmostEqual(rows.loc[2026, "ending_unrealized_pnl_inr"], -30_000)

    def test_only_annual_rows_are_corrected_and_old_return_is_retained(self):
        attribution = pd.DataFrame([
            {"scope": "OVERALL", "strategy": "BREAKOUT", "atr_multiplier": 1.5,
             "year": "ALL", "annual_equity_return_pct": None, "annual_realized_pnl_inr": None,
             "net_profit_inr": 42.0},
            {"scope": "ANNUAL", "strategy": "BREAKOUT", "atr_multiplier": 1.5,
             "year": 2021, "annual_equity_return_pct": 10.0, "annual_realized_pnl_inr": 0.0,
             "net_profit_inr": None},
        ])
        with tempfile.TemporaryDirectory() as tmp:
            curve = self.equity.iloc[:2].copy()
            curve.to_csv(Path(tmp) / "breakout_atr_1_5_equity.csv", index=False)
            corrected = corrected_attribution_frame(attribution, tmp)
            rerun = corrected_attribution_frame(corrected, tmp)
        self.assertEqual(corrected.loc[0, "net_profit_inr"], 42.0)
        self.assertTrue(pd.isna(corrected.loc[0, "cumulative_return_pct_from_initial"]))
        self.assertEqual(corrected.loc[1, "reported_annual_equity_return_pct_before_correction"], 10.0)
        self.assertEqual(corrected.loc[1, "annual_equity_return_pct"], 0.0)
        self.assertEqual(corrected.loc[1, "cumulative_return_pct_from_initial"], 0.0)
        self.assertEqual(rerun.loc[1, "reported_annual_equity_return_pct_before_correction"], 10.0)

    def test_walk_forward_counts_compounding_and_markdown_match(self):
        csv_path = NSE_DIR / "reports" / "walk_forward_results.csv"
        md_path = NSE_DIR / "reports" / "walk_forward_analysis.md"
        results = pd.read_csv(csv_path)
        audit = audit_walk_forward_results(results, md_path.read_text(encoding="utf-8"))
        self.assertEqual(audit["annual_closed_trade_mismatches"], [])
        self.assertEqual(audit["compounding_mismatches"], [])
        self.assertEqual(audit["markdown_return_mismatches"], [])
        self.assertTrue(audit["retrospective_2026_through_2026_12_04"])


if __name__ == "__main__":
    unittest.main()
