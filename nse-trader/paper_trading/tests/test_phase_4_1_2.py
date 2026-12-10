"""Offline regressions. Corporate-action examples below are synthetic."""
from __future__ import annotations

import csv
import json
import shutil
import sys
import tempfile
import unittest
import zipfile
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from paper_trading.cli import import_bhavcopy, import_nifty
from paper_trading.corporate_actions import (
    CorporateAction, CorporateActionReviewError, apply_as_of_adjustments,
    check_signal_eligibility, dividend_adjustment_factor,
)
from paper_trading.ingest import (DataValidationError, diagnose_date_alignment,
                                 load_nifty50_history, load_udiff_bhavcopy)
from paper_trading.provenance import _verified_evidence_record, signal_eligibility
from paper_trading.storage import (archive_source, approve_official_source,
                                   sha256_file, verify_archived_source)


FIXTURES = Path(__file__).parent / "fixtures"
UDIFF = next(FIXTURES.glob("BhavCopy*.zip"))
NIFTY = FIXTURES / "official_nse_nifty50_2025-12-07_to_2026-12-07.csv"


def rewritten_udiff(tmp: Path, field: str, value: str) -> Path:
    with zipfile.ZipFile(UDIFF) as source:
        name = source.namelist()[0]
        text = source.read(name).decode("ascii")
    lines = text.splitlines()
    cols = lines[0].split(",")
    idx = cols.index(field)
    row_idx = next(i for i, line in enumerate(lines[1:], 1)
                   if line.split(",")[cols.index("SctySrs")] == "EQ")
    cells = lines[row_idx].split(",")
    cells[idx] = value
    lines[row_idx] = ",".join(cells)
    p = tmp / "mutated.csv"
    p.write_text("\n".join(lines) + "\n", encoding="ascii")
    return p


