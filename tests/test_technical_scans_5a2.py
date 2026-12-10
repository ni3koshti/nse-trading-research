"""Phase 5.0A.2 data-integrity and manifest regression tests (offline/temp-only)."""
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

from technical_scans.config import ScanConfigError, load_profile, validate_operand, validate_profile
from technical_scans.evaluator import run_scan


def frame_for(dates=None, *, n=60):
    dates = list(dates or pd.bdate_range("2026-01-01", periods=n).strftime("%Y-%m-%d"))
    close = np.linspace(100.0, 150.0, len(dates))
    return pd.DataFrame({"Date": dates, "Open": close, "High": close + 1,
        "Low": close - 1, "Close": close, "Volume": np.full(len(dates), 1000.0),
        "valid_price_observation": True,
        "valid_session_count": np.arange(1, len(dates) + 1),
        "data_quality_flags": "", "price_adjustment_status": "TEST_RESEARCH_BASIS"})


def profile(condition=None, *, minimum=2, zero="reject"):
    return {"schema_version": 1, "name": "audit", "version": "1.0",
        "minimum_valid_observations": minimum, "zero_volume_policy": zero,
        "evaluation": {"mode": "completed_session"},
        "conditions": condition or {"all": [{"id": "close_positive", "op": "gt",
            "left": {"field": "Close"}, "right": 0}]}}


def write_inputs(root: Path, data: pd.DataFrame, prof: dict, *, name="ABC.NS"):
    data_dir = root / "data"
    data_dir.mkdir(exist_ok=True)
    source = data_dir / f"{name}.csv"
    data.to_csv(source, index=False)
    p = root / "profile.json"
    p.write_text(json.dumps(prof), encoding="utf-8")
    return data_dir, p, source


def write_calendar(root: Path, dates):
    p = root / "sessions.csv"
    pd.DataFrame({"Date": list(dates)}).to_csv(p, index=False)
    return p, hashlib.sha256(p.read_bytes()).hexdigest()


def run(root, data, prof=None, *, calendar_dates=None, universe=None, name="ABC.NS"):
    data_dir, p, source = write_inputs(root, data, prof or profile(), name=name)
    kwargs = {}
    if calendar_dates is not None:
        cp, ch = write_calendar(root, calendar_dates)
        kwargs = {"calendar_path": cp, "calendar_sha256": ch}
    if universe is not None:
        up = root / "universe.csv"
        universe.to_csv(up, index=False)
        kwargs["universe_path"] = up
    result, manifest = run_scan(p, data_dir, root / "out", cutoff_session=str(data.Date.iloc[-1]), **kwargs)
    return result, manifest, source


