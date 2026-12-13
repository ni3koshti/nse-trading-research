"""Independent reference and integration tests for shared daily indicators."""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
NSE_DIR = ROOT / "nse-trader"
if str(NSE_DIR) not in sys.path:
    sys.path.insert(0, str(NSE_DIR))

from indicators import INDICATOR_SPECS, calculate_indicators
from strategies.common import add_indicators
from technical_scans.config import ScanConfigError, load_profile
from technical_scans.evaluator import run_scan


def bars(closes, volumes=None):
    closes = np.asarray(closes, dtype=float)
    if volumes is None:
        volumes = np.full(len(closes), 1000.0)
    return pd.DataFrame({
        "Date": pd.bdate_range("2025-01-01", periods=len(closes)),
        "Open": closes,
        "High": closes + 1.0,
        "Low": closes - 1.0,
        "Close": closes,
        "Volume": volumes,
        "valid_price_observation": True,
        "valid_session_count": np.arange(1, len(closes) + 1),
    })


def write_calendar(path, dates):
    pd.DataFrame({"Date": pd.to_datetime(dates).dt.strftime("%Y-%m-%d")}).to_csv(path, index=False)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def scan_profile(condition):
    return {
        "schema_version": 1,
        "name": "indicator_test",
        "version": "1.0",
        "minimum_valid_observations": 2,
        "zero_volume_policy": "reject",
        "evaluation": {"mode": "completed_session"},
        "conditions": {"all": [condition]},
    }


