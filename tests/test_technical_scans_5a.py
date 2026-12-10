"""Offline Phase 5.0A tests; all generated data/output lives in temp dirs."""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd
from pandas.testing import assert_frame_equal

ROOT = Path(__file__).resolve().parents[1]
NSE_DIR = ROOT / "nse-trader"
if str(NSE_DIR) not in sys.path:
    sys.path.insert(0, str(NSE_DIR))

from technical_scans.config import ScanConfigError, validate_profile
from technical_scans.evaluator import run_scan


def normalized_frame(n=36):
    dates = pd.bdate_range("2025-01-01", periods=n)
    close = [100.0] * n
    if n > 29:
        close[29] = 150.0
    for i in range(30, n):
        close[i] = 100.0 + i
    return pd.DataFrame({
        "Date": dates.strftime("%Y-%m-%d"), "Open": close,
        "High": [x + 1 for x in close], "Low": [x - 1 for x in close],
        "Close": close, "Volume": [1000 + i for i in range(n)],
        "valid_price_observation": True, "valid_session_count": range(1, n + 1),
        "data_quality_flags": "", "price_adjustment_status": "SYNTHETIC_TEST_ONLY",
    })


def profile(conditions, *, cutoff=None):
    evaluation = {"mode": "completed_session"}
    if cutoff:
        evaluation["cutoff_session"] = cutoff
    return {"schema_version": 1, "name": "test_profile", "version": "1.0",
            "minimum_valid_observations": 2, "zero_volume_policy": "reject",
            "evaluation": evaluation, "conditions": conditions}


def write_calendar(root, dates):
    path = root / "calendar.csv"
    parsed = pd.to_datetime(dates)
    values = parsed.dt.strftime("%Y-%m-%d") if isinstance(parsed, pd.Series) else parsed.strftime("%Y-%m-%d")
    pd.DataFrame({"Date": values}).to_csv(path, index=False)
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


def leaf(identifier, op, left, right):
    return {"id": identifier, "op": op, "left": left, "right": right}


