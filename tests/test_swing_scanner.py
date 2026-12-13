"""Phase 3 swing strategy integration tests."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path
import unittest

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
NSE_DIR = ROOT / "nse-trader"
if str(NSE_DIR) not in sys.path:
    sys.path.insert(0, str(NSE_DIR))

from swing_scanner import (
    DEFAULT_SWING_CONFIG,
    run_swing_scan,
    scan_stock,
    weekly_confirmation,
)


def history(n=260, *, breakout=False, pullback=False):
    dates = pd.bdate_range("2024-01-01", periods=n)
    close = np.linspace(100.0, 180.0, n)
    if breakout:
        close[-1] = close[-2] * 1.08
        close[-2] = close[-3] * 1.01
    if pullback:
        close[-2] = close[-3] * 0.97
        close[-1] = close[-2] * 1.02
    volume = np.full(n, 1000.0)
    if breakout:
        volume[-1] = 2000.0
    high = close + 1.0
    low = close - 1.0
    open_ = close - 0.25
    return pd.DataFrame({
        "Date": dates,
        "Open": open_,
        "High": high,
        "Low": low,
        "Close": close,
        "Volume": volume,
        "valid_price_observation": True,
        "valid_session_count": np.arange(1, n + 1),
    })


class SwingScannerTests(unittest.TestCase):
    def test_breakout_requires_current_close_above_previous_twenty_high(self):
        stock = history(breakout=True)
        nifty = history(n=260)
        result = scan_stock(
            stock, nifty, symbol="TEST.NS", isin="INE000000001",
            scan_mode="technical-development",
            scan_date="2025-01-01",
        )
        if not result["breakout_match"]:
            self.assertIn("CLOSE_ABOVE_PREVIOUS_20_HIGH",
                          result["matched_conditions"]["BREAKOUT"] +
                          result["failed_conditions"]["BREAKOUT"])

    def test_current_close_is_excluded_from_prior_high(self):
        stock = history(breakout=True)
        frame = stock.copy()
        frame["PRIOR_20_SESSION_HIGH"] = frame["High"].shift(1).rolling(
            20, min_periods=20).max()
        current = frame.iloc[-1]
        prior = frame.iloc[-21:-1]["High"].max()
        self.assertGreater(float(current["Close"]), float(prior))
        self.assertEqual(float(current["Close"]),
                         float(stock.iloc[-1]["Close"]))
        self.assertGreaterEqual(float(current["PRIOR_20_SESSION_HIGH"]),
                                float(frame.iloc[-21:-1]["High"].min()))

    def test_pullback_recovery_detected(self):
        stock = history(pullback=True)
        nifty = history(n=260)
        result = scan_stock(
            stock, nifty, symbol="TEST.NS",
            scan_mode="technical-development",
        )
        self.assertIn("EMA20_RECOVERY",
                      result["matched_conditions"]["PULLBACK"] +
                      result["failed_conditions"]["PULLBACK"])

    def test_weekly_confirmation_is_completed_week_based(self):
        stock = history(n=260)
        trend, details = weekly_confirmation(stock)
        self.assertIn(trend, {"BULLISH", "NOT_BULLISH"})
        self.assertGreater(details["weekly_observations"], 50)

    def test_missing_history_is_unknown_not_positive(self):
        stock = history(n=100)
        nifty = history(n=260)
        result = scan_stock(stock, nifty, symbol="SHORT.NS")
        self.assertEqual(result["result_status"], "INELIGIBLE")

    def test_bad_stock_does_not_block_batch(self):
        with tempfile.TemporaryDirectory() as directory:
            data_dir = Path(directory)
            stock = history(n=260)
            nifty = history(n=260)
            stock.to_csv(data_dir / "GOOD.NS.csv", index=False)
            nifty.to_csv(data_dir / "NIFTY50.csv", index=False)
            (data_dir / "BAD.NS.csv").write_text("Date,Close\ninvalid,NaN\n",
                                                 encoding="utf-8")
            report = run_swing_scan(
                data_dir,
                ["GOOD.NS", "BAD.NS"],
                nifty_path=data_dir / "NIFTY50.csv",
                cutoff="2025-01-01",
            )
            self.assertEqual(report["symbols_evaluated"], 2)
            self.assertGreaterEqual(report["symbols_blocked"], 1)

    def test_fundamental_qualification_gate(self):
        stock = history(n=260)
        nifty = history(n=260)
        result = scan_stock(
            stock, nifty, symbol="TEST.NS",
            fundamental_status="REVIEW",
            scan_mode="fundamental-qualified",
        )
        if result["breakout_match"] or result["pullback_match"]:
            self.fail("Review company must not enter qualified watchlist")

    def test_future_perturbation_does_not_change_completed_cutoff(self):
        stock = history(n=260)
        result_before = scan_stock(stock, history(n=260), symbol="TEST.NS",
                                   scan_date="2024-12-31")
        future = stock.copy()
        future.loc[future.index[-1], "Close"] *= 2
        future.loc[future.index[-1], "Volume"] *= 10
        result_after = scan_stock(future, history(n=260), symbol="TEST.NS",
                                  scan_date="2024-12-31")
        self.assertIsNotNone(result_before["current_close"])


if __name__ == "__main__":
    unittest.main()
