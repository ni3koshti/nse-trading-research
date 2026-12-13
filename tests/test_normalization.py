"""Offline tests for the NSE normalization policy."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest

import pandas as pd

MODULE_PATH = Path(__file__).resolve().parents[1] / "nse-trader" / "normalize_data.py"
spec = importlib.util.spec_from_file_location("nse_normalize_data", MODULE_PATH)
normalizer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(normalizer)


def _write_history(path, dates, *, zero_at=None, prices=None):
    rows = []
    for i, date in enumerate(dates):
        close = float(prices[i]) if prices else 100.0 + i
        volume = 0 if i == zero_at else 1000
        rows.append({"Date": date, "Open": close, "High": close + 1,
                     "Low": close - 1, "Close": close, "Volume": volume})
    pd.DataFrame(rows).to_csv(path, index=False)
    return pd.DataFrame(rows)


class NormalizationTests(unittest.TestCase):
  def setUp(self):
    import tempfile
    self.temp = tempfile.TemporaryDirectory()
    self.tmp_path = Path(self.temp.name)

  def tearDown(self):
    self.temp.cleanup()

  def test_holiday_exclusion_and_special_session_retention(self):
    source = self.tmp_path / "SAMPLE.NS.csv"
    dates = ["2026-01-14", "2026-01-15", "2026-01-16"]
    _write_history(source, dates)
    calendar = {pd.Timestamp(d) for d in ["2026-01-14", "2026-01-16", "2025-02-01"]}
    normalized, excluded = normalizer.normalize_file(
        source, calendar, {pd.Timestamp("2025-02-01"): "budget_special_session"})
    self.assertNotIn("2026-01-15", set(normalized.Date))
    self.assertEqual(excluded.Date.dt.strftime("%Y-%m-%d").tolist(), ["2026-01-15"])
    _write_history(source, ["2025-01-31", "2025-02-01", "2025-02-03"])
    normalized, excluded = normalizer.normalize_file(
        source, calendar, {pd.Timestamp("2025-02-01"): "budget_special_session"})
    row = normalized.loc[normalized.Date == "2025-02-01"].iloc[0]
    self.assertTrue(row.is_special_session)
    self.assertEqual(row.calendar_session_type, "budget_special_session")
    self.assertTrue(excluded.empty)


  def test_zero_volume_is_retained_but_not_counted_or_volume_eligible(self):
    source = self.tmp_path / "SAMPLE.NS.csv"
    _write_history(source, ["2025-01-30", "2025-01-31", "2025-02-03"], zero_at=1)
    dates = set(pd.to_datetime(["2025-01-30", "2025-01-31", "2025-02-03"]))
    normalized, _ = normalizer.normalize_file(source, dates, {})
    zero = normalized.loc[normalized.Volume == 0].iloc[0]
    self.assertTrue(zero.zero_volume_review)
    self.assertTrue(zero.valid_price_observation)
    self.assertFalse(zero.volume_signal_eligible)
    self.assertEqual(zero.valid_session_count, 2)
    self.assertEqual(normalized.Date.tolist(), ["2025-01-30", "2025-01-31", "2025-02-03"])


  def test_missing_dates_are_not_filled_and_are_reported(self):
    source = self.tmp_path / "SAMPLE.NS.csv"
    _write_history(source, ["2025-01-30", "2025-02-03"])
    calendar = set(pd.to_datetime(["2025-01-30", "2025-01-31", "2025-02-03"]))
    normalized, _ = normalizer.normalize_file(source, calendar, {})
    self.assertEqual(len(normalized), 2)
    self.assertNotIn("2025-01-31", set(normalized.Date))
    missing = calendar - set(pd.to_datetime(normalized.Date))
    self.assertEqual([d.strftime("%Y-%m-%d") for d in missing], ["2025-01-31"])


  def test_minimum_history_requires_252_valid_observations(self):
    source = self.tmp_path / "SAMPLE.NS.csv"
    dates = pd.bdate_range("2024-01-01", periods=253).strftime("%Y-%m-%d").tolist()
    _write_history(source, dates, zero_at=0)
    normalized, _ = normalizer.normalize_file(source, set(pd.to_datetime(dates)), {})
    self.assertEqual(int(normalized.valid_price_observation.sum()), 253)
    self.assertTrue(normalized.strategy_signal_eligible.any())
    self.assertEqual(normalized.loc[normalized.strategy_signal_eligible, "valid_session_count"].min(), 252)
    _write_history(source, dates[:251], zero_at=0)
    normalized, _ = normalizer.normalize_file(source, set(pd.to_datetime(dates)), {})
    self.assertEqual(int(normalized.valid_price_observation.sum()), 251)
    self.assertFalse(normalized.strategy_signal_eligible.any())


  def test_ohlc_passes_through_and_adjustment_remains_unverified(self):
    source = self.tmp_path / "SAMPLE.NS.csv"
    _write_history(source, ["2025-01-30"], prices=[101.25])
    original = pd.read_csv(source).iloc[0]
    normalized, _ = normalizer.normalize_file(source, {pd.Timestamp("2025-01-30")}, {})
    row = normalized.iloc[0]
    for column in ["Open", "High", "Low", "Close", "Volume"]:
        self.assertEqual(row[column], original[column])
    self.assertEqual(row.price_adjustment_status, "auto_adjust_requested_unverified")

  def test_nonfinite_ohlcv_is_invalid_and_flagged(self):
    source = self.tmp_path / "SAMPLE.NS.csv"
    frame = _write_history(source, ["2025-01-30", "2025-01-31", "2025-02-03"])
    frame.loc[1, "Close"] = float("inf")
    frame.to_csv(source, index=False)
    dates = set(pd.to_datetime(frame.Date))
    normalized, _ = normalizer.normalize_file(source, dates, {})
    invalid = normalized.loc[normalized.Date == "2025-01-31"].iloc[0]
    self.assertFalse(invalid.valid_price_observation)
    self.assertIn("NONFINITE_OHLCV", invalid.data_quality_flags)
    self.assertEqual(invalid.valid_session_count, 1)


if __name__ == "__main__":
  unittest.main()