class TechnicalScansPhase5A(unittest.TestCase):
    def test_reused_indicator_golden_values(self):
        from strategies.common import add_indicators

        closes = list(range(100, 130))
        frame = pd.DataFrame({
            "Date": pd.bdate_range("2025-01-01", periods=30),
            "Open": [x - 0.5 for x in closes], "High": [x + 1 for x in closes],
            "Low": [x - 1 for x in closes], "Close": closes,
            "Volume": list(range(1000, 1030)),
            "valid_session_count": range(1, 31),
        })
        last = add_indicators(frame).iloc[-1]
        expected = {
            "EMA20": 120.02145698062952,
            "EMA50": 112.1792233347147,
            "RSI14": 100.0,
            "MACD": 5.701696584370282,
            "MACD_SIGNAL": 5.1722066994224365,
            "RELATIVE_VOLUME": 1.0103092783505154,
            "ATR14": 2.0,
            "PRIOR_20_SESSION_HIGH": 129.0,
        }
        for field, value in expected.items():
            self.assertAlmostEqual(float(last[field]), value, places=11, msg=field)

    def test_json_schema_rejects_unknown_keys_and_executable_content(self):
        valid = profile({"all": [leaf("rsi", "gt", {"field": "RSI14"}, 50)]})
        self.assertEqual(validate_profile(valid)["name"], "test_profile")
        malicious = profile({"all": [leaf("x", "gt", {"field": "__import__('os')"}, 1)]})
        with self.assertRaises(ScanConfigError):
            validate_profile(malicious)
        extra = dict(valid, python="open('secret')")
        with self.assertRaises(ScanConfigError):
            validate_profile(extra)

    def test_groups_crossover_rolling_offset_and_explanation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data = root / "data"
            data.mkdir()
            frame = normalized_frame()
            source = data / "TEST.NS.csv"
            frame.to_csv(source, index=False)
            cutoff = frame.Date.iloc[29]
            prof = profile({"all": [
                leaf("break_prior_high", "gt", {"field": "Close"},
                     {"rolling": "max", "field": "High", "window": 20, "offset": 1}),
                {"any": [
                    leaf("cross_ema20", "crosses_above", {"field": "Close"}, {"field": "EMA20"}),
                    leaf("fallback_rsi", "gt", {"field": "RSI14"}, 101),
                ]},
            ]})
            p = root / "profile.json"
            p.write_text(json.dumps(prof), encoding="utf-8")
            cal, cal_hash = write_calendar(root, pd.to_datetime(frame.Date))
            result, manifest = run_scan(p, data, root / "out", cutoff_session=cutoff,
                                        calendar_path=cal, calendar_sha256=cal_hash)
            self.assertEqual(len(result), 1)
            row = result.iloc[0]
            self.assertTrue(bool(row.matched))
            details = json.loads(row.conditions)
            leaves = {x["id"]: x for x in details if "id" in x}
            self.assertEqual(leaves["break_prior_high"]["status"], "PASS")
            self.assertEqual(leaves["break_prior_high"]["right"]["offset"], 1)
            self.assertIn("left_value", leaves["cross_ema20"])
            self.assertIn('"literal":101.0', row.conditions)
            self.assertIn("EMA20", json.loads(row.indicator_values))
            self.assertFalse(manifest["paper_trading_eligible"])
            self.assertEqual(manifest["price_data_classification"],
                             "RESEARCH_ONLY_NOT_VERIFIED_OFFICIAL_NSE")
            self.assertEqual(manifest["data_snapshot_sha256"][source.name],
                             hashlib.sha256(source.read_bytes()).hexdigest())

    def test_previous_high_excludes_current_session(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data = root / "data"
            data.mkdir()
            frame = normalized_frame()
            cutoff = frame.Date.iloc[29]
            # Make current High extreme while current Close does not exceed it.
            frame.loc[29, "High"] = 500.0
            source = data / "TEST.NS.csv"
            frame.to_csv(source, index=False)
            p = root / "profile.json"
            p.write_text(json.dumps(profile({"all": [leaf(
                "close_above_previous_high", "gt", {"field": "Close"},
                {"rolling": "max", "field": "High", "window": 20, "offset": 1})]})), encoding="utf-8")
            cal, cal_hash = write_calendar(root, pd.to_datetime(frame.Date))
            result, _ = run_scan(p, data, root / "out", cutoff_session=cutoff,
                                 calendar_path=cal, calendar_sha256=cal_hash)
            details = json.loads(result.iloc[0].conditions)
            condition = next(x for x in details if x.get("id") == "close_above_previous_high")
            self.assertEqual(condition["status"], "PASS")
            self.assertEqual(condition["right_value"], 101.0)

    def test_future_price_perturbation_does_not_change_cutoff_result(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data = root / "data"
            data.mkdir()
            frame = normalized_frame()
            cutoff = frame.Date.iloc[29]
            source = data / "TEST.NS.csv"
            frame.to_csv(source, index=False)
            p = root / "profile.json"
            p.write_text(json.dumps(profile({"all": [leaf(
                "close_above_ema20", "gt", {"field": "Close"}, {"field": "EMA20"})]})), encoding="utf-8")
            first, _ = run_scan(p, data, root / "out1", cutoff_session=cutoff)
            frame.loc[30:, "Close"] = 9000.0
            frame.loc[30:, "Open"] = 9000.0
            frame.loc[30:, "High"] = 9001.0
            frame.loc[30:, "Low"] = 8999.0
            frame.to_csv(source, index=False)
            second, _ = run_scan(p, data, root / "out2", cutoff_session=cutoff)
            self.assertEqual(first.iloc[0].matched, second.iloc[0].matched)
            self.assertEqual(first.iloc[0].indicator_values, second.iloc[0].indicator_values)
            self.assertEqual(first.iloc[0].conditions, second.iloc[0].conditions)

    def test_missing_cutoff_bar_is_not_carried_forward(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data = root / "data"
            data.mkdir()
            frame = normalized_frame(10)
            frame.to_csv(data / "TEST.NS.csv", index=False)
            p = root / "profile.json"
            p.write_text(json.dumps(profile({"all": [leaf("c", "gt", {"field": "Close"}, 0)]})), encoding="utf-8")
            result, _ = run_scan(p, data, root / "out", cutoff_session="2025-03-01")
            self.assertFalse(bool(result.iloc[0].matched))
            self.assertEqual(result.iloc[0].result_status, "UNKNOWN_DATA")
            self.assertIn("MISSING_OR_INVALID_CUTOFF_BAR", result.iloc[0].data_quality_reason)

    def test_custom_scan_does_not_mutate_frozen_strategy_results_or_defaults(self):
        from strategies.breakout import signals_from_frame as breakout
        from strategies.common import DEFAULT_CONFIG, add_indicators
        from strategies.pullback import signals_from_frame as pullback
        import numpy as np

        n = 270
        close = np.linspace(100, 180, n) + np.sin(np.arange(n) / 4) * 3
        frame = pd.DataFrame({"Date": pd.bdate_range("2024-01-01", periods=n),
            "Open": close, "High": close + 2, "Low": close - 2,
            "Close": close, "Volume": np.full(n, 10000.0),
            "valid_session_count": np.arange(1, n + 1)})
        frame["valid_price_observation"] = True
        prepared = add_indicators(frame)
        prepared["VALID_HISTORY"] = True
        prepared["NIFTY_BULLISH"] = True
        prepared["RECENT_EMA20_RETRACEMENT"] = True
        prepared["PREVIOUS_CLOSE_AT_OR_BELOW_EMA20"] = True
        expected_breakout = breakout(prepared.copy(), "TEST.NS", DEFAULT_CONFIG)
        expected_pullback = pullback(prepared.copy(), "TEST.NS", DEFAULT_CONFIG)
        self.assertEqual((DEFAULT_CONFIG.breakout_rsi_min, DEFAULT_CONFIG.breakout_relative_volume_min,
                          DEFAULT_CONFIG.breakout_lookback), (55.0, 1.5, 20))
        self.assertEqual((DEFAULT_CONFIG.pullback_rsi_min, DEFAULT_CONFIG.pullback_relative_volume_min,
                          DEFAULT_CONFIG.pullback_lookback, DEFAULT_CONFIG.pullback_ema_tolerance),
                         (50.0, 1.0, 5, 0.02))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data = root / "data"
            data.mkdir()
            research = frame.copy()
            research["valid_price_observation"] = True
            research["price_adjustment_status"] = "SYNTHETIC_TEST_ONLY"
            research.to_csv(data / "TEST.NS.csv", index=False)
            p = root / "profile.json"
            p.write_text(json.dumps(profile({"all": [leaf("x", "gt", {"field": "Close"}, 0)]})), encoding="utf-8")
            run_scan(p, data, root / "out", cutoff_session=research.Date.iloc[-1].strftime("%Y-%m-%d"))
        assert_frame_equal(expected_breakout, breakout(prepared.copy(), "TEST.NS", DEFAULT_CONFIG))
        assert_frame_equal(expected_pullback, pullback(prepared.copy(), "TEST.NS", DEFAULT_CONFIG))


if __name__ == "__main__":
    unittest.main()

