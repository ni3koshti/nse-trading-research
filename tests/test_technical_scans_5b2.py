"""Phase 5.0B.2 expression validation and evaluation tests."""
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

from technical_scans.compiler import compile_conditions
from technical_scans.config import ScanConfigError, validate_profile
from technical_scans.evaluator import (
    _condition_result,
    _operand_series,
    _requires_session_sequence,
    run_scan,
)


def leaf(identifier, op, left, right, **options):
    return {"id": identifier, "op": op, "left": left, "right": right, **options}


def profile(conditions, *, minimum=2):
    return {
        "schema_version": 1,
        "name": "phase_5b2_test",
        "version": "1.0",
        "minimum_valid_observations": minimum,
        "zero_volume_policy": "reject",
        "evaluation": {"mode": "completed_session"},
        "conditions": conditions,
    }


def history(n=40):
    dates = pd.bdate_range("2025-01-01", periods=n)
    close = np.linspace(100.0, 140.0, n)
    return pd.DataFrame({
        "Date": dates.strftime("%Y-%m-%d"),
        "Open": close - 0.25,
        "High": close + 1.0,
        "Low": close - 1.0,
        "Close": close,
        "Volume": np.full(n, 1000.0),
        "valid_price_observation": True,
        "valid_session_count": np.arange(1, n + 1),
        "data_quality_flags": "",
        "price_adjustment_status": "SYNTHETIC_TEST_ONLY",
    })


