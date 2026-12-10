"""Offline tests for Phase 3.4 concentration and regime calculations."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import pandas as pd

NSE_DIR = Path(__file__).resolve().parents[1] / "nse-trader"
if str(NSE_DIR) not in sys.path:
    sys.path.insert(0, str(NSE_DIR))

from backtest.config import DEFAULT_CONFIG
from backtest.portfolio import simulate_portfolio
from backtest.robustness import (
    _add_stock_denominator_status, _execution_indicators, _excluded_scenario,
    _regime_rows, _sector_rows, classify_market_regime, industry_map,
    stock_contributions,
)
from strategies.common import add_indicators


class RobustnessAnalysisTests(unittest.TestCase):
    def test_execution_indicator_subset_matches_existing_strategy_indicators(self):
        dates = pd.bdate_range("2023-01-02", periods=260)
        close = [100 + i * 0.1 + (i % 7) * 0.05 for i in range(len(dates))]
        frame = pd.DataFrame({"Date": dates, "Open": close, "High": [x + 1 for x in close],
                              "Low": [x - 1 for x in close], "Close": close,
                              "Volume": [1000] * len(close), "valid_price_observation": True,
                              "valid_session_count": range(1, len(dates) + 1)})
        expected = add_indicators(frame)
        actual = _execution_indicators(frame)
        for column in ("EMA50", "RSI14"):
            pd.testing.assert_series_equal(expected[column], actual[column], check_names=True)

    def test_industry_mapping_flags_missing_and_conflicting_labels(self):
        universe = pd.DataFrame([
            {"Yahoo Symbol": "A.NS", "Industry": "Finance"},
            {"Yahoo Symbol": "B.NS", "Industry": None},
            {"Yahoo Symbol": "C.NS", "Industry": "Power"},
            {"Yahoo Symbol": "C.NS", "Industry": "Utilities"},
        ])
        mapping, status = industry_map(universe)
        self.assertEqual(mapping["A.NS"], "Finance")
        self.assertEqual(status["A.NS"], "MAPPED_STATIC_SOURCE")
        self.assertEqual(mapping["B.NS"], "UNAVAILABLE_OR_AMBIGUOUS")
        self.assertEqual(status["B.NS"], "MISSING_CLASSIFICATION")
        self.assertEqual(mapping["C.NS"], "UNAVAILABLE_OR_AMBIGUOUS")
        self.assertEqual(status["C.NS"], "CONFLICTING_CLASSIFICATIONS")

    def test_regime_warmup_and_future_perturbation_are_causal(self):
        n = 330
        dates = pd.bdate_range("2024-01-02", periods=n)
        close = [100.0 + i * 0.2 for i in range(n)]
        target = 270
        frame = pd.DataFrame({"Date": dates, "Close": close,
                              "valid_price_observation": True})
        original = classify_market_regime(frame)
        self.assertEqual(original.iloc[218].market_regime, "UNCLASSIFIED_WARMUP")
        self.assertNotEqual(original.iloc[target].market_regime, "UNCLASSIFIED_WARMUP")
        changed = frame.copy()
        changed.loc[changed.Date > dates[target], "Close"] *= 0.2
        perturbed = classify_market_regime(changed)
        cols = ["EMA200", "EMA200_SLOPE_REFERENCE", "market_regime"]
        pd.testing.assert_series_equal(original.loc[target, cols], perturbed.loc[target, cols])

    def test_entry_regime_and_daily_holding_exposure_are_separate(self):
        dates = pd.bdate_range("2024-01-02", periods=245)
        index = pd.DataFrame({"Date": dates, "Close": [100.0 + 0.3 * i for i in range(len(dates))],
                              "valid_price_observation": True})
        regimes = classify_market_regime(index)
        equity = pd.DataFrame({"date": dates[-3:].strftime("%Y-%m-%d"),
                               "equity": [1_000_000, 1_001_000, 1_002_000],
                               "market_value": [0, 500, 500],
                               "open_positions": [0, 1, 1]})
        trades = pd.DataFrame([{
            "status": "CLOSED", "entry_date": dates[-2].strftime("%Y-%m-%d"),
            "exit_date": dates[-1].strftime("%Y-%m-%d"), "realized_net_pnl": 100.0,
            "unrealized_pnl": 0.0, "entry_fill_price": 100.0, "shares": 1,
        }])
        rows = pd.DataFrame(_regime_rows("TEST", "BREAKOUT", 2.0, trades, equity, regimes))
        entry = rows.loc[rows.row_type.eq("ENTRY_DATE_REGIME")].iloc[0]
        holding = rows.loc[rows.row_type.eq("DAILY_HOLDING_REGIME")].iloc[0]
        self.assertEqual(entry.regime, "BULLISH")
        self.assertEqual(entry.closed_trades, 1)
        self.assertEqual(holding.sessions, 3)
        self.assertAlmostEqual(holding.average_invested_capital_inr, 1000 / 3)
        self.assertAlmostEqual(holding.sessions_with_open_positions_pct, 200 / 3)
        self.assertAlmostEqual(holding.daily_marked_pnl_change_inr, 2000.0)

    def test_stock_contributions_keep_realized_and_unrealized_separate(self):
        trades = pd.DataFrame([
            {"symbol": "A.NS", "status": "CLOSED", "realized_net_pnl": 150.0,
             "unrealized_pnl": 0.0},
            {"symbol": "A.NS", "status": "OPEN_AT_END", "realized_net_pnl": 0.0,
             "unrealized_pnl": 250.0},
            {"symbol": "B.NS", "status": "CLOSED", "realized_net_pnl": -100.0,
             "unrealized_pnl": 0.0},
        ])
        rows = stock_contributions(trades).set_index("symbol")
        self.assertEqual(rows.loc["A.NS", "realized_pnl_inr"], 150.0)
        self.assertEqual(rows.loc["A.NS", "unrealized_pnl_inr"], 250.0)
        self.assertEqual(rows.loc["A.NS", "stock_pnl_inr"], 400.0)
        self.assertEqual(rows.loc["A.NS", "open_positions"], 1)

    def test_stock_return_share_flags_small_and_negative_net_denominators(self):
        rows = pd.DataFrame([
            {"row_type": "STOCK_CONTRIBUTION", "scope": "VALIDATION", "strategy": "PULLBACK",
             "atr_multiplier": 1.5, "symbol": "WINNER.NS", "stock_pnl_inr": 90.0},
            {"row_type": "STOCK_CONTRIBUTION", "scope": "VALIDATION", "strategy": "PULLBACK",
             "atr_multiplier": 1.5, "symbol": "LOSER.NS", "stock_pnl_inr": -40.0},
            {"row_type": "STOCK_CONTRIBUTION", "scope": "DEVELOPMENT", "strategy": "BREAKOUT",
             "atr_multiplier": 1.5, "symbol": "WINNER.NS", "stock_pnl_inr": 90.0},
            {"row_type": "STOCK_CONTRIBUTION", "scope": "DEVELOPMENT", "strategy": "BREAKOUT",
             "atr_multiplier": 1.5, "symbol": "LOSER.NS", "stock_pnl_inr": -12_000.0},
        ])
        result = _add_stock_denominator_status(rows)
        status = result.groupby("scope").net_profit_denominator_status.first().to_dict()
        self.assertEqual(status["VALIDATION"], "SMALL_NET_DENOMINATOR")
        self.assertEqual(status["DEVELOPMENT"], "NEGATIVE_NET_PROFIT_DENOMINATOR")

    def test_industry_positive_share_and_net_profit_ratio_are_distinct(self):
        trades = pd.DataFrame([
            {"symbol": "A.NS", "status": "CLOSED", "realized_net_pnl": 1000.0,
             "unrealized_pnl": 0.0},
            {"symbol": "B.NS", "status": "CLOSED", "realized_net_pnl": -900.0,
             "unrealized_pnl": 0.0},
        ])
        equity = pd.DataFrame([{"equity": 10_050.0}])
        rows = pd.DataFrame(_sector_rows(
            "TEST", "BREAKOUT", 2.0, trades, equity,
            {"A.NS": "Finance", "B.NS": "Energy"},
            {"A.NS": "MAPPED", "B.NS": "MAPPED"}, 10_000.0,
        ))
        summary = rows.loc[rows.row_type.eq("CONCENTRATION_SUMMARY")].iloc[0]
        self.assertAlmostEqual(summary.largest_industry_share_total_positive_industry_pnl_pct, 100.0)
        self.assertAlmostEqual(summary.largest_industry_contribution_pct_net_profit, 2000.0)
        self.assertEqual(summary.net_profit_denominator_status, "SMALL_NET_DENOMINATOR")
        negative_equity = pd.DataFrame([{"equity": 9_500.0}])
        negative_rows = pd.DataFrame(_sector_rows(
            "TEST", "BREAKOUT", 2.0, trades, negative_equity,
            {"A.NS": "Finance", "B.NS": "Energy"},
            {"A.NS": "MAPPED", "B.NS": "MAPPED"}, 10_000.0,
        ))
        negative = negative_rows.loc[negative_rows.row_type.eq("CONCENTRATION_SUMMARY")].iloc[0]
        self.assertEqual(negative.net_profit_denominator_status, "NEGATIVE_NET_PROFIT_DENOMINATOR")
        self.assertLess(negative.largest_industry_contribution_pct_net_profit, 0)

    def test_exclusion_rerun_never_enters_removed_symbol_and_uses_baseline_rules(self):
        dates = list(pd.bdate_range("2025-04-01", periods=4))
        prepared = {}
        raw_rows = {}
        signal_records = []
        for symbol, rsi in (("REMOVE.NS", 70.0), ("KEEP.NS", 60.0)):
            frame = pd.DataFrame({
                "Date": dates, "Open": [100.0] * 4, "High": [101.0] * 4,
                "Low": [99.0] * 4, "Close": [100.0] * 4, "Volume": [1000.0] * 4,
                "EMA50": [90.0] * 4, "RSI14": [60.0] * 4,
                "valid_price_observation": [True] * 4,
            })
            prepared[symbol] = frame
            raw_rows[symbol] = {
                day: {"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0,
                      "Volume": 1000.0, "valid_price_observation": True}
                for day in dates
            }
            signal_records.append({
                "date": dates[0].strftime("%Y-%m-%d"), "symbol": symbol,
                "entry_reference_price": 100.0, "ATR14": 1.0, "RSI14": rsi,
                "EMA20": 95.0, "EMA50": 90.0, "MACD": 1.0,
                "relative_volume": 2.0, "strategy": "BREAKOUT",
            })
        signals = pd.DataFrame(signal_records)
        baseline_trades, baseline_equity = simulate_portfolio(
            "BREAKOUT", signals, prepared, raw_rows, dates, 2.0, DEFAULT_CONFIG)
        result = _excluded_scenario(
            "TEST", "BREAKOUT", 2.0, 1, ["REMOVE.NS"], baseline_trades,
            baseline_equity, signals, prepared, raw_rows, dates, None, (), (),
        )
        self.assertTrue(result["verified_excluded_symbols_never_entered"])
        self.assertEqual(result["baseline_executed_entries"], 2)
        self.assertEqual(result["rerun_executed_entries"], 1)
        self.assertTrue(result["configuration_preserved"])
        self.assertEqual(result["starting_capital_inr"], DEFAULT_CONFIG.starting_capital)
        self.assertEqual(result["risk_per_trade_pct"], 1.0)
        self.assertEqual(result["maximum_simultaneous_positions"], 10)
        self.assertEqual(result["cash_reserve_pct"], 10.0)
        self.assertEqual(result["maximum_holding_sessions"], 80)
        self.assertEqual(result["slippage_bps_per_side"], 5.0)
        active_baseline = baseline_trades.loc[baseline_trades.status.isin(["CLOSED", "OPEN_AT_END"])]
        expected_costs = pd.to_numeric(active_baseline.transaction_costs_paid, errors="coerce").sum()
        expected_slippage = pd.to_numeric(active_baseline.slippage_costs, errors="coerce").sum()
        self.assertAlmostEqual(result["baseline_transaction_costs_inr"], expected_costs)
        self.assertAlmostEqual(result["baseline_slippage_costs_inr"], expected_slippage)


if __name__ == "__main__":
    unittest.main()