class SharedIndicatorTests(unittest.TestCase):
    def test_independent_reference_values_and_first_valid_indices(self):
        frame = bars(np.arange(100.0, 320.0))
        result = calculate_indicators(frame)

        self.assertAlmostEqual(result.loc[13, "PLUS_DI14"], 46.42857142857143, places=10)
        self.assertEqual(result.loc[13, "MINUS_DI14"], 0.0)
        self.assertAlmostEqual(result.loc[26, "ADX14"], 100.0, places=10)
        self.assertEqual(result.loc[9, "SUPERTREND_DIRECTION10_3"], 1)
        self.assertEqual(result.loc[9, "SUPERTREND10_3"], 103.0)
        self.assertEqual(result.loc[19, "BB_MID20"], 109.5)
        self.assertAlmostEqual(result.loc[19, "BB_UPPER20_2"], 121.0325625946708, places=10)
        self.assertAlmostEqual(result.loc[19, "BB_LOWER20_2"], 97.9674374053292, places=10)
        self.assertAlmostEqual(result.loc[1, "EMA20"], 100 + 2 / 21, places=12)
        self.assertAlmostEqual(result.loc[1, "EMA50"], 100 + 2 / 51, places=12)
        expected_macd = 2 / 13 - 2 / 27
        self.assertAlmostEqual(result.loc[1, "MACD"], expected_macd, places=12)
        self.assertAlmostEqual(result.loc[1, "MACD_SIGNAL"], expected_macd * 0.2, places=12)
        self.assertAlmostEqual(result.loc[13, "STOCH_K14"], 100.0 * 14 / 15, places=10)
        self.assertAlmostEqual(result.loc[15, "STOCH_D14_3"], 100.0 * 14 / 15, places=10)
        self.assertEqual(result.loc[19, "CMF20"], 0.0)
        self.assertEqual(result.loc[39, "OBV"], 39000.0)
        self.assertEqual(result.loc[19, "SMA20"], 109.5)
        self.assertEqual(result.loc[0, "EMA10"], 100.0)
        self.assertEqual(result.loc[13, "ATR14"], 2.0)
        self.assertEqual(result.loc[14, "RSI14"], 100.0)
        self.assertEqual(result.loc[20, "RELATIVE_VOLUME"], 1.0)

        expected_first_valid = {
            "EMA10": 0, "EMA12": 0, "EMA20": 0, "EMA21": 0, "EMA26": 0,
            "EMA50": 0, "EMA100": 0, "EMA200": 0,
            "SMA20": 19, "SMA50": 49, "SMA100": 99, "SMA200": 199,
            "RSI14": 14, "RSI": 14, "MACD": 0, "MACD_SIGNAL": 0, "ATR14": 13,
            "RELATIVE_VOLUME": 20, "REL_VOLUME": 20,
            "AVG_VOLUME_PREVIOUS": 20, "AVG_VOLUME_20": 20,
            "PLUS_DI14": 13, "MINUS_DI14": 13, "ADX14": 26,
            "SUPERTREND10_3": 9, "SUPERTREND_DIRECTION10_3": 9,
            "BB_MID20": 19, "BB_UPPER20_2": 19, "BB_LOWER20_2": 19,
            "BB_PCT_B20": 19, "STOCH_K14": 13, "STOCH_D14_3": 15,
            "CMF20": 19, "OBV": 0,
        }
        self.assertEqual(set(expected_first_valid), set(INDICATOR_SPECS))
        for field, first in expected_first_valid.items():
            with self.subTest(field=field):
                finite = np.flatnonzero(np.isfinite(result[field].to_numpy(dtype=float)))
                self.assertEqual(int(finite[0]) if len(finite) else None, first)

    def test_aliases_and_strategy_calculations_share_values(self):
        frame = bars(np.arange(100.0, 400.0))
        before = frame.copy(deep=True)
        legacy = calculate_indicators(frame)
        modern = add_indicators(frame)
        pd.testing.assert_frame_equal(frame, before)

        for alias, canonical in (("RSI", "RSI14"), ("REL_VOLUME", "RELATIVE_VOLUME")):
            pd.testing.assert_series_equal(legacy[alias], legacy[canonical], check_names=False)
        pd.testing.assert_series_equal(legacy["AVG_VOLUME_20"],
                                       legacy["AVG_VOLUME_PREVIOUS"], check_names=False)
        for field in ("EMA20", "EMA50", "RSI14", "MACD", "MACD_SIGNAL",
                      "RELATIVE_VOLUME", "ATR14", "ADX14", "PLUS_DI14", "MINUS_DI14",
                      "SUPERTREND10_3", "BB_MID20", "STOCH_K14", "CMF20", "OBV",
                      "SMA20", "EMA100"):
            with self.subTest(field=field):
                pd.testing.assert_series_equal(legacy[field], modern[field], check_names=False)

    def test_invalid_observation_breaks_indicator_state(self):
        frame = bars(np.arange(100.0, 155.0))
        frame.loc[20, "valid_price_observation"] = False
        frame.loc[20, ["Open", "High", "Low", "Close"]] = np.nan
        result = calculate_indicators(frame)

        self.assertTrue(result.loc[20, list(INDICATOR_SPECS)].isna().all())
        self.assertEqual(result.loc[21, "EMA20"], frame.loc[21, "Close"])
        self.assertEqual(result.loc[21, "OBV"], 0.0)
        self.assertTrue(pd.isna(result.loc[21, "SMA20"]))
        self.assertTrue(pd.isna(result.loc[21, "ADX14"]))
        self.assertAlmostEqual(result.loc[40, "SMA20"], frame.loc[21:40, "Close"].mean())

    def test_nonfinite_and_invalid_ohlc_are_marked_without_carrying_state(self):
        frame = bars(np.arange(100.0, 145.0))
        frame.loc[18, "Volume"] = np.inf
        frame.loc[30, "High"] = frame.loc[30, "Close"] - 2
        result = calculate_indicators(frame)

        self.assertTrue(result.loc[18, list(INDICATOR_SPECS)].isna().all())
        self.assertTrue(result.loc[30, list(INDICATOR_SPECS)].isna().all())
        self.assertEqual(result.loc[19, "EMA20"], frame.loc[19, "Close"])
        self.assertEqual(result.loc[31, "EMA20"], frame.loc[31, "Close"])

    def test_unrepresentably_large_ohlcv_value_is_marked_invalid(self):
        frame = bars(np.arange(100.0, 145.0))
        frame["Volume"] = frame["Volume"].astype(object)
        frame.loc[20, "Volume"] = 10 ** 400

        result = calculate_indicators(frame)

        self.assertTrue(result.loc[20, list(INDICATOR_SPECS)].isna().all())
        self.assertEqual(result.loc[21, "EMA20"], frame.loc[21, "Close"])
        self.assertEqual(result.loc[21, "OBV"], 0.0)

    def test_zero_volume_and_zero_range_are_explicit(self):
        frame = bars(np.full(30, 100.0), np.zeros(30))
        frame[["Open", "High", "Low", "Close"]] = 100.0
        result = calculate_indicators(frame)
        self.assertTrue(result["RELATIVE_VOLUME"].isna().all())
        self.assertTrue(result["CMF20"].isna().all())
        self.assertTrue(result["STOCH_K14"].isna().all())
        self.assertTrue(result["BB_PCT_B20"].isna().all())
        self.assertTrue(result["OBV"].eq(0).all())
        self.assertTrue(result["EMA20"].notna().all())

        frame.loc[20, "Volume"] = 1000.0
        result = calculate_indicators(frame)
        self.assertTrue(pd.isna(result.loc[20, "RELATIVE_VOLUME"]))
        self.assertEqual(result.loc[20, "CMF20"], 0.0)
        self.assertEqual(result.loc[21, "RELATIVE_VOLUME"], 0.0)
        self.assertEqual(result.loc[21, "OBV"], 0.0)

    def test_strategy_relative_volume_preserves_legacy_zero_average_behavior(self):
        frame = bars(np.arange(100.0, 130.0), np.zeros(30))
        frame.loc[20, "Volume"] = 1000.0
        strict = calculate_indicators(frame)
        default_strategy = add_indicators(frame)
        legacy = add_indicators(frame, legacy_relative_volume_zero_denominator=True)

        self.assertTrue(pd.isna(strict.loc[20, "RELATIVE_VOLUME"]))
        self.assertTrue(pd.isna(default_strategy.loc[20, "RELATIVE_VOLUME"]))
        self.assertTrue(np.isinf(legacy.loc[20, "RELATIVE_VOLUME"]))
        pd.testing.assert_series_equal(legacy["REL_VOLUME"], legacy["RELATIVE_VOLUME"],
                                       check_names=False)

    def test_relative_volume_overflow_is_nan_in_strict_and_legacy_modes(self):
        volumes = np.full(22, 1e-308)
        volumes[20] = 1e308
        frame = bars(np.arange(100.0, 122.0), volumes)

        strict = calculate_indicators(frame)
        legacy = calculate_indicators(frame, legacy_relative_volume_zero_denominator=True)

        self.assertTrue(pd.isna(strict.loc[20, "RELATIVE_VOLUME"]))
        self.assertTrue(pd.isna(legacy.loc[20, "RELATIVE_VOLUME"]))
        self.assertTrue(pd.isna(strict.loc[20, "REL_VOLUME"]))

    def test_adx_zero_directional_indicator_sum_is_zero(self):
        frame = bars(np.full(30, 100.0), np.full(30, 1000.0))
        frame["High"] = 101.0
        frame["Low"] = 99.0
        frame[["Open", "Close"]] = 100.0
        result = calculate_indicators(frame)

        self.assertEqual(result.loc[13, "PLUS_DI14"], 0.0)
        self.assertEqual(result.loc[13, "MINUS_DI14"], 0.0)
        self.assertEqual(result.loc[26, "ADX14"], 0.0)

    def test_supertrend_complete_bull_bear_bull_reversal(self):
        closes = [100.0] * 10 + [90.0, 85.0, 100.0]
        highs = [101.0] * 10 + [91.0, 86.0, 101.0]
        lows = [99.0] * 10 + [89.0, 84.0, 99.0]
        frame = bars(closes)
        frame["High"] = highs
        frame["Low"] = lows
        frame["Open"] = closes
        result = calculate_indicators(frame)

        # Hand-calculated Wilder ATR10 and prior-band transition sequence.
        np.testing.assert_allclose(
            result.loc[9:12, "SUPERTREND10_3"].to_numpy(),
            [94.0, 98.7, 94.63, 86.533],
            rtol=0,
            atol=1e-12,
        )
        np.testing.assert_array_equal(
            result.loc[9:12, "SUPERTREND_DIRECTION10_3"].to_numpy(),
            [1.0, -1.0, -1.0, 1.0],
        )

    def test_determinism_input_immutability_and_prefix_invariance(self):
        frame = bars(np.arange(100.0, 180.0))
        before = frame.copy(deep=True)
        full_a = calculate_indicators(frame)
        full_b = calculate_indicators(frame)
        pd.testing.assert_frame_equal(full_a, full_b)
        pd.testing.assert_frame_equal(frame, before)

        cutoff = 50
        truncated = calculate_indicators(frame.iloc[:cutoff + 1])
        perturbed = frame.copy()
        future = perturbed.index > cutoff
        perturbed.loc[future, ["Open", "High", "Low", "Close"]] += 5000.0
        perturbed.loc[future, "Volume"] *= 100.0
        changed = calculate_indicators(perturbed)
        for field in INDICATOR_SPECS:
            with self.subTest(field=field):
                expected = full_a.loc[cutoff, field]
                actual_truncated = truncated.loc[cutoff, field]
                actual_changed = changed.loc[cutoff, field]
                if pd.isna(expected):
                    self.assertTrue(pd.isna(actual_truncated))
                    self.assertTrue(pd.isna(actual_changed))
                else:
                    self.assertAlmostEqual(float(actual_truncated), float(expected), places=10)
                    self.assertAlmostEqual(float(actual_changed), float(expected), places=10)

    def test_scanner_profile_warmup_and_null_serialization(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data_dir = root / "data"
            data_dir.mkdir()
            frame = bars(np.arange(100.0, 105.0))
            frame.to_csv(data_dir / "TEST.NS.csv", index=False)
            calendar_path = root / "calendar.csv"
            calendar_hash = write_calendar(calendar_path, frame.Date)
            profile_path = root / "profile.json"
            profile_path.write_text(json.dumps(scan_profile({
                "id": "adx_available", "op": "gt",
                "left": {"field": "ADX14"}, "right": 0,
            })), encoding="utf-8")

            validated = load_profile(profile_path)
            self.assertEqual(validated["conditions"]["all"][0]["left"]["field"], "ADX14")
            result, manifest = run_scan(
                profile_path, data_dir, root / "out",
                cutoff_session=frame.Date.iloc[-1].strftime("%Y-%m-%d"),
                calendar_path=calendar_path, calendar_sha256=calendar_hash,
            )

        row = result.iloc[0]
        self.assertEqual(row.result_status, "INELIGIBLE")
        self.assertEqual(row.required_observations, 27)
        values = json.loads(row.indicator_values)
        self.assertIsNone(values["ADX14"])
        self.assertNotIn("NaN", row.indicator_values)
        self.assertNotIn("Infinity", row.indicator_values)
        self.assertIn("indicators.py", manifest["source_module_sha256"])
        self.assertTrue(manifest["indicator_implementation_version"])

    def test_scanner_uses_strict_relative_volume_for_zero_prior_average(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data_dir = root / "data"
            data_dir.mkdir()
            volumes = np.zeros(21)
            volumes[-1] = 1000.0
            frame = bars(np.arange(100.0, 121.0), volumes)
            frame.to_csv(data_dir / "TEST.NS.csv", index=False)
            calendar_path = root / "calendar.csv"
            calendar_hash = write_calendar(calendar_path, frame.Date)
            profile_path = root / "profile.json"
            profile_path.write_text(json.dumps(scan_profile({
                "id": "relative_volume", "op": "gt",
                "left": {"field": "RELATIVE_VOLUME"}, "right": 0,
            })), encoding="utf-8")

            result, _ = run_scan(
                profile_path, data_dir, root / "out",
                cutoff_session=frame.Date.iloc[-1].strftime("%Y-%m-%d"),
                calendar_path=calendar_path, calendar_sha256=calendar_hash,
            )

        row = result.iloc[0]
        self.assertEqual(row.result_status, "UNKNOWN_DATA")
        self.assertIsNone(json.loads(row.indicator_values)["RELATIVE_VOLUME"])

    def test_volume_based_fields_respect_price_only_policy(self):
        profile = scan_profile({
            "id": "cmf", "op": "gt", "left": {"field": "CMF20"}, "right": 0,
        })
        profile["zero_volume_policy"] = "allow_price_only"
        with self.assertRaises(ScanConfigError):
            from technical_scans.config import validate_profile
            validate_profile(profile)


if __name__ == "__main__":
    unittest.main()
