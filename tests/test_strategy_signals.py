"""Offline signal-engine tests; no network or market files required."""
from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

import pandas as pd

NSE_DIR = Path(__file__).resolve().parents[1] / "nse-trader"
if str(NSE_DIR) not in sys.path:
    sys.path.insert(0, str(NSE_DIR))
from strategies.breakout import signals_from_frame as breakout_signals
from strategies.common import DEFAULT_CONFIG, StrategyConfig, add_indicators, add_nifty_filter
from strategies.pullback import signals_from_frame as pullback_signals


def prepared_row(**overrides):
    row = {
        "Date": pd.Timestamp("2025-01-02"), "Open": 110.0, "High": 112.0,
        "Low": 109.0, "Close": 111.0, "Volume": 2000.0,
        "valid_session_count": 260, "VALID_HISTORY": True,
        "EMA20": 105.0, "EMA50": 100.0, "RSI14": 62.0,
        "MACD": 2.0, "MACD_SIGNAL": 1.0, "RELATIVE_VOLUME": 1.8,
        "ATR14": 3.0, "PRIOR_20_SESSION_HIGH": 110.0,
        "RECENT_EMA20_RETRACEMENT": True,
        "PREVIOUS_CLOSE_AT_OR_BELOW_EMA20": True,
        "NIFTY_BULLISH": True,
    }
    row.update(overrides)
    return pd.DataFrame([row])


class StrategySignalTests(unittest.TestCase):
    def test_breakout_emits_requested_fields_and_excludes_zero_volume(self):
        result = breakout_signals(prepared_row(), "TEST.NS")
        self.assertEqual(len(result), 1)
        self.assertEqual(result.iloc[0].strategy, "BREAKOUT")
        self.assertEqual(result.iloc[0].entry_reference_price, 111.0)
        self.assertIn("ATR14", result.columns)
        self.assertIn("relative_volume", result.columns)
        no_volume = breakout_signals(prepared_row(Volume=0), "TEST.NS")
        self.assertTrue(no_volume.empty)

    def test_breakout_requires_close_above_prior_high_and_market_filter(self):
        self.assertTrue(breakout_signals(prepared_row(Close=110.0), "TEST.NS").empty)
        self.assertTrue(breakout_signals(prepared_row(NIFTY_BULLISH=False), "TEST.NS").empty)
        self.assertTrue(breakout_signals(prepared_row(VALID_HISTORY=False), "TEST.NS").empty)

    def test_prior_20_high_excludes_current_candle(self):
        dates = pd.bdate_range("2025-01-01", periods=22)
        frame = pd.DataFrame({"Date": dates, "Open": [100.0] * 22,
                              "High": [100.0 + i for i in range(21)] + [999.0],
                              "Low": [99.0] * 22,
                              "Close": [100.0 + i for i in range(21)] + [120.0],
                              "Volume": [1000.0] * 22, "valid_session_count": range(1, 23)})
        result = add_indicators(frame, DEFAULT_CONFIG)
        self.assertEqual(result.iloc[-1].PRIOR_20_SESSION_HIGH,
                         frame.iloc[-21:-1].High.max())
        self.assertNotEqual(result.iloc[-1].PRIOR_20_SESSION_HIGH, 999.0)

    def test_pullback_requires_reclaim_rsi_volume_and_market_filter(self):
        result = pullback_signals(prepared_row(RELATIVE_VOLUME=1.1), "TEST.NS")
        self.assertEqual(len(result), 1)
        self.assertEqual(result.iloc[0].strategy, "PULLBACK")
        self.assertTrue(pullback_signals(prepared_row(RELATIVE_VOLUME=1.0), "TEST.NS").empty)
        self.assertTrue(pullback_signals(prepared_row(RECENT_EMA20_RETRACEMENT=False), "TEST.NS").empty)
        self.assertTrue(pullback_signals(prepared_row(PREVIOUS_CLOSE_AT_OR_BELOW_EMA20=False), "TEST.NS").empty)
        self.assertTrue(pullback_signals(prepared_row(Volume=0), "TEST.NS").empty)
        self.assertTrue(pullback_signals(prepared_row(NIFTY_BULLISH=False), "TEST.NS").empty)

    def test_thresholds_are_configurable(self):
        config = StrategyConfig(breakout_rsi_min=65, breakout_relative_volume_min=2.0)
        self.assertTrue(breakout_signals(prepared_row(), "TEST.NS", config).empty)

    def test_nifty_filter_does_not_forward_fill_missing_index_dates(self):
        stock = prepared_row()
        stock["Date"] = pd.Timestamp("2025-01-03")
        dates = pd.bdate_range("2024-10-01", periods=60)
        market = pd.DataFrame({"Date": dates, "Open": range(100, 160),
                               "High": range(101, 161), "Low": range(99, 159),
                               "Close": range(100, 160), "Volume": [1000] * 60,
                               "valid_session_count": range(1, 61)})
        result = add_nifty_filter(stock, market, DEFAULT_CONFIG)
        self.assertFalse(result.iloc[0].NIFTY_BULLISH)


if __name__ == "__main__":
    unittest.main()
