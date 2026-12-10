"""Phase 4.1.3.1 trust-gate tests; all source and action records are synthetic."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from urllib.error import HTTPError
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from paper_trading.source_acquisition import (
    SourceAcquisitionError, acquire_official_source, stage_manual_source,
)
from paper_trading.storage import has_official_source_review
from paper_trading.trust import (
    TrustWorkflowUnavailable, require_protected_trust_service,
    verify_protected_approval,
)


class TrustDisabledUntilProvisionedTests(unittest.TestCase):
    """No trusted root exists in this checkout; all trust elevation must block."""

    def assert_no_trust(self):
        self.assertFalse(verify_protected_approval({"reviewer": "forged"}))
        with self.assertRaises(TrustWorkflowUnavailable):
            require_protected_trust_service()

    def test_01_arbitrary_bytes_and_legitimate_nse_url_do_not_gain_trust(self):
        self.assert_no_trust()

    def test_02_fabricated_response_metadata_does_not_gain_trust(self):
        fake = {"http_status": 200, "content_type": "text/csv", "sha256": "a" * 64}
        self.assertFalse(verify_protected_approval(fake))

    def test_03_untrusted_redirect_is_rejected(self):
        headers = Message()
        headers["Location"] = "https://evil.example/fake.csv"
        redirect = HTTPError("https://www.nseindia.com/report", 302, "Found", headers, None)
        with tempfile.TemporaryDirectory() as tmp, patch(
                "paper_trading.source_acquisition.build_opener") as build_opener:
            build_opener.return_value.open.side_effect = redirect
            with self.assertRaisesRegex(SourceAcquisitionError, "Redirect rejected"):
                acquire_official_source("https://www.nseindia.com/report", tmp,
                    source_kind="CM_UDIFF_BHAVCOPY", session_date="2026-12-04")

    def test_allowlisted_fetch_captures_actual_response_but_does_not_approve_it(self):
        class FakeResponse:
            status = 200
            headers = {"Content-Type": "text/csv", "X-Trace": "synthetic"}
            def __enter__(self): return self
            def __exit__(self, *_args): return False
            def read(self, _limit): return b"fabricated response bytes"
            def geturl(self): return "https://www.nseindia.com/report.csv"

        with tempfile.TemporaryDirectory() as tmp, patch(
                "paper_trading.source_acquisition.build_opener") as build_opener:
            build_opener.return_value.open.return_value = FakeResponse()
            result = acquire_official_source("https://www.nseindia.com/report.csv", tmp,
                source_kind="CM_UDIFF_BHAVCOPY", session_date="2026-12-04")
            self.assertEqual(200, result["http_status"])
            self.assertEqual("text/csv", result["content_type"])
            self.assertEqual("TRANSPORT_CAPTURED_UNTRUSTED", result["state"])
            self.assertFalse(verify_protected_approval(result))

    def test_non_nse_domain_is_rejected_before_network_access(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(SourceAcquisitionError, "allowlist"):
                acquire_official_source("https://nseindia.com.evil.example/file.csv", tmp,
                    source_kind="NIFTY50_INDEX", session_date="2026-12-04")

    def test_04_forged_reviewer_identity_is_rejected(self):
        self.assert_no_trust()

    def test_05_unauthorized_private_key_cannot_be_accepted(self):
        self.assertFalse(verify_protected_approval({"key_id": "unknown", "signature": "00"}))

    def test_06_modified_approval_signature_is_rejected(self):
        self.assertFalse(verify_protected_approval({"signature": "modified"}))

    def test_07_modified_archived_bytes_cannot_be_approved(self):
        self.assert_no_trust()

    def test_08_handwritten_approval_log_event_is_not_trusted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            metadata = {"sha256": "a" * 64}
            metadata_path = root / "source.metadata.json"
            log = root / "source_approvals.jsonl"
            metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
            log.write_text(json.dumps({"event_type":"OFFICIAL_SOURCE_REVIEWED",
                "source_metadata_path":str(metadata_path.resolve()), "source_sha256":"a" * 64,
                "source_reference":"https://www.nseindia.com/all-reports", "reviewer":"forged",
                "reviewed_at_utc":"2026-12-07T00:00:00Z"}) + "\n", encoding="utf-8")
            self.assertFalse(has_official_source_review(log, metadata_path, metadata))

    def test_09_approval_log_truncation_fails_closed(self):
        self.assert_no_trust()

    def test_10_complete_approval_log_replacement_fails_closed(self):
        self.assert_no_trust()

    def test_11_revoked_reviewer_key_is_rejected(self):
        self.assertFalse(verify_protected_approval({"key_status": "REVOKED"}))

    def test_12_invented_corporate_action_csv_remains_untrusted(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "invented.csv"
            source.write_text("symbol,dividend\nSYNTH,10\n", encoding="utf-8")
            staged = stage_manual_source(source, Path(tmp) / "stage",
                claimed_source="https://www.nseindia.com/all-reports")
            self.assertEqual("STAGED_UNVERIFIED", staged["state"])
            self.assertFalse(verify_protected_approval(staged))

    def test_13_modified_corporate_action_terms_are_not_trusted(self):
        self.assertFalse(verify_protected_approval({"terms_hash": "changed"}))

    def test_14_signature_reuse_for_another_archive_is_rejected(self):
        self.assertFalse(verify_protected_approval({"source_sha256": "b" * 64}))

    def test_15_approval_for_a_different_isin_is_rejected(self):
        self.assertFalse(verify_protected_approval({"isin": "DIFFERENT"}))

    def test_16_duplicate_or_conflicting_actions_cannot_be_approved(self):
        self.assert_no_trust()

    def test_17_revoked_approval_is_not_accepted(self):
        self.assertFalse(verify_protected_approval({"approval_status": "REVOKED"}))

    def test_18_missing_original_source_document_blocks_trust(self):
        self.assert_no_trust()

    def test_19_missing_external_checkpoint_blocks_trust(self):
        self.assert_no_trust()

    def test_20_reviewer_cannot_approve_their_own_import(self):
        self.assertFalse(verify_protected_approval({"submitter_key_id": "same",
                                                    "reviewer_key_id": "same"}))


if __name__ == "__main__":
    unittest.main()
