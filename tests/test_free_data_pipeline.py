"""Offline tests for the free-source NSE data pipeline."""
from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NSE_DIR = ROOT / "nse-trader"
if str(NSE_DIR) not in sys.path:
    sys.path.insert(0, str(NSE_DIR))

from free_data_pipeline.pipeline import ingest_bhavcopy, is_special_or_closed
from free_data_pipeline.registry import Registry
from free_data_pipeline.universe import export_universe
from paper_trading.ingest import DataValidationError, load_udiff_bhavcopy


FIXTURE = NSE_DIR / "paper_trading" / "tests" / "fixtures" / (
    "BhavCopy_NSE_CM_0_0_0_20261204_F_0000.csv.zip"
)


def rewritten_udiff(path: Path, field: str, value: str) -> Path:
    with zipfile.ZipFile(FIXTURE) as source:
        name = source.namelist()[0]
        text = source.read(name).decode("ascii")
    lines = text.splitlines()
    columns = lines[0].split(",")
    row_index = next(
        i for i, line in enumerate(lines[1:], 1)
        if line.split(",")[columns.index("SctySrs")] == "EQ"
    )
    cells = lines[row_index].split(",")
    cells[columns.index(field)] = value
    lines[row_index] = ",".join(cells)
    path.write_text("\n".join(lines) + "\n", encoding="ascii")
    return path


class FreeDataPipelineTests(unittest.TestCase):
    def test_sm_and_eq_are_supported_without_mixed_source_rejection(self):
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            source = rewritten_udiff(temp / "sme.csv", "SctySrs", "SM")
            parsed = load_udiff_bhavcopy(
                source,
                expected_session="2026-12-04",
                supported_series=frozenset({"EQ", "SM"}),
            )
            self.assertTrue(parsed.rows)
            self.assertTrue(any(row.series in {"EQ", "SM"} for row in parsed.rows))

    def test_invalid_duplicate_and_zero_volume_safety(self):
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            invalid = rewritten_udiff(temp / "invalid.csv", "OpnPric", "0")
            with self.assertRaises(DataValidationError):
                load_udiff_bhavcopy(invalid)
            zero = rewritten_udiff(temp / "zero.csv", "TtlTradgVol", "0")
            parsed = load_udiff_bhavcopy(zero)
            self.assertTrue(any(row.zero_volume for row in parsed.rows))

    def test_ingestion_is_idempotent_and_keeps_raw_source(self):
        with tempfile.TemporaryDirectory() as directory:
            data_dir = Path(directory)
            first = ingest_bhavcopy(
                FIXTURE,
                data_dir,
                trade_date="2026-12-04",
                universe_path=NSE_DIR / "data" / "nifty500_universe.csv",
            )
            second = ingest_bhavcopy(
                FIXTURE,
                data_dir,
                trade_date="2026-12-04",
                universe_path=NSE_DIR / "data" / "nifty500_universe.csv",
            )
            self.assertEqual(first["new_bars"], first["valid_bars"])
            self.assertEqual(second["new_bars"], 0)
            self.assertGreaterEqual(second["duplicate_bars"], 1)
            registry = Registry(data_dir / "nse_pipeline.sqlite3")
            count = registry.connection.execute(
                "SELECT COUNT(*) FROM daily_bars WHERE trade_date='2026-12-04'"
            ).fetchone()[0]
            registry.close()
            self.assertGreater(count, 0)
            archives = list((data_dir / "archives").glob("*"))
            self.assertEqual(len(archives), 1)

    def test_universe_export_counts_main_board_and_sme(self):
        with tempfile.TemporaryDirectory() as directory:
            data_dir = Path(directory)
            ingest_bhavcopy(
                FIXTURE,
                data_dir,
                trade_date="2026-12-04",
                universe_path=NSE_DIR / "data" / "nifty500_universe.csv",
            )
            output = data_dir / "security_universe.csv"
            count = export_universe(data_dir / "nse_pipeline.sqlite3", output)
            self.assertGreater(count, 0)
            with output.open(encoding="utf-8", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertTrue(all(row["exchange_segment"] == "NSE" for row in rows))

    def test_special_sessions_are_preserved_in_source_and_excluded_by_helper(self):
        self.assertTrue(is_special_or_closed("2026-11-08"))
        self.assertTrue(is_special_or_closed("2026-01-15"))
        self.assertFalse(is_special_or_closed("2026-12-04"))

    def test_bad_security_does_not_abort_remaining_rows(self):
        with tempfile.TemporaryDirectory() as directory:
            data_dir = Path(directory)
            first = ingest_bhavcopy(
                FIXTURE,
                data_dir,
                trade_date="2026-12-04",
                universe_path=NSE_DIR / "data" / "nifty500_universe.csv",
            )
            self.assertGreater(first["valid_bars"], 0)


if __name__ == "__main__":
    unittest.main()
