import csv
import os
import tempfile
import unittest

import pandas as pd

from _load import load


dq = load("nse-trader", "data_quality")


class DataQuality(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.history = os.path.join(self.root, "history")
        os.makedirs(self.history)
        self.universe = os.path.join(self.root, "universe.csv")
        self.index = os.path.join(self.history, "NIFTY50.csv")
        self.stock = os.path.join(self.history, "TEST.NS.csv")
        self.dates = pd.bdate_range("2025-01-01", periods=8)
        self._write(self.universe, pd.DataFrame([{"Symbol": "TEST", "Yahoo Symbol": "TEST.NS"}]))
        self._write(self.index, self._bars(self.dates))
        self._write(self.stock, self._bars(self.dates))

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def _write(path, df):
        df.to_csv(path, index=False)

    @staticmethod
    def _bars(dates):
        return pd.DataFrame({"Date": dates, "Open": 100.0, "High": 102.0,
                             "Low": 99.0, "Close": 101.0, "Volume": 1000})

    def issues(self):
        rows = dq.validate(self.universe, self.history, self.index)
        return {row["issue"]: row for row in rows}, rows

    def test_reports_missing_reference_session_and_duplicate_date(self):
        df = pd.read_csv(self.stock)
        df = df.drop(index=2)
        df = pd.concat([df, df.iloc[[0]]], ignore_index=True)
        self._write(self.stock, df)
        issues, _ = self.issues()
        self.assertIn("MISSING_INDEX_SESSION", issues)
        self.assertIn("DUPLICATE_DATE", issues)
        self.assertEqual(issues["MISSING_INDEX_SESSION"]["count"], 1)

    def test_reports_missing_values_invalid_ohlc_and_bad_prices_or_volume(self):
        df = pd.read_csv(self.stock)
        df.loc[0, "Close"] = float("nan")
        df.loc[1, "High"] = 90
        df.loc[2, "Open"] = 0
        df.loc[3, "Volume"] = -1
        df.loc[4, "Volume"] = 0
        self._write(self.stock, df)
        issues, _ = self.issues()
        self.assertIn("MISSING_OHLCV", issues)
        self.assertIn("INVALID_OHLC_RELATIONSHIP", issues)
        self.assertIn("NONPOSITIVE_PRICE", issues)
        self.assertIn("NEGATIVE_VOLUME", issues)
        self.assertIn("ZERO_VOLUME_REVIEW", issues)

    def test_reports_nonfinite_ohlcv_values(self):
        df = pd.read_csv(self.stock)
        df.loc[0, "Close"] = float("inf")
        df["Volume"] = df["Volume"].astype(float)
        df.loc[1, "Volume"] = float("-inf")
        self._write(self.stock, df)
        issues, _ = self.issues()
        self.assertIn("NONFINITE_OHLCV", issues)
        self.assertEqual(issues["NONFINITE_OHLCV"]["count"], 2)

    def test_reports_large_movements_and_insufficient_history(self):
        df = pd.read_csv(self.stock)
        df.loc[1, ["Open", "High", "Low", "Close"]] = [140, 150, 130, 145]
        self._write(self.stock, df)
        issues, _ = self.issues()
        self.assertIn("LARGE_CLOSE_MOVE_REVIEW", issues)
        self.assertIn("LARGE_OPEN_GAP_REVIEW", issues)
        self.assertIn("INSUFFICIENT_HISTORY", issues)

    def test_reports_file_inventory_and_adjustment_provenance_limit(self):
        os.remove(self.stock)
        issues, _ = self.issues()
        self.assertIn("MISSING_HISTORY_FILE", issues)
        self._write(self.stock, self._bars(self.dates))
        issues, _ = self.issues()
        self.assertIn("ADJUSTED_OHLC_CONFIGURATION", issues)
        self.assertIn("cannot be independently verified", issues["ADJUSTED_OHLC_CONFIGURATION"]["details"])

    def test_report_writer_creates_csv_and_summary_without_touching_source(self):
        with open(self.stock, "rb") as fh:
            before = fh.read()
        rows = dq.validate(self.universe, self.history, self.index)
        csv_path = os.path.join(self.root, "reports", "data_quality_report.csv")
        summary_path = os.path.join(self.root, "reports", "data_quality_summary.txt")
        dq.write_report(csv_path, summary_path, rows)
        with open(csv_path, newline="", encoding="utf-8") as fh:
            report = list(csv.DictReader(fh))
        self.assertTrue(report)
        with open(summary_path, encoding="utf-8") as fh:
            self.assertIn("NIFTY50.csv", fh.read())
        with open(self.stock, "rb") as fh:
            self.assertEqual(before, fh.read())


if __name__ == "__main__":
    unittest.main()
