"""Offline chronological walk-forward boundary and reconciliation tests."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import pandas as pd

NSE_DIR = Path(__file__).resolve().parents[1] / "nse-trader"
if str(NSE_DIR) not in sys.path:
    sys.path.insert(0, str(NSE_DIR))

from backtest.config import BacktestConfig, CostConfig
from backtest.costs import transaction_costs
from backtest.walk_forward import (
    EvaluationPeriod,
    PERIODS,
    signals_in_period,
    simulate_period,
    sessions_in_period,
)
from strategies.breakout import signals_from_frame as breakout_signals
from strategies.common import add_indicators, add_nifty_filter


ZERO_COSTS = {
    "brokerage_fixed_per_order": 0,
    "brokerage_rate": 0,
    "brokerage_cap_per_order": 0,
    "stt_buy_rate": 0,
    "stt_sell_rate": 0,
    "exchange_transaction_rate": 0,
    "sebi_turnover_rate": 0,
    "stamp_duty_buy_rate": 0,
    "gst_rate": 0,
    "dp_sell_per_scrip_including_gst": 0,
}


def make_market(dates, *, close=None):
    rows = []
    for i, date in enumerate(dates):
        price = float(close[i]) if close is not None else 100.0
        rows.append({
            "Date": pd.Timestamp(date), "Open": 100.0, "High": max(101.0, price + 1),
            "Low": 99.0, "Close": price, "Volume": 1000.0,
            "EMA50": 90.0, "RSI14": 60.0, "valid_price_observation": True,
            "valid_session_count": 300,
        })
    frame = pd.DataFrame(rows)
    raw = {pd.Timestamp(row["Date"]): row for row in frame.to_dict("records")}
    return frame, raw


def make_signal(date, symbol="TEST.NS"):
    return pd.DataFrame([{
        "date": pd.Timestamp(date).strftime("%Y-%m-%d"), "symbol": symbol,
        "entry_reference_price": 100.0, "ATR14": 10.0, "RSI14": 60.0,
        "EMA20": 100.0, "EMA50": 90.0, "MACD": 1.0,
        "relative_volume": 2.0, "strategy": "BREAKOUT",
    }])


class WalkForwardTests(unittest.TestCase):
    def test_period_boundaries_use_inclusive_actual_sessions(self):
        calendar = list(pd.bdate_range("2024-12-30", periods=5))
        period = EvaluationPeriod("validation", "2024-12-31", "2025-01-02", "Validation")
        self.assertEqual(sessions_in_period(calendar, period), calendar[1:4])
        self.assertEqual([(p.name, p.start.strftime("%Y-%m-%d"),
                           p.end.strftime("%Y-%m-%d")) for p in PERIODS[:2]], [
            ("development", "2021-12-06", "2023-12-31"),
            ("validation", "2024-01-01", "2024-12-31"),
        ])

    def test_final_period_signal_cannot_enter_next_period(self):
        dates = list(pd.bdate_range("2025-01-06", periods=5))
        frame, raw = make_market(dates)
        first = EvaluationPeriod("first", dates[0], dates[1], "First")
        second = EvaluationPeriod("second", dates[2], dates[4], "Second")
        signal = make_signal(dates[1])
        chosen, trades, _ = simulate_period(
            "BREAKOUT", signal, {"TEST.NS": frame}, {"TEST.NS": raw}, dates,
            first, 2.0, BacktestConfig(starting_capital=1_000_000,
                                       atr_multipliers=(2.0,),
                                       cost=CostConfig(**ZERO_COSTS)),
        )
        self.assertEqual(len(chosen), 1)
        excluded = trades[trades.status.eq("EXCLUDED")]
        self.assertIn("NO_FOLLOWING_NSE_SESSION_IN_TEST_WINDOW", excluded.exclusion_reason.tolist())
        self.assertTrue(signals_in_period(signal, second).empty)

    def test_period_runs_reset_cash_positions_and_pending_orders(self):
        dates = list(pd.bdate_range("2025-02-03", periods=7))
        frame, raw = make_market(dates)
        config = BacktestConfig(starting_capital=1_000_000, atr_multipliers=(2.0,),
                                cost=CostConfig(**ZERO_COSTS))
        p1 = EvaluationPeriod("development", dates[0], dates[2], "Dev")
        _, trades1, equity1 = simulate_period(
            "BREAKOUT", make_signal(dates[0]), {"TEST.NS": frame}, {"TEST.NS": raw},
            dates, p1, 2.0, config,
        )
        self.assertEqual(int(equity1.iloc[-1].open_positions), 1)
        self.assertEqual(trades1[trades1.status.eq("OPEN_AT_END")].shape[0], 1)

        p2 = EvaluationPeriod("validation", dates[3], dates[6], "Val")
        _, trades2, equity2 = simulate_period(
            "BREAKOUT", pd.DataFrame(columns=make_signal(dates[0]).columns),
            {"TEST.NS": frame}, {"TEST.NS": raw}, dates, p2, 2.0, config,
        )
        self.assertEqual(float(equity2.iloc[0].cash), 1_000_000.0)
        self.assertEqual(float(equity2.iloc[0].market_value), 0.0)
        self.assertEqual(int(equity2.iloc[0].open_positions), 0)
        self.assertTrue(trades2.empty)

    def test_future_perturbation_does_not_change_signal_date_indicators_or_signal(self):
        n = 310
        dates = pd.bdate_range("2023-01-02", periods=n)
        close = [100.0 + i * 0.2 for i in range(n)]
        target = 280
        close[target] += 12.0
        stock_rows = []
        nifty_rows = []
        for i, date in enumerate(dates):
            price = close[i]
            stock_rows.append({"Date": date, "Open": price - 0.2, "High": price + 0.5,
                               "Low": price - 0.5, "Close": price,
                               "Volume": 3000.0 if i == target else 1000.0,
                               "valid_session_count": i + 1,
                               "valid_price_observation": True})
            index_price = 1000.0 + i * 1.5
            nifty_rows.append({"Date": date, "Open": index_price, "High": index_price + 2,
                               "Low": index_price - 2, "Close": index_price,
                               "Volume": 1000.0, "valid_session_count": i + 1,
                               "valid_price_observation": True})
        stock = pd.DataFrame(stock_rows)
        nifty = pd.DataFrame(nifty_rows)
        original = add_nifty_filter(add_indicators(stock), nifty)
        cutoff_date = dates[target]
        original_row = original.loc[original.Date.eq(cutoff_date)].iloc[0]
        self.assertLess(dates[0], pd.Timestamp("2024-01-01"))
        self.assertGreaterEqual(cutoff_date, pd.Timestamp("2024-01-01"))
        self.assertGreaterEqual(int((stock.Date < pd.Timestamp("2024-01-01")).sum()), 252)
        original_signal = breakout_signals(original, "TEST.NS")
        original_signal = original_signal[original_signal.date.eq(cutoff_date.strftime("%Y-%m-%d"))]
        self.assertTrue(bool(original_row.VALID_HISTORY))
        self.assertEqual(int(original_row.valid_session_count), target + 1)
        self.assertEqual(len(original_signal), 1)

        perturbed = stock.copy()
        after = perturbed.Date > cutoff_date
        perturbed.loc[after, "Close"] = perturbed.loc[after, "Close"] * 0.35 + 800
        perturbed.loc[after, "Open"] = perturbed.loc[after, "Open"] * 0.35 + 800
        perturbed.loc[after, "High"] = perturbed.loc[after, "Close"] + 5
        perturbed.loc[after, "Low"] = perturbed.loc[after, "Close"] - 5
        perturbed.loc[after, "Volume"] = 900_000
        perturbed_nifty = nifty.copy()
        index_after = perturbed_nifty.Date > cutoff_date
        perturbed_nifty.loc[index_after, "Close"] *= 0.2
        perturbed_nifty.loc[index_after, "Open"] *= 0.2
        perturbed_nifty.loc[index_after, "High"] = perturbed_nifty.loc[index_after, "Close"] + 5
        perturbed_nifty.loc[index_after, "Low"] = perturbed_nifty.loc[index_after, "Close"] - 5
        changed = add_nifty_filter(add_indicators(perturbed), perturbed_nifty)
        changed_row = changed.loc[changed.Date.eq(cutoff_date)].iloc[0]
        fields = ["EMA20", "EMA50", "RSI14", "MACD", "MACD_SIGNAL", "ATR14",
                  "RELATIVE_VOLUME", "PRIOR_20_SESSION_HIGH"]
        for field in fields:
            self.assertAlmostEqual(float(original_row[field]), float(changed_row[field]), places=10)
        changed_signal = breakout_signals(changed, "TEST.NS")
        changed_signal = changed_signal[changed_signal.date.eq(cutoff_date.strftime("%Y-%m-%d"))]
        pd.testing.assert_frame_equal(original_signal.reset_index(drop=True),
                                      changed_signal.reset_index(drop=True))

        truncated = add_nifty_filter(add_indicators(stock.loc[stock.Date.le(cutoff_date)]),
                                     nifty.loc[nifty.Date.le(cutoff_date)])
        truncated_row = truncated.loc[truncated.Date.eq(cutoff_date)].iloc[0]
        for field in fields:
            self.assertAlmostEqual(float(original_row[field]), float(truncated_row[field]), places=10)

    def test_period_fresh_capital_execution_costs_and_reconciliation(self):
        from backtest.config import CostConfig

        dates = list(pd.bdate_range("2025-03-03", periods=5))
        frame, raw = make_market(dates)
        config = BacktestConfig(starting_capital=1_000_000, atr_multipliers=(2.0,),
                                slippage_bps_per_side=5.0, cost=CostConfig())
        period = EvaluationPeriod("validation", dates[0], dates[-1], "Validation")
        _, trades, equity = simulate_period(
            "BREAKOUT", make_signal(dates[0]), {"TEST.NS": frame}, {"TEST.NS": raw},
            dates, period, 2.0, config,
        )
        trade = trades[trades.status.eq("OPEN_AT_END")].iloc[0]
        self.assertEqual(trade.entry_date, dates[1].strftime("%Y-%m-%d"))
        self.assertAlmostEqual(trade.entry_fill_price, 100.0 * 1.0005)
        expected_fees = transaction_costs("buy", int(trade.shares),
                                         float(trade.entry_fill_price), config.cost)["total"]
        self.assertAlmostEqual(float(trade.entry_fees), expected_fees)
        final = equity.iloc[-1]
        self.assertAlmostEqual(float(final.cash + final.market_value), float(final.equity), places=2)
        self.assertAlmostEqual(1_000_000.0 + float(final.realized_pnl_cumulative) +
                               float(final.unrealized_pnl), float(final.equity), places=2)
        self.assertEqual(float(equity.iloc[0].cash), 1_000_000.0)
        self.assertEqual(float(equity.iloc[0].market_value), 0.0)


if __name__ == "__main__":
    unittest.main()