class VerifiedUdiffTests(unittest.TestCase):
    def test_actual_official_udiff_schema_and_data(self):
        result = load_udiff_bhavcopy(UDIFF, expected_session="2026-12-04")
        self.assertGreater(len(result.rows), 2500)
        self.assertEqual(result.rows[0].source_sha256, sha256_file(UDIFF))
        self.assertTrue(result.rows[0].isin.startswith("INE"))

    def test_missing_or_invalid_bizdt_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = rewritten_udiff(Path(d), "BizDt", "")
            with self.assertRaisesRegex(DataValidationError, "BizDt"):
                load_udiff_bhavcopy(p)
            p = rewritten_udiff(Path(d), "BizDt", "2026-13-04")
            with self.assertRaises(DataValidationError):
                load_udiff_bhavcopy(p)

    def test_missing_or_invalid_sttlmpric_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = rewritten_udiff(Path(d), "SttlmPric", "")
            with self.assertRaisesRegex(DataValidationError, "SttlmPric|BizDt"):
                load_udiff_bhavcopy(p)
            p = rewritten_udiff(Path(d), "SttlmPric", "0")
            with self.assertRaises(DataValidationError):
                load_udiff_bhavcopy(p)

    def test_caller_digest_mismatch_rejected(self):
        with self.assertRaisesRegex(DataValidationError, "does not match"):
            load_udiff_bhavcopy(UDIFF, source_sha256="0" * 64)

    def test_zip_with_ambiguous_csv_members_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "ambiguous.zip"
            with zipfile.ZipFile(path, "w") as zf:
                with zipfile.ZipFile(UDIFF) as source:
                    content = source.read(source.namelist()[0])
                zf.writestr("one.csv", content)
                zf.writestr("two.csv", content)
            with self.assertRaisesRegex(DataValidationError, "exactly one CSV"):
                load_udiff_bhavcopy(path)

    def test_unarchived_and_tampered_archive_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "archive"
            meta = archive_source(UDIFF, root, provider="NSE CM UDiFF Common Bhavcopy Final",
                                  session_date="2026-12-04", adjustment_status="RAW_UNADJUSTED")
            meta_path = Path(meta["archived_path"] + ".metadata.json")
            self.assertEqual(verify_archived_source(meta_path, root)["sha256"], sha256_file(UDIFF))
            with self.assertRaises(ValueError):
                verify_archived_source(meta_path, Path(d) / "other")
            Path(meta["archived_path"]).write_bytes(b"tampered")
            with self.assertRaisesRegex(ValueError, "do not match"):
                verify_archived_source(meta_path, root)

    def test_source_review_requires_external_trust_service(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            meta=archive_source(UDIFF,root/"archive",provider="NSE CM UDiFF Common Bhavcopy Final",
                session_date="2026-12-04",adjustment_status="RAW_UNADJUSTED")
            metadata_path=Path(meta["archived_path"]+".metadata.json")
            with self.assertRaisesRegex(ValueError,"reviewer-signed event"):
                approve_official_source(metadata_path,root/"archive",root/"approvals.jsonl",
                    source_reference="https://example.org/file",reviewer="reviewer")
            with self.assertRaisesRegex(ValueError,"reviewer-signed event"):
                approve_official_source(metadata_path,root/"archive",root/"approvals.jsonl",
                    source_reference="https://www.nseindia.com/all-reports",reviewer="reviewer")

    def test_zero_volume_flag_survives_raw_parser(self):
        with tempfile.TemporaryDirectory() as d:
            p = rewritten_udiff(Path(d), "TtlTradgVol", "0")
            result = load_udiff_bhavcopy(p)
            self.assertTrue(result.rows[0].zero_volume)
            self.assertEqual(result.rows[0].volume, 0)

    def test_import_repeated_is_idempotent_and_rows_bind_to_archive(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            first = import_bhavcopy(UDIFF, root, "2026-12-04")
            digest = sha256_file(UDIFF)
            with first.open(encoding="utf-8", newline="") as f:
                row = next(csv.DictReader(f))
            self.assertEqual(row["source_sha256"], digest)
            self.assertEqual(row["isin"], "INE144J01027")
            second = import_bhavcopy(UDIFF, root, "2026-12-04")
            self.assertEqual(first, second)
            self.assertEqual(len(list((root / "source_files").glob("**/*.zip"))), 1)


class OfficialNiftyCsvTests(unittest.TestCase):
    def test_actual_official_nse_csv_schema_encoding_dates_and_values(self):
        self.assertEqual(sha256_file(NIFTY),
                         "9b6bb76449e45d2e09d49111719fc71ddecaa0c87bad3420ec9fb956eac723f4")
        bars = load_nifty50_history(NIFTY)
        self.assertEqual(len(bars), 246)
        self.assertEqual(bars[0].session_date, "2025-12-08")
        self.assertEqual(bars[-1].session_date, "2026-12-04")
        self.assertEqual(bars[-1].close, Decimal("25698.9"))
        self.assertEqual(len({b.session_date for b in bars}), len(bars))
        self.assertLess(len(bars), 252)

    def test_nifty_import_archives_real_csv_idempotently(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            first = import_nifty(NIFTY, root, "2026-12-04")
            self.assertTrue(first.exists())
            self.assertEqual(import_nifty(NIFTY, root, "2026-12-04"), first)

    def test_missing_stock_dates_are_not_filled_from_index(self):
        index = load_nifty50_history(NIFTY)
        stock = [{"date":"2026-12-04"}]
        alignment = diagnose_date_alignment(stock, index)
        self.assertEqual(alignment["stock_dates_absent_from_index"], ())
        self.assertEqual(len(alignment["index_sessions_missing_stock_bar"]), 245)


class CorporateActionSafetyTests(unittest.TestCase):
    def synthetic_action(self, kind="DIVIDEND", *, public_at="2026-01-02T18:00:00+05:30"):
        return CorporateAction(action_id="SYNTH-1", symbol="TEST", action_type=kind,
            announcement_date="2026-01-02", ex_date="2026-01-02", source="SYNTHETIC TEST ONLY",
            approved_at="2026-01-03T10:00:00+05:30", public_announcement_at=public_at,
            public_announcement_timezone="Asia/Kolkata", official_source_reference="synthetic fixture",
            official_source_sha256="a" * 64, official_source_metadata_path="synthetic fixture",
            reviewer="synthetic test reviewer", reviewed_at="2026-01-03T10:00:00+05:30",
            cash_amount=Decimal("10"), verified_previous_close=Decimal("100"),
            isin="INE000000001", fin_instrm_id=1, source_record_id="SYNTH-ROW-1")

    def test_dividend_factor_and_no_volume_adjustment(self):
        action = self.synthetic_action()
        rows = apply_as_of_adjustments([{"date":"2026-01-01","open":100,"high":100,
            "low":100,"close":100,"volume":12,"isin":"INE000000001","fin_instrm_id":1}], [action], as_of_date="2026-01-03", symbol="TEST")
        self.assertEqual(rows[0]["close"], Decimal("90"))
        self.assertEqual(rows[0]["volume"], 12)
        self.assertEqual(dividend_adjustment_factor(Decimal(100), Decimal(10)), Decimal("0.9"))

    def test_after_close_publication_cannot_affect_that_signal_date(self):
        action = self.synthetic_action()
        bars = [{"date":"2026-01-01","open":100,"high":100,"low":100,"close":100,"volume":5,"isin":"INE000000001","fin_instrm_id":1}]
        self.assertNotIn("applied_action_ids", apply_as_of_adjustments(
            bars, [action], as_of_date="2026-01-02", symbol="TEST")[0])
        self.assertEqual(apply_as_of_adjustments(
            bars, [action], as_of_date="2026-01-03", symbol="TEST")[0]["close"], Decimal("90"))

    def test_date_only_announcement_is_conservatively_delayed(self):
        action = self.synthetic_action(public_at=None)
        rows = [{"date":"2026-01-01","open":100,"high":100,"low":100,"close":100,"volume":1,"isin":"INE000000001","fin_instrm_id":1}]
        self.assertNotIn("applied_action_ids", apply_as_of_adjustments(rows,[action],as_of_date="2026-01-02",symbol="TEST")[0])
        self.assertIn("applied_action_ids", apply_as_of_adjustments(rows,[action],as_of_date="2026-01-03",symbol="TEST")[0])

    def test_split_and_bonus_adjust_prior_price_and_volume(self):
        split = replace(self.synthetic_action("SPLIT"), new_shares=Decimal(2),
                        old_shares=Decimal(1), cash_amount=None, verified_previous_close=None)
        bar = {"date":"2026-01-01","open":100,"high":110,"low":90,"close":100,"volume":10,"isin":"INE000000001","fin_instrm_id":1}
        adjusted = apply_as_of_adjustments([bar],[split],as_of_date="2026-01-03",symbol="TEST")[0]
        self.assertEqual(adjusted["close"], Decimal("50"))
        self.assertEqual(adjusted["volume"], Decimal("20"))
        self.assertEqual(bar["close"], 100)
        bonus = replace(split, action_type="BONUS", new_shares=Decimal(3), old_shares=Decimal(2))
        adjusted = apply_as_of_adjustments([bar],[bonus],as_of_date="2026-01-03",symbol="TEST")[0]
        self.assertEqual(adjusted["close"], Decimal(100) * Decimal(2) / Decimal(3))

    def test_complex_action_is_blocked(self):
        action = replace(self.synthetic_action("RIGHTS"), cash_amount=None, verified_previous_close=None)
        bar = {"date":"2026-01-01","open":100,"high":100,"low":100,"close":100,"volume":1,"isin":"INE000000001","fin_instrm_id":1}
        with self.assertRaises(CorporateActionReviewError):
            apply_as_of_adjustments([bar],[action],as_of_date="2026-01-03",symbol="TEST")

    def test_unverified_action_boolean_bypass_removed(self):
        with self.assertRaises(TypeError):
            CorporateAction("x", "TEST", "DIVIDEND", "2026-01-01", "2026-01-02", "x",
                            verified=True, approved=True)


class EligibilityBypassTests(unittest.TestCase):
    def test_yahoo_or_caller_supplied_rows_and_boolean_cannot_authorize_adapter(self):
        from paper_trading.strategy_adapter import strategy_input_rows
        fake_yahoo = [{"date":"2026-01-01", "open":1,"high":2,"low":1,"close":2,
                       "volume":100,"price_basis":"NSE_RAW_AS_OF_VERIFIED_ACTIONS",
                       "raw_source_hashes":"f"*64}]
        with self.assertRaises(TypeError):
            strategy_input_rows(fake_yahoo, as_of_date="2026-01-01", session_calendar=["2026-01-01"],
                                 corporate_action_history_verified=True)
        from paper_trading.adjusted_history import write_adjusted_indicator_history
        with self.assertRaises(TypeError):
            write_adjusted_indicator_history(fake_yahoo, [], as_of_date="2026-01-01", output="x.csv",
                                              symbol="TEST", raw_source_hashes=["f" * 64])

    def test_forged_metadata_and_wrong_security_identity_are_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            metadata = archive_source(UDIFF, root / "source_files",
                provider="NSE CM UDiFF Common Bhavcopy Final", session_date="2026-12-04",
                adjustment_status="RAW_UNADJUSTED")
            meta_path = Path(metadata["archived_path"] + ".metadata.json")
            approval_file = root / "security_approvals.jsonl"
            rec = {"symbol":"20MICRONS", "isin":"INE000000000", "fin_instrm_id":16921,
                "evidence_type":"SECURITY_IDENTITY", "source_metadata_path":str(meta_path),
                "source_sha256":metadata["sha256"], "approved_by":"synthetic test",
                "approved_at":"2026-12-05T10:00:00+05:30", "from_date":"2026-12-04",
                "through_date":"2026-12-04"}
            approval_file.write_text(json.dumps(rec)+"\n",encoding="utf-8")
            self.assertFalse(_verified_evidence_record(approval_file, root / "source_files",
                "20MICRONS", "2026-12-04", "SECURITY_IDENTITY",
                identity={"isin":"INE144J01027", "fin_instrm_id":16921}, provider_prefix="NSE"))
            rec["source_metadata_path"] = str(root / "outside.json")
            forged = root / "forged.jsonl"
            forged.write_text(json.dumps(rec)+"\n",encoding="utf-8")
            self.assertFalse(_verified_evidence_record(forged, root / "source_files", "20MICRONS",
                "2026-12-04", "SECURITY_IDENTITY", identity={"isin":"INE144J01027",
                "fin_instrm_id":16921}, provider_prefix="NSE"))

    def test_missing_history_identity_calendar_and_ca_coverage_block(self):
        with tempfile.TemporaryDirectory() as d:
            proof = signal_eligibility(d, "RELIANCE", as_of_date="2026-12-04")
            self.assertFalse(proof.eligible)
            self.assertEqual(proof.session_count, 0)
            self.assertTrue(any("insufficient_official_sessions" in x for x in proof.reasons))
            self.assertIn("approved_official_security_identity_missing", proof.reasons)
            self.assertIn("verified_official_session_calendar_missing", proof.reasons)
            self.assertIn("verified_corporate_action_coverage_missing_or_incomplete", proof.reasons)
            eligible, reasons = check_signal_eligibility(d, symbol="RELIANCE", as_of_date="2026-12-04")
            self.assertFalse(eligible)
            self.assertTrue(reasons)

    def test_252_sessions_required(self):
        with tempfile.TemporaryDirectory() as d:
            result = signal_eligibility(d,"TEST",as_of_date="2026-12-04",minimum_sessions=252)
            self.assertFalse(result.eligible)
            self.assertIn("insufficient_official_sessions:0/252", result.reasons)

    def test_actual_import_has_one_valid_stock_observation_and_no_forward_fill(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            import_bhavcopy(UDIFF, root, "2026-12-04")
            import_nifty(NIFTY, root, "2026-12-04")
            result = signal_eligibility(root, "20MICRONS", as_of_date="2026-12-04")
            self.assertEqual(result.session_count, 0)
            self.assertIn("source_not_explicitly_reviewed", ";".join(result.reasons))
            self.assertIn("index_source_not_explicitly_reviewed", ";".join(result.reasons))


if __name__ == "__main__":
    unittest.main()