class Phase5A2Tests(unittest.TestCase):
    def test_one_row_simple_condition_is_ineligible(self):
        with tempfile.TemporaryDirectory() as td:
            one = frame_for(["2026-01-05"])
            result, _, _ = run(Path(td), one, profile(minimum=2))
            self.assertEqual(result.iloc[0].result_status, "INELIGIBLE")
            self.assertIn("INSUFFICIENT_VALID_HISTORY", result.iloc[0].data_quality_reason)

    def test_ema_warmup_is_enforced_even_when_profile_minimum_is_lower(self):
        with tempfile.TemporaryDirectory() as td:
            data = frame_for(n=30)
            cond = {"all": [{"id": "ema", "op": "gt", "left": {"field": "EMA50"}, "right": 0}]}
            result, _, _ = run(Path(td), data, profile(cond, minimum=2),
                               calendar_dates=data.Date.tolist())
            row = result.iloc[0]
            self.assertEqual(row.result_status, "INELIGIBLE")
            self.assertEqual(row.required_observations, 50)
            details = json.loads(row.conditions)
            self.assertEqual(details[-1]["status"], "UNKNOWN_DATA")
            self.assertIsNone(details[-1]["left_value"])

    def test_invalid_ohlc_and_nan_are_unknown_not_normal_results(self):
        for change in ({"High": 50.0}, {"Close": np.nan}):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as td:
                data = frame_for(n=4)
                for column, value in change.items(): data.loc[3, column] = value
                result, _, _ = run(Path(td), data)
                self.assertEqual(result.iloc[0].result_status, "UNKNOWN_DATA")
                self.assertGreater(int(result.iloc[0].invalid_observations), 0)

    def test_infinite_ohlcv_is_rejected_and_never_serialized(self):
        with tempfile.TemporaryDirectory() as td:
            data = frame_for(n=4)
            data.loc[3, ["Open", "High", "Low", "Close"]] = np.inf
            result, _, _ = run(Path(td), data)
            self.assertEqual(result.iloc[0].result_status, "UNKNOWN_DATA")
            self.assertNotIn("Infinity", result.iloc[0].conditions)
            json.loads(result.iloc[0].conditions)

    def test_missing_expected_session_blocks_historical_offset(self):
        with tempfile.TemporaryDirectory() as td:
            all_dates = ["2026-01-05", "2026-01-06", "2026-01-07"]
            data = frame_for([all_dates[0], all_dates[2]])
            condition = {"all": [{"id": "prev_close", "op": "gt",
                "left": {"field": "Close"}, "right": {"field": "Close", "offset": 1}}]}
            result, _, _ = run(Path(td), data, profile(condition, minimum=2), calendar_dates=all_dates)
            row = result.iloc[0]
            self.assertEqual(row.result_status, "UNKNOWN_DATA")
            self.assertEqual(row.missing_expected_sessions, 1)
            self.assertIn("2026-01-06", row.missing_session_dates)

    def test_offset_without_calendar_is_unknown(self):
        with tempfile.TemporaryDirectory() as td:
            data = frame_for(n=5)
            cond = {"all": [{"id": "prev", "op": "gt", "left": {"field": "Close"},
                              "right": {"field": "Close", "offset": 1}}]}
            result, _, _ = run(Path(td), data, profile(cond, minimum=2))
            self.assertEqual(result.iloc[0].result_status, "UNKNOWN_DATA")
            self.assertIn("SESSION_CALENDAR_REQUIRED", result.iloc[0].data_quality_reason)

    def test_duplicate_dates_and_malformed_dates_are_unknown(self):
        with tempfile.TemporaryDirectory() as td:
            data = frame_for(n=4)
            data = pd.concat([data, data.iloc[[-1]]], ignore_index=True)
            result, _, _ = run(Path(td), data)
            self.assertEqual(result.iloc[0].result_status, "UNKNOWN_DATA")
            self.assertIn("DUPLICATE_DATES", result.iloc[0].data_quality_reason)
        with tempfile.TemporaryDirectory() as td:
            data = frame_for(n=4)
            data.loc[0, "Date"] = "not-a-date"
            result, _, _ = run(Path(td), data)
            self.assertEqual(result.iloc[0].result_status, "UNKNOWN_DATA")
            self.assertIn("MALFORMED_DATES", result.iloc[0].data_quality_reason)

    def test_duplicate_canonical_symbol_aliases_are_unknown(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); data_dir = root / "data"; data_dir.mkdir()
            data = frame_for(n=4)
            data.to_csv(data_dir / "ABC.csv", index=False)
            data.to_csv(data_dir / "ABC.NS.csv", index=False)
            p = root / "p.json"; p.write_text(json.dumps(profile()), encoding="utf-8")
            result, _ = run_scan(p, data_dir, root / "out", cutoff_session=data.Date.iloc[-1])
            self.assertEqual(set(result.result_status), {"UNKNOWN_DATA"})
            self.assertTrue(result.data_quality_reason.str.contains("CANONICAL_SYMBOL_COLLISION").all())

    def test_zero_volume_policy_and_volume_confirmation(self):
        with tempfile.TemporaryDirectory() as td:
            data = frame_for(n=4); data.loc[3, "Volume"] = 0
            rejected, _, _ = run(Path(td), data, profile(zero="reject"))
            self.assertEqual(rejected.iloc[0].result_status, "INELIGIBLE")
            self.assertEqual(rejected.iloc[0].zero_volume_count, 1)
        with tempfile.TemporaryDirectory() as td:
            data = frame_for(n=4); data.loc[3, "Volume"] = 0
            allowed, _, _ = run(Path(td), data, profile(zero="allow_price_only"))
            self.assertEqual(allowed.iloc[0].result_status, "MATCHED")
            vol_profile = profile({"all": [{"id": "vol", "op": "gt",
                "left": {"field": "RELATIVE_VOLUME"}, "right": 1}]}, zero="allow_price_only")
            with self.assertRaises(ScanConfigError): validate_profile(vol_profile)

    def test_malformed_operand_and_operator_types_are_controlled(self):
        cases = [
            {"all": [{"id": "bad", "op": ["gt"], "left": {"field": "Close"}, "right": 0}]},
            {"all": [{"id": "bad", "op": "gt", "left": {"field": ["Close"]}, "right": 0}]},
        ]
        for condition in cases:
            with self.subTest(condition=condition), self.assertRaises(ScanConfigError):
                validate_profile(profile(condition))

    def test_numeric_literals_accept_integers_and_floats(self):
        self.assertEqual(validate_operand(7), {"literal": 7.0})
        self.assertEqual(validate_operand(1.25), {"literal": 1.25})

    def test_numeric_literals_reject_booleans_and_nonfinite_values(self):
        for value in (True, False, float("nan"), float("inf"), float("-inf")):
            with self.subTest(value=value), self.assertRaises(ScanConfigError):
                validate_operand(value)

    def test_oversized_integer_is_rejected_as_configuration_error(self):
        prof = profile({"all": [{"id": "large", "op": "gt",
            "left": {"field": "Close"}, "right": 10 ** 400}]})
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "large-number.json"
            path.write_text(json.dumps(prof), encoding="utf-8")
            with self.assertRaisesRegex(ScanConfigError, "must be finite"):
                load_profile(path)

    def test_numeric_conversion_errors_are_controlled(self):
        class InvalidFloat(float):
            def __float__(self):
                raise ValueError("invalid conversion")

        with self.assertRaisesRegex(ScanConfigError, "must be finite"):
            validate_operand(InvalidFloat(1.0))

    def test_nonfinite_constants_duplicate_json_keys_depth_and_size_are_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "bad.json"
            p.write_text('{"schema_version":1,"name":"x","version":"1",'
                '"minimum_valid_observations":2,"zero_volume_policy":"reject",'
                '"evaluation":{"mode":"completed_session"},"conditions":{"all":['
                '{"id":"x","op":"gt","left":{"field":"Close"},"right":NaN}]}}',
                encoding="utf-8")
            with self.assertRaises(ScanConfigError): load_profile(p)
            p.write_text('{"a":1,"a":2}', encoding="utf-8")
            with self.assertRaises(ScanConfigError): load_profile(p)
        deep = {"id": "x", "op": "gt", "left": {"field": "Close"}, "right": 0}
        for _ in range(8): deep = {"all": [deep]}
        with self.assertRaises(ScanConfigError): validate_profile(profile(deep))
        many = {"all": [{"id": str(i), "op": "gt", "left": {"field": "Close"}, "right": 0}
                         for i in range(101)]}
        with self.assertRaises(ScanConfigError): validate_profile(profile(many))

    def test_universe_filtering_hashes_and_missing_symbols(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); data_dir = root / "data"; data_dir.mkdir()
            data = frame_for(n=4); data.to_csv(data_dir / "ABC.NS.csv", index=False)
            data.to_csv(data_dir / "OTHER.NS.csv", index=False)
            p = root / "p.json"; p.write_text(json.dumps(profile()), encoding="utf-8")
            universe = pd.DataFrame({"Symbol": ["ABC", "MISSING"], "Yahoo Symbol": ["ABC.NS", "MISSING.NS"],
                                     "Company Name": ["ABC Ltd", "Missing Ltd"], "ISIN Code": ["IN0000000001", "IN0000000002"]})
            u = root / "u.csv"; universe.to_csv(u, index=False)
            one, m1 = run_scan(p, data_dir, root / "o1", cutoff_session=data.Date.iloc[-1], universe_path=u)
            self.assertEqual(set(one.symbol), {"ABC.NS", "MISSING"})
            self.assertEqual(one.loc[one.symbol.eq("MISSING"), "result_status"].iloc[0], "UNKNOWN_DATA")
            self.assertTrue(m1["universe_filter_applied"])
            self.assertIn("technical_scans/__init__.py", m1["source_module_sha256"])
            self.assertIn("technical_scans/cli.py", m1["source_module_sha256"])
            self.assertIn("numpy_version", m1)
            universe.loc[len(universe)] = ["OTHER", "OTHER.NS", "Other Ltd", "IN0000000003"]
            universe.to_csv(u, index=False)
            two, m2 = run_scan(p, data_dir, root / "o2", cutoff_session=data.Date.iloc[-1], universe_path=u)
            self.assertNotEqual(m1["universe_file_sha256"], m2["universe_file_sha256"])
            self.assertNotEqual(m1["canonical_universe_sha256"], m2["canonical_universe_sha256"])
            self.assertIn("OTHER.NS", set(two.symbol))

    def test_identical_inputs_are_deterministic_and_profile_hash_changes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); data = frame_for(n=4)
            d, p, src = write_inputs(root, data, profile())
            a, ma = run_scan(p, d, root / "a", cutoff_session=data.Date.iloc[-1])
            b, mb = run_scan(p, d, root / "b", cutoff_session=data.Date.iloc[-1])
            self.assertTrue(a.equals(b)); self.assertEqual(ma, mb)
            changed = profile({"all": [{"id": "close", "op": "gt", "left": {"field": "Close"}, "right": -1}]})
            p.write_text(json.dumps(changed), encoding="utf-8")
            _, mc = run_scan(p, d, root / "c", cutoff_session=data.Date.iloc[-1])
            self.assertNotEqual(ma["configuration_sha256"], mc["configuration_sha256"])
            self.assertEqual(ma["data_snapshot_sha256"][src.name], hashlib.sha256(src.read_bytes()).hexdigest())
            data.loc[data.index[-1], "Close"] += 1
            data.to_csv(src, index=False)
            _, md = run_scan(p, d, root / "d", cutoff_session=data.Date.iloc[-1])
            self.assertNotEqual(ma["data_snapshot_sha256"][src.name], md["data_snapshot_sha256"][src.name])


if __name__ == "__main__":
    unittest.main()