def write_calendar(path: Path, dates: pd.Series) -> str:
    pd.DataFrame({"Date": dates}).to_csv(path, index=False)
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TechnicalScansPhase5B2(unittest.TestCase):
    def test_nested_and_or_not_preserve_unknown_logic(self):
        frame = pd.DataFrame({"Close": [1.0, 2.0, np.nan], "EMA20": [1.0, 1.0, 1.0]})
        condition = compile_conditions({"all": [
            leaf("positive", "gt", {"field": "Close"}, 0),
            {"any": [
                leaf("above_ema", "gt", {"field": "Close"}, {"field": "EMA20"}),
                {"not": leaf("not_below_ema", "lte", {"field": "Close"}, {"field": "EMA20"})},
            ]},
        ]})
        self.assertEqual(_condition_result(condition, frame, 1)[0], "PASS")
        self.assertEqual(_condition_result(condition, frame, 0)[0], "FAIL")
        self.assertEqual(_condition_result(condition, frame, 2)[0], "UNKNOWN_DATA")

    def test_comparisons_and_inclusive_or_exclusive_ranges(self):
        frame = pd.DataFrame({"Close": [10.0, 5.0, 15.0, 20.0], "EMA20": [10.0] * 4})
        cases = [
            ("gt", 9.0, "PASS"), ("gte", 10.0, "PASS"),
            ("lt", 11.0, "PASS"), ("lte", 10.0, "PASS"),
            ("eq", 10.0, "PASS"), ("ne", 9.0, "PASS"),
            ("between", {"range": [10.0, 15.0]}, "PASS"),
            ("outside", {"range": [10.0, 15.0]}, "FAIL"),
        ]
        for op, right, expected in cases:
            with self.subTest(op=op):
                result = _condition_result(
                    compile_conditions(leaf("condition", op, {"field": "Close"}, right)),
                    frame, 0,
                )[0]
                self.assertEqual(result, expected)
        outside = compile_conditions(leaf("outside", "outside", {"field": "Close"},
                                           {"range": [10.0, 15.0]}))
        self.assertEqual(_condition_result(outside, frame, 1)[0], "PASS")
        with self.assertRaises(ScanConfigError):
            validate_profile(profile(leaf("bad_range", "between", {"field": "Close"},
                                          {"range": [15.0, 10.0]})))

    def test_indicator_comparison_historical_offsets_and_derived_values(self):
        frame = pd.DataFrame({
            "Close": [10.0, 12.0, 15.0, 20.0],
            "EMA20": [9.0, 10.0, 11.0, 12.0],
            "Volume": [100.0, 200.0, 300.0, 400.0],
        })
        condition = compile_conditions(leaf("moving_average", "gt",
                                             {"field": "Close"}, {"field": "EMA20"}))
        self.assertEqual(_condition_result(condition, frame, 3)[0], "PASS")
        offset = _operand_series({"field": "Close", "offset": 2}, frame)
        self.assertEqual(offset.iloc[3], 12.0)
        change = _operand_series({"pct_change": {"field": "Close", "period": 2}}, frame)
        self.assertAlmostEqual(change.iloc[3], 100.0 * (20.0 / 12.0 - 1.0))
        distance = _operand_series({"pct_distance": {"field": "Close", "reference": "EMA20"}}, frame)
        self.assertAlmostEqual(distance.iloc[3], 100.0 * (20.0 - 12.0) / 12.0)
        undefined = _operand_series({"pct_distance": {"field": "Close", "reference": "Volume"}},
                                    frame.assign(Volume=0.0))
        self.assertTrue(undefined.isna().all())
        raw_distance = compile_conditions(leaf(
            "raw_distance", "gt",
            {"pct_distance": {"field": "Close", "reference": "Volume"}}, 0,
        ))
        indicator_distance = compile_conditions(leaf(
            "indicator_distance", "gt",
            {"pct_distance": {"field": "Close", "reference": "EMA20"}}, 0,
        ))
        self.assertFalse(_requires_session_sequence(raw_distance))
        self.assertTrue(_requires_session_sequence(indicator_distance))

    def test_recent_crossovers_are_causal_and_report_completed_offsets(self):
        frame = pd.DataFrame({"Close": [1.0, 3.0, 2.0, 4.0], "EMA20": [2.0] * 4})
        condition = compile_conditions(leaf("cross", "crosses_above",
                                             {"field": "Close"}, {"field": "EMA20"},
                                             lookback=3))
        state, details = _condition_result(condition, frame, 3)
        self.assertEqual(state, "PASS")
        self.assertEqual(details[0]["crossed_session_offsets"], [2, 0])
        one_session = compile_conditions(leaf("cross", "crosses_above",
                                               {"field": "Close"}, {"field": "EMA20"}))
        self.assertEqual(_condition_result(one_session, frame, 3)[0], "PASS")
        frame.loc[2, "Close"] = np.nan
        self.assertEqual(_condition_result(one_session, frame, 3)[0], "UNKNOWN_DATA")
        with self.assertRaises(ScanConfigError):
            validate_profile(profile(leaf("cross", "crosses_below",
                                          {"field": "Close"}, {"field": "EMA20"},
                                          lookback=0)))

    def test_profile_validation_supports_registry_fields_and_rejects_unknowns(self):
        valid = profile({"all": [
            leaf("trend", "gt", {"field": "SMA50"}, {"field": "SMA200"}),
            leaf("band", "lt", {"field": "BB_PCT_B20"}, 0.2),
            leaf("stoch", "crosses_above", {"field": "STOCH_K14"},
                 {"field": "STOCH_D14_3"}),
            leaf("flow", "gt", {"field": "CMF20"}, 0),
        ]})
        validate_profile(valid)
        with self.assertRaises(ScanConfigError):
            validate_profile(profile(leaf("unknown", "gt", {"field": "MY_INDICATOR"}, 0)))

    def test_documented_screening_examples_validate_as_temporary_profiles(self):
        examples = {
            "momentum_breakout": {"all": [
                leaf("close_ema20", "gt", {"field": "Close"}, {"field": "EMA20"}),
                leaf("ema_trend", "gt", {"field": "EMA20"}, {"field": "EMA50"}),
                leaf("rsi_strength", "gt", {"field": "RSI14"}, 60),
                leaf("adx_strength", "gt", {"field": "ADX14"}, 20),
                leaf("volume", "gt", {"field": "RELATIVE_VOLUME"}, 1.5),
            ]},
            "trend_confirmation": {"all": [
                leaf("ema_trend", "gt", {"field": "EMA20"}, {"field": "EMA50"}),
                leaf("sma_trend", "gt", {"field": "SMA50"}, {"field": "SMA200"}),
                leaf("supertrend", "gt", {"field": "Close"}, {"field": "SUPERTREND10_3"}),
                leaf("adx_strength", "gt", {"field": "ADX14"}, 25),
            ]},
            "mean_reversion_candidate": {"all": [
                leaf("rsi_low", "lt", {"field": "RSI14"}, 35),
                leaf("lower_band", "lt", {"field": "Close"}, {"field": "BB_LOWER20_2"}),
                leaf("stochastic_cross", "crosses_above",
                     {"field": "STOCH_K14"}, {"field": "STOCH_D14_3"}),
            ]},
            "volume_accumulation": {"all": [
                leaf("money_flow", "gt", {"field": "CMF20"}, 0),
                leaf("obv_rising", "gt", {"field": "OBV"},
                     {"field": "OBV", "offset": 1}),
                leaf("volume", "gt", {"field": "RELATIVE_VOLUME"}, 1.5),
            ]},
        }
        with tempfile.TemporaryDirectory() as temp:
            for name, conditions in examples.items():
                with self.subTest(profile=name):
                    path = Path(temp) / f"{name}.json"
                    path.write_text(json.dumps(profile(conditions)), encoding="utf-8")
                    self.assertEqual(validate_profile(json.loads(path.read_text(encoding="utf-8")))[
                        "name"], "phase_5b2_test")

    def test_dynamic_reversed_range_is_unknown(self):
        frame = pd.DataFrame({"Close": [12.0], "EMA20": [15.0], "EMA50": [10.0]})
        condition = compile_conditions(leaf(
            "dynamic_range", "between", {"field": "Close"},
            {"range": [{"field": "EMA20"}, {"field": "EMA50"}]},
        ))
        state, details = _condition_result(condition, frame, 0)
        self.assertEqual(state, "UNKNOWN_DATA")
        self.assertEqual(details[0]["reason"], "INVALID_RANGE_BOUND_ORDER")

    def test_scan_output_is_json_safe_and_indicator_warmup_is_enforced(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data_dir = root / "data"
            data_dir.mkdir()
            frame = history()
            frame.to_csv(data_dir / "TEST.NS.csv", index=False)
            calendar = root / "calendar.csv"
            calendar_hash = write_calendar(calendar, frame["Date"])
            conditions = {"all": [
                leaf("adx", "gt", {"field": "ADX14"}, 0),
                {"not": leaf("impossible", "gt", {"field": "Close"}, 1e9)},
            ]}
            profile_path = root / "profile.json"
            profile_path.write_text(json.dumps(profile(conditions)), encoding="utf-8")
            result, manifest = run_scan(
                profile_path, data_dir, root / "output",
                cutoff_session=frame.Date.iloc[-1],
                calendar_path=calendar, calendar_sha256=calendar_hash,
            )
            row = result.iloc[0]
            self.assertEqual(row.result_status, "MATCHED")
            indicators = json.loads(row.indicator_values)
            conditions_json = json.loads(row.conditions)
            self.assertIsNone(indicators["SMA200"])
            self.assertEqual(conditions_json[0]["group"], "all")
            self.assertEqual(manifest["indicator_implementation_version"].split(";")[-1],
                             "expressions-v2")
            self.assertEqual(row.required_observations, 27)
            self.assertNotIn("NaN", row.indicator_values)
            self.assertNotIn("Infinity", row.conditions)
            written = json.loads((root / "output" / "run_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(written["source_module_sha256"], manifest["source_module_sha256"])

    def test_new_indicator_warmup_returns_ineligible_before_first_valid_adx(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data_dir = root / "data"
            data_dir.mkdir()
            frame = history(26)
            frame.to_csv(data_dir / "TEST.NS.csv", index=False)
            calendar = root / "calendar.csv"
            calendar_hash = write_calendar(calendar, frame["Date"])
            profile_path = root / "profile.json"
            profile_path.write_text(json.dumps(profile(
                leaf("adx", "gt", {"field": "ADX14"}, 0)
            )), encoding="utf-8")
            result, _ = run_scan(
                profile_path, data_dir, root / "output",
                cutoff_session=frame.Date.iloc[-1],
                calendar_path=calendar, calendar_sha256=calendar_hash,
            )
            self.assertEqual(result.iloc[0].result_status, "INELIGIBLE")
            self.assertEqual(result.iloc[0].required_observations, 27)

    def test_cutoff_scan_is_invariant_to_future_bar_perturbation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data_dir = root / "data"
            data_dir.mkdir()
            frame = history(45)
            source = data_dir / "TEST.NS.csv"
            frame.to_csv(source, index=False)
            calendar = root / "calendar.csv"
            calendar_hash = write_calendar(calendar, frame["Date"])
            profile_path = root / "profile.json"
            condition = leaf("trend", "gt", {"field": "Close"}, {"field": "EMA20"})
            profile_path.write_text(json.dumps(profile(condition)), encoding="utf-8")
            cutoff = frame.Date.iloc[34]
            first, _ = run_scan(profile_path, data_dir, root / "first",
                                cutoff_session=cutoff, calendar_path=calendar,
                                calendar_sha256=calendar_hash)
            frame.loc[35:, ["Open", "High", "Low", "Close"]] += 5000.0
            frame.to_csv(source, index=False)
            second, _ = run_scan(profile_path, data_dir, root / "second",
                                 cutoff_session=cutoff, calendar_path=calendar,
                                 calendar_sha256=calendar_hash)
            self.assertEqual(first.iloc[0].conditions, second.iloc[0].conditions)
            self.assertEqual(first.iloc[0].indicator_values, second.iloc[0].indicator_values)


if __name__ == "__main__":
    unittest.main()
