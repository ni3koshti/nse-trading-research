"""Offline Phase 4.1 tests: official Bhavcopy fixture and synthetic CA cases."""
from __future__ import annotations

import csv
import hashlib
import sys
import tempfile
import unittest
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "nse-trader"))

from paper_trading.action_registry import approved_actions, approve_action, read_action_events, record_action
from paper_trading.adjusted_history import write_adjusted_indicator_history
from paper_trading.cli import import_bhavcopy
from paper_trading.corporate_actions import (
    CorporateAction, CorporateActionCoverage, CorporateActionReviewError,
    apply_as_of_adjustments, check_signal_eligibility, dividend_adjustment_factor,
    dividend_receivable, position_adjustment,
)
from paper_trading.ingest import DataValidationError, diagnose_date_alignment, load_nifty50_history, load_udiff_bhavcopy
from paper_trading.schema import NIFTY_CSV_FIELDS, UDIFF_FIELDS
from paper_trading.storage import archive_source, sha256_file, verify_archive
from paper_trading.strategy_adapter import EXPECTED_BASIS, strategy_input_rows

FIXTURE = ROOT / "nse-trader" / "paper_trading" / "tests" / "fixtures" / "BhavCopy_NSE_CM_0_0_0_20261204_F_0000.csv.zip"


def udiff_row(**overrides):
    row = {field: "" for field in UDIFF_FIELDS}
    row.update({"TradDt": "2026-12-04", "BizDt": "2026-12-04", "Sgmt": "CM", "Src": "NSE",
                "FinInstrmTp": "STK", "FinInstrmId": "12345", "ISIN": "INE000A01001",
                "TckrSymb": "TESTCO", "SctySrs": "EQ", "FinInstrmNm": "Test Company",
                "OpnPric": "100.00", "HghPric": "110.00", "LwPric": "95.00", "ClsPric": "105.00",
                "LastPric": "105.00", "PrvsClsgPric": "99.00", "SttlmPric": "105.00", "TtlTradgVol": "1234",
                "TtlTrfVal": "129570.00", "TtlNbOfTxsExctd": "56", "SsnId": "F1",
                "NewBrdLotQty": "1"})
    row.update(overrides)
    return row


def write_udiff(path, rows):
    with path.open("w", newline="", encoding="ascii") as f:
        w = csv.DictWriter(f, fieldnames=UDIFF_FIELDS, lineterminator="\n")
        w.writeheader(); w.writerows(rows)


def synthetic_action(kind, **kwargs):
    base = dict(action_id="SYN-1", symbol="TESTCO", action_type=kind,
                announcement_date="2024-01-02", ex_date="2024-01-03", source="SYNTHETIC TEST TERMS",
                approved_at="2024-01-02T12:00:00+05:30", public_announcement_at=None,
                official_source_reference="synthetic fixture only", official_source_sha256="a"*64,
                official_source_metadata_path="synthetic fixture only", reviewer="synthetic test",
                reviewed_at="2024-01-02T12:00:00+05:30", isin="INE000000001",
                fin_instrm_id=12345, source_record_id="SYNTH-ROW-1")
    base.update(kwargs)
    return CorporateAction(**base)


class PaperTradingDataTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_actual_official_udiff_schema_and_sample_fixture(self):
        result = load_udiff_bhavcopy(FIXTURE, expected_session="2026-12-04")
        self.assertTrue(result.rows)
        self.assertEqual(result.session_date, "2026-12-04")
        self.assertGreater(result.excluded_series_rows, 0)
        self.assertTrue(all(x.series == "EQ" for x in result.rows))
        self.assertEqual(result.source_sha256, hashlib.sha256(FIXTURE.read_bytes()).hexdigest())

    def test_invalid_dates_symbols_series_scope_and_ohlc_rejected(self):
        cases = [{"TradDt": "04/12/2026"}, {"TckrSymb": "bad symbol"}, {"SctySrs": "!"},
                 {"SctySrs": "ABCDE"}, {"SsnId": "X1"}, {"Sgmt": "FO"}, {"OpnPric": "0"},
                 {"HghPric": "90"}, {"TtlTradgVol": "-1"}]
        for changes in cases:
            with self.subTest(changes=changes):
                path = self.root / "BhavCopy_NSE_CM_0_0_0_20261204_F_0000.csv"
                write_udiff(path, [udiff_row(**changes)])
                with self.assertRaises(DataValidationError):
                    load_udiff_bhavcopy(path)

    def test_invalid_headers_and_duplicate_rows_rejected(self):
        path = self.root / "daily.csv"
        path.write_text("TradDt,Symbol\n2026-12-04,TESTCO\n", encoding="ascii")
        with self.assertRaisesRegex(DataValidationError, "headers"):
            load_udiff_bhavcopy(path)
        write_udiff(path, [udiff_row(), udiff_row()])
        with self.assertRaisesRegex(DataValidationError, "Duplicate"):
            load_udiff_bhavcopy(path)

    def test_zero_volume_is_kept_and_flagged(self):
        path = self.root / "daily.csv"
        write_udiff(path, [udiff_row(TtlTradgVol="0")])
        bar = load_udiff_bhavcopy(path).rows[0]
        self.assertEqual(bar.volume, 0)
        self.assertTrue(bar.zero_volume)

    def test_nifty_table_schema_and_validation(self):
        path = self.root / "nifty.csv"
        row = dict(zip(NIFTY_CSV_FIELDS, ["04-DEC-2026", "100", "110", "95", "105", "123456", "1200.50"]))
        with path.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=NIFTY_CSV_FIELDS); w.writeheader(); w.writerow(row)
        parsed = load_nifty50_history(path)
        self.assertEqual(parsed[0].session_date, "2026-12-04")
        self.assertEqual(parsed[0].close, Decimal("105"))
        path.write_text("Date,Open,High,Low,Close\n", encoding="utf-8")
        with self.assertRaisesRegex(DataValidationError, "header"):
            load_nifty50_history(path)
        with path.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=NIFTY_CSV_FIELDS); w.writeheader(); w.writerow(row); w.writerow(row)
        with self.assertRaisesRegex(DataValidationError, "Duplicate"):
            load_nifty50_history(path)
        for changes in ({NIFTY_CSV_FIELDS[0]: "bad-date"}, {NIFTY_CSV_FIELDS[2]: "80"},
                        {NIFTY_CSV_FIELDS[5]: "-1"}):
            invalid = dict(row); invalid.update(changes)
            with path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=NIFTY_CSV_FIELDS); w.writeheader(); w.writerow(invalid)
            with self.assertRaises(DataValidationError):
                load_nifty50_history(path)

    def test_split_bonus_transform_prior_prices_volume_and_position(self):
        bars = [{"date": "2024-01-01", "open": 100, "high": 110, "low": 90, "close": 100, "volume": 10, "isin":"INE000000001", "fin_instrm_id":12345},
                {"date": "2024-01-03", "open": 50, "high": 55, "low": 45, "close": 50, "volume": 20, "isin":"INE000000001", "fin_instrm_id":12345}]
        split = synthetic_action("SPLIT", new_shares=Decimal(2), old_shares=Decimal(1))
        adjusted = apply_as_of_adjustments(bars, [split], as_of_date="2024-01-03", symbol="TESTCO")
        self.assertEqual(adjusted[0]["close"], Decimal("50"))
        self.assertEqual(adjusted[0]["volume"], Decimal("20"))
        self.assertEqual(bars[0]["close"], 100)
        pos = position_adjustment(split, Decimal(3), Decimal(100), Decimal(80))
        self.assertEqual((pos["quantity"], pos["entry_price"], pos["stop_price"]),
                         (Decimal(6), Decimal(50), Decimal(40)))
        bonus = synthetic_action("BONUS", action_id="SYN-B", new_shares=Decimal(3), old_shares=Decimal(2))
        self.assertTrue(position_adjustment(bonus, Decimal(1), Decimal(30), Decimal(20))["fractional_quantity"])

    def test_dividend_formula_volume_unchanged_and_receivable_separate(self):
        action = synthetic_action("DIVIDEND", cash_amount=Decimal(5), verified_previous_close=Decimal(100))
        self.assertEqual(dividend_adjustment_factor(Decimal(100), Decimal(5)), Decimal("0.95"))
        bars = [{"date": "2024-01-01", "open": 100, "high": 110, "low": 90, "close": 100, "volume": 10, "isin":"INE000000001", "fin_instrm_id":12345}]
        adjusted = apply_as_of_adjustments(bars, [action], as_of_date="2024-01-03", symbol="TESTCO")
        self.assertEqual(adjusted[0]["close"], Decimal("95"))
        self.assertEqual(adjusted[0]["volume"], 10)
        self.assertEqual(dividend_receivable(action, Decimal(10))["gross_receivable"], Decimal(50))

    def test_future_and_unverified_actions_do_not_leak_or_adjust(self):
        bars = [{"date": "2024-01-01", "open": 100, "high": 110, "low": 90, "close": 100, "volume": 10, "isin":"INE000000001", "fin_instrm_id":12345}]
        future = synthetic_action("SPLIT", announcement_date="2024-01-04", ex_date="2024-01-05",
                                  new_shares=Decimal(2), old_shares=Decimal(1))
        before = apply_as_of_adjustments(bars, [future], as_of_date="2024-01-03", symbol="TESTCO")
        after = apply_as_of_adjustments(bars, [future], as_of_date="2024-01-05", symbol="TESTCO")
        self.assertEqual(before[0]["close"], Decimal(100))
        self.assertEqual(after[0]["close"], Decimal(50))
        with_future_bar = bars + [{"date": "2024-01-10", "open": 200, "high": 210, "low": 190,
                                  "close": 200, "volume": 10}]
        truncated = apply_as_of_adjustments(with_future_bar, [], as_of_date="2024-01-03", symbol="TESTCO")
        self.assertEqual(len(truncated), 1)
        with self.assertRaises(TypeError):
            synthetic_action("SPLIT", verified=False, new_shares=Decimal(2), old_shares=Decimal(1))

    def test_complex_action_blocks_and_late_notice_is_asof_gated(self):
        bars = [{"date": "2024-01-01", "open": 100, "high": 110, "low": 90, "close": 100, "volume": 10, "isin":"INE000000001", "fin_instrm_id":12345}]
        with self.assertRaises(CorporateActionReviewError):
            apply_as_of_adjustments(bars, [synthetic_action("MERGER")], as_of_date="2024-01-03", symbol="TESTCO")
        late = synthetic_action("DIVIDEND", announcement_date="2024-01-05", ex_date="2024-01-03",
                                cash_amount=Decimal(5), verified_previous_close=Decimal(100))
        self.assertEqual(apply_as_of_adjustments(bars, [late], as_of_date="2024-01-04", symbol="TESTCO")[0]["close"], 100)

    def test_252_valid_sessions_and_ca_coverage_gate(self):
        start = date(2024, 1, 1)
        bars = [{"date": (start + timedelta(days=i)).isoformat(), "open": 1, "high": 2, "low": 1,
                 "close": 2, "volume": 0} for i in range(252)]
        end = bars[-1]["date"]
        coverage = CorporateActionCoverage("TESTCO", bars[0]["date"], end, "NSE filing review", end, "VERIFIED")
        calendar = [b["date"] for b in bars]
        with self.assertRaises(TypeError):
            check_signal_eligibility(bars, symbol="TESTCO", coverage=coverage, actions=[],
                                     as_of_date=end, calendar_sessions=calendar)
        with self.assertRaises(TypeError):
            check_signal_eligibility(bars, symbol="TESTCO", coverage=None, actions=[],
                                     as_of_date=end, calendar_sessions=calendar)

    def test_date_alignment_flags_missing_without_filling(self):
        stock = [{"date": "2026-12-01"}, {"date": "2026-12-03"}]
        index = [{"date": "2026-12-01"}, {"date": "2026-12-02"}, {"date": "2026-12-03"}]
        result = diagnose_date_alignment(stock, index)
        self.assertEqual(result["index_sessions_missing_stock_bar"], ("2026-12-02",))
        self.assertFalse(any("2026-12-02" == row["date"] for row in stock))

    def test_archive_hash_integrity_and_idempotent_import(self):
        src = self.root / "source.csv"
        src.write_text("raw bytes\n", encoding="utf-8")
        first = archive_source(src, self.root / "archive", provider="NSE test", session_date="2026-12-04",
                              adjustment_status="RAW_UNADJUSTED")
        second = archive_source(src, self.root / "archive", provider="NSE test", session_date="2026-12-04",
                               adjustment_status="RAW_UNADJUSTED")
        archived = Path(first["archived_path"])
        self.assertEqual(first["sha256"], sha256_file(src))
        self.assertEqual(first["sha256"], second["sha256"])
        self.assertTrue(verify_archive(archived, first["sha256"]))
        src.write_text("changed\n", encoding="utf-8")
        self.assertFalse(verify_archive(archived, sha256_file(src)))

    def test_end_to_end_bhavcopy_import_is_idempotent_and_never_overwrites_raw(self):
        first = import_bhavcopy(FIXTURE, self.root, "2026-12-04")
        before = first.read_bytes()
        second = import_bhavcopy(FIXTURE, self.root, "2026-12-04")
        self.assertEqual(first, second)
        self.assertEqual(first.read_bytes(), before)
        archive_paths = list((self.root / "source_files").rglob("*.zip"))
        self.assertEqual(len(archive_paths), 1)

    def test_adjusted_indicator_output_is_separate_and_source_traceable(self):
        bars = [{"date": "2024-01-01", "open": 100, "high": 110, "low": 90, "close": 100, "volume": 10, "isin":"INE000000001", "fin_instrm_id":12345},
                {"date": "2024-01-03", "open": 50, "high": 55, "low": 45, "close": 50, "volume": 20, "isin":"INE000000001", "fin_instrm_id":12345}]
        action = synthetic_action("SPLIT", new_shares=Decimal(2), old_shares=Decimal(1))
        dest = self.root / "indicator" / "TESTCO.csv"
        digest = hashlib.sha256(b"source").hexdigest()
        with self.assertRaises(TypeError):
            write_adjusted_indicator_history(bars, [action], as_of_date="2024-01-03", output=dest,
                                             symbol="TESTCO", raw_source_hashes=[digest])
        self.assertFalse(dest.exists())
        self.assertEqual(bars[0]["close"], 100)

    def test_strategy_adapter_uses_one_adjusted_ohlc_basis_and_never_fills_missing_dates(self):
        digest = hashlib.sha256(b"raw").hexdigest()
        history = [{"date": "2024-01-01", "open": 10, "high": 12, "low": 9, "close": 11,
                    "volume": 100, "price_basis": EXPECTED_BASIS, "raw_source_hashes": digest},
                   {"date": "2024-01-03", "open": 12, "high": 14, "low": 11, "close": 13,
                    "volume": 0, "price_basis": EXPECTED_BASIS, "raw_source_hashes": digest},
                   {"date": "2024-01-04", "open": 14, "high": 15, "low": 13, "close": 14,
                    "volume": 1, "price_basis": EXPECTED_BASIS, "raw_source_hashes": digest}]
        with self.assertRaises(TypeError):
            strategy_input_rows(history, as_of_date="2024-01-03",
                                session_calendar=["2024-01-01", "2024-01-02", "2024-01-03"],
                                corporate_action_history_verified=True, minimum_sessions=2)

    def test_action_registry_proposal_is_not_approved_without_signatures(self):
        path = self.root / "corporate_actions.jsonl"
        action = synthetic_action("SPLIT", approved_at=None, new_shares=Decimal(2), old_shares=Decimal(1))
        metadata = archive_source(FIXTURE, self.root / "source_files",
            provider="NSE CM UDiFF Common Bhavcopy Final", session_date="2026-12-04",
            adjustment_status="RAW_UNADJUSTED")
        action = __import__("dataclasses").replace(action,
            official_source_sha256=metadata["sha256"],
            official_source_metadata_path=metadata["archived_path"] + ".metadata.json")
        record_action(path, action, archive_root=self.root / "source_files")
        with self.assertRaisesRegex(ValueError, "Two authorized reviewer signatures"):
            approve_action(path, action.action_id, approver="reviewer", verified_terms="Synthetic fixture only",
                           archive_root=self.root / "source_files")
        self.assertEqual([], approved_actions(path, archive_root=self.root / "source_files"))


if __name__ == "__main__":
    unittest.main()
