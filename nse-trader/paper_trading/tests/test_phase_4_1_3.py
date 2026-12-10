"""Adversarial Phase 4.1.3 tests; fabricated files/actions are synthetic only."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from paper_trading.action_registry import record_action, approve_action, approved_actions
from paper_trading.corporate_actions import (
    CorporateAction, CorporateActionReviewError, apply_as_of_adjustments,
)
from paper_trading.provenance import signal_eligibility
from paper_trading.storage import (
    approve_official_source, archive_source, has_official_source_review,
    verify_archived_source,
)


class ProvenanceAdversarialTests(unittest.TestCase):
    def test_public_approval_api_rejects_arbitrary_bytes_with_nse_url(self):
        """A caller cannot turn arbitrary content into official NSE evidence."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            forged = root / "yahoo_adjusted.csv"
            forged.write_text("symbol,date,close\nFAKE,2026-12-04,123\n", encoding="utf-8")
            metadata = archive_source(forged, root / "source_files", provider="NSE CM UDiFF",
                session_date="2026-12-04", adjustment_status="RAW_UNADJUSTED")
            metadata_path = Path(metadata["archived_path"] + ".metadata.json")
            with self.assertRaises(ValueError):
                approve_official_source(metadata_path, root / "source_files", root / "source_approvals.jsonl",
                    source_reference="https://www.nseindia.com/all-reports", reviewer="synthetic reviewer")

    def test_handwritten_source_review_event_cannot_establish_trust(self):
        """Approval JSONL is evidence only if a trusted signing/identity scheme exists."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            arbitrary = root / "arbitrary.csv"
            arbitrary.write_text("not an NSE file\n", encoding="utf-8")
            metadata = archive_source(arbitrary, root / "source_files", provider="NSE CM UDiFF",
                session_date="2026-12-04", adjustment_status="RAW_UNADJUSTED")
            metadata_path = Path(metadata["archived_path"] + ".metadata.json")
            event = {"event_type":"OFFICIAL_SOURCE_REVIEWED",
                "source_metadata_path":str(metadata_path.resolve()), "source_sha256":metadata["sha256"],
                "source_reference":"https://www.nseindia.com/all-reports", "reviewer":"forged",
                "reviewed_at_utc":"2026-12-07T00:00:00+00:00"}
            approvals = root / "source_approvals.jsonl"
            approvals.write_text(json.dumps(event) + "\n", encoding="utf-8")
            self.assertFalse(has_official_source_review(approvals, metadata_path, metadata))

    def test_corrupt_source_review_ledger_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.csv"
            source.write_text("x\n", encoding="utf-8")
            metadata = archive_source(source, root / "source_files", provider="NSE CM UDiFF",
                session_date="2026-12-04", adjustment_status="RAW_UNADJUSTED")
            metadata_path = Path(metadata["archived_path"] + ".metadata.json")
            approvals = root / "source_approvals.jsonl"
            event = {"event_type":"OFFICIAL_SOURCE_REVIEWED",
                "source_metadata_path":str(metadata_path.resolve()), "source_sha256":metadata["sha256"],
                "source_reference":"https://www.nseindia.com/all-reports", "reviewer":"forged",
                "reviewed_at_utc":"2026-12-07T00:00:00+00:00"}
            approvals.write_text(json.dumps(event) + "\n{partial\n", encoding="utf-8")
            self.assertFalse(has_official_source_review(approvals, metadata_path, metadata))

    def test_caller_cannot_lower_252_session_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "252"):
                signal_eligibility(tmp, "FAKE", as_of_date="2026-12-04", minimum_sessions=1)

    def test_stale_history_cannot_become_eligible_for_later_as_of_date(self):
        """Synthetic evidence isolates the age gate; no market data is imported."""
        bars = []
        session = __import__("datetime").date(2024, 1, 2)
        while len(bars) < 252:
            if session.weekday() < 5:
                bars.append({"date":session.isoformat(), "open":10, "high":11, "low":9,
                    "close":10, "volume":1, "zero_volume":False,
                    "isin":"INE000A01000", "fin_instrm_id":123})
            session += __import__("datetime").timedelta(days=1)
        calendar = {b["date"] for b in bars} | {"2026-12-04"}
        import paper_trading.provenance as provenance
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(provenance, "verified_raw_history", return_value=(bars, {"a" * 64}, [])), \
             patch.object(provenance, "verified_index_sessions", return_value=(calendar, [])), \
             patch.object(provenance, "_verified_evidence_record", return_value={
                 "from_date":bars[0]["date"], "through_date":"2026-12-04",
                 "coverage_type":"VERIFIED_NO_ACTIONS"}):
            result = signal_eligibility(tmp, "SYNTH", as_of_date="2026-12-04")
        self.assertFalse(result.eligible)
        self.assertIn("stale", " ".join(result.reasons).lower())

    def test_archive_path_traversal_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.csv"
            source.write_text("x\n", encoding="utf-8")
            metadata = archive_source(source, root / "archive", provider="NSE CM UDiFF",
                session_date="2026-12-04", adjustment_status="RAW_UNADJUSTED")
            metadata_path = Path(metadata["archived_path"] + ".metadata.json")
            payload = json.loads(metadata_path.read_text(encoding="utf-8"))
            payload["archived_path"] = str((root / "outside.csv").resolve())
            metadata_path.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "outside"):
                verify_archived_source(metadata_path, root / "archive")


class CorporateActionAdversarialTests(unittest.TestCase):
    def action(self, action_id: str, *, public_at="2026-01-05T10:30:00+00:00", kind="DIVIDEND"):
        return CorporateAction(action_id=action_id, symbol="SYNTH", action_type=kind,
            announcement_date="2026-01-05", ex_date="2026-01-05", source="SYNTHETIC ONLY",
            approved_at="2026-01-06T10:00:00+05:30", public_announcement_at=public_at,
            public_announcement_timezone="UTC", official_source_reference="synthetic fixture",
            official_source_sha256="a" * 64, official_source_metadata_path="synthetic fixture",
            reviewer="synthetic reviewer", reviewed_at="2026-01-06T10:00:00+05:30",
            cash_amount=Decimal("10"), verified_previous_close=Decimal("100"),
            isin="INE000000001", fin_instrm_id=1, source_record_id="SYNTH-ROW-1")

    def test_utc_after_close_announcement_not_available_at_same_day_close(self):
        # 10:30 UTC is 16:00 IST, after the NSE cash close.
        rows = [{"date":"2026-01-04", "open":100, "high":100, "low":100, "close":100, "volume":9, "isin":"INE000000001", "fin_instrm_id":1}]
        adjusted = apply_as_of_adjustments(rows, [self.action("SYNTH-DIV")],
            as_of_date="2026-01-05", symbol="SYNTH")
        self.assertNotIn("applied_action_ids", adjusted[0])

    def test_duplicate_economic_actions_with_different_ids_are_rejected(self):
        rows = [{"date":"2026-01-04", "open":100, "high":100, "low":100, "close":100, "volume":9, "isin":"INE000000001", "fin_instrm_id":1}]
        with self.assertRaisesRegex(CorporateActionReviewError, "Duplicate/conflicting"):
            apply_as_of_adjustments(rows, [self.action("A"), self.action("B")],
                as_of_date="2026-01-06", symbol="SYNTH")

    def test_action_registry_rejects_arbitrary_unreviewed_source(self):
        """An arbitrary archived CSV must not authorize an indicator adjustment."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "invented_actions.csv"
            source.write_text("symbol,action\nSYNTH,dividend\n", encoding="utf-8")
            metadata = archive_source(source, root / "source_files", provider="NSE Corporate Action",
                session_date="2026-01-05", adjustment_status="SOURCE_RECORD")
            action = CorporateAction(action_id="SYNTH-ACTION", symbol="SYNTH", action_type="DIVIDEND",
                announcement_date="2026-01-04", ex_date="2026-01-05", source="synthetic",
                official_source_reference="https://www.nseindia.com/all-reports",
                official_source_sha256=metadata["sha256"],
                official_source_metadata_path=metadata["archived_path"] + ".metadata.json",
                cash_amount=Decimal("10"), verified_previous_close=Decimal("100"),
                public_announcement_at="2026-01-04T12:00:00+05:30",
                public_announcement_timezone="Asia/Kolkata", reviewer="synthetic reviewer",
                reviewed_at="2026-01-04T12:00:00+05:30", isin="INE000000001",
                fin_instrm_id=1, source_record_id="SYNTH-ROW-1")
            registry = root / "corporate_actions.jsonl"
            record_action(registry, action, archive_root=root / "source_files")
            with self.assertRaises(ValueError):
                approve_action(registry, action.action_id, approver="synthetic approver",
                               verified_terms="invented dividend", archive_root=root / "source_files")
            self.assertEqual([], approved_actions(registry, archive_root=root / "source_files"))


if __name__ == "__main__":
    unittest.main()
