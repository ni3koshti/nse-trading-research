"""Ed25519 trust integration tests using disposable TEST-only keys and stores."""
from __future__ import annotations

import base64
import hashlib
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from paper_trading.storage import archive_source, verify_archived_source, has_official_source_review
from paper_trading.trust import (
    ROLE_BY_EVENT, TrustVerificationError, _TrustContext, _append_event,
    _load_context, _make_event_payload, _private_key, _verified_event_for,
    _write_checkpoint, canonical_bytes, generate_encrypted_ed25519_key,
    initialize_trust_root, register_reviewer, sign_approval_payload,
    verify_protected_approval, TrustWorkflowUnavailable, _verify_log,
)


class CryptographicTrustTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.data = self.base / "data"
        self.trust = self.base / "protected_trust"
        self.data.mkdir()
        self.root_private = self.base / "offline-root.pem"
        self.root_public = self.trust / "root_public.ed25519"
        self.passphrase = "test-root-passphrase-2026"
        initialize_trust_root(self.trust, self.root_private, self.root_public,
                              self.passphrase, data_root=self.data, environment="TEST")
        self.reviewers = {}
        roles = {
            "src": ["source_reviewer"],
            "id": ["security_identity_reviewer"],
            "ca1": ["corporate_action_reviewer"],
            "ca2": ["corporate_action_reviewer"],
            "admin": ["administrator"],
        }
        for rid, authorized in roles.items():
            private = self.base / f"{rid}.private.pem"
            public = self.base / f"{rid}.public.raw"
            generate_encrypted_ed25519_key(private, public, f"test-{rid}-passphrase-2026")
            pub_b64 = base64.b64encode(public.read_bytes()).decode("ascii")
            register_reviewer(self.trust, self.root_private, self.passphrase,
                reviewer_id=rid, public_key_b64=pub_b64, roles=authorized,
                expires_at_utc="2099-12-31T23:59:59+00:00", environment="TEST")
            self.reviewers[rid] = (private, f"test-{rid}-passphrase-2026")
        self.context = _load_context(self.trust, self.data, expected_environment="TEST")
        _verify_log(self.context)

    def tearDown(self):
        self.temp.cleanup()

    def payload(self, event_type, *, source_id="SYNTH-1", digest=None, classification="TEST_SOURCE",
                security_id=None, details=None, at=None):
        return _make_event_payload(self.data, event_type=event_type, source_id=source_id,
            source_sha256=digest or hashlib.sha256(source_id.encode()).hexdigest(),
            source_classification=classification, security_id=security_id,
            details=details or {}, approved_at_utc=at, environment="TEST")

    def signatures(self, payload, reviewers):
        return [sign_approval_payload(payload, reviewer_id=rid,
            private_key_path=self.reviewers[rid][0], passphrase=self.reviewers[rid][1])
            for rid in reviewers]

    def append_and_checkpoint(self, payload, reviewers):
        signatures = self.signatures(payload, reviewers)
        _append_event(self.context, payload, signatures)
        root = _private_key(self.root_private, self.passphrase)
        _write_checkpoint(self.context, root)
        self.context = _load_context(self.trust, self.data, expected_environment="TEST")
        return _verified_event_for(self.context, event_type=payload["event_type"],
            source_id=payload["source_id"], source_sha256=payload["source_sha256"],
            security_id=payload.get("security_id"))

    def test_01_registered_reviewer_approves_archived_test_source(self):
        src = self.base / "Bhavcopy_TEST.csv"
        src.write_bytes(b"synthetic test archive\n")
        meta = archive_source(src, self.data / "source_files", provider="SYNTHETIC TEST",
            session_date="2026-12-04", adjustment_status="TEST_ONLY")
        verified = verify_archived_source(Path(meta["archived_path"] + ".metadata.json"),
                                          self.data / "source_files")
        self.assertEqual(meta["sha256"], verified["sha256"])
        source_id = f"2026-12-04:{src.name}:{meta['sha256']}"
        payload = self.payload("SOURCE_APPROVED", source_id=source_id, digest=meta["sha256"],
            classification="NSE_SOURCE", details={"source_reference":"synthetic test fixture"})
        event = self.append_and_checkpoint(payload, ["src"])
        self.assertIsNotNone(event)
        self.assertEqual("SOURCE_APPROVED", event["payload"]["event_type"])

    def test_02_source_signature_is_verified_against_registered_key(self):
        payload = self.payload("SOURCE_APPROVED", classification="NSE_SOURCE")
        self.assertIsNotNone(self.append_and_checkpoint(payload, ["src"]))

    def test_03_security_identity_signature_binds_symbol_isin_and_instrument(self):
        security = {"symbol":"SYNTH", "isin":"INE000A01000", "fin_instrm_id":123}
        payload = self.payload("SECURITY_IDENTITY_APPROVED", source_id="SECURITY_IDENTITY:SYNTH:2026-12-04:INE000A01000:123",
            classification="SECURITY_IDENTITY", security_id=security,
            details={"from_date":"2026-12-04", "through_date":"2026-12-04"})
        self.assertIsNotNone(self.append_and_checkpoint(payload, ["id"]))

    def test_04_corporate_action_approval_binds_normalized_terms_hash(self):
        details = {"terms_sha256":hashlib.sha256(b"synthetic dividend terms").hexdigest()}
        payload = self.payload("ACTION_APPROVED", source_id="SYNTH-ACTION",
            classification="CORPORATE_ACTION", security_id={"symbol":"SYNTH"}, details=details)
        event = self.append_and_checkpoint(payload, ["ca1", "ca2"])
        self.assertEqual(details, event["payload"]["details"])

    def test_05_two_person_action_requires_two_distinct_registered_reviewers(self):
        payload = self.payload("ACTION_APPROVED", classification="CORPORATE_ACTION",
                               security_id={"symbol":"SYNTH"})
        self.assertIsNotNone(self.append_and_checkpoint(payload, ["ca1", "ca2"]))

    def test_06_signed_approval_and_checkpoint_survive_reload(self):
        payload = self.payload("SOURCE_APPROVED", classification="NSE_SOURCE")
        self.append_and_checkpoint(payload, ["src"])
        reloaded = _load_context(self.trust, self.data, expected_environment="TEST")
        self.assertIsNotNone(_verified_event_for(reloaded, event_type="SOURCE_APPROVED",
            source_id=payload["source_id"], source_sha256=payload["source_sha256"]))

    def test_07_checkpoint_signature_and_head_are_verified(self):
        payload = self.payload("SOURCE_APPROVED", classification="NSE_SOURCE")
        self.append_and_checkpoint(payload, ["src"])
        self.assertEqual(1, self.context.checkpoint["sequence"])
        self.assertEqual(64, len(self.context.checkpoint["head_hash"]))

    def test_08_forged_reviewer_signature_is_rejected(self):
        payload = self.payload("SOURCE_APPROVED", classification="NSE_SOURCE")
        forged = {"reviewer_id":"src", "signature":base64.b64encode(b"x" * 64).decode("ascii")}
        with self.assertRaises(TrustVerificationError):
            _append_event(self.context, payload, [forged])

    def test_09_modified_archive_after_approval_is_detectable(self):
        src = self.base / "source.csv"
        src.write_bytes(b"original\n")
        meta = archive_source(src, self.data / "source_files", provider="SYNTHETIC",
            session_date="2026-12-04", adjustment_status="TEST")
        Path(meta["archived_path"]).write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "do not match"):
            verify_archived_source(Path(meta["archived_path"] + ".metadata.json"), self.data / "source_files")

    def test_10_modified_signed_terms_are_rejected(self):
        payload = self.payload("ACTION_APPROVED", classification="CORPORATE_ACTION",
            details={"terms_sha256":"a" * 64})
        signatures = self.signatures(payload, ["ca1", "ca2"])
        payload["details"]["terms_sha256"] = "b" * 64
        with self.assertRaises(TrustVerificationError):
            _append_event(self.context, payload, signatures)

    def test_11_expired_reviewer_key_is_rejected(self):
        payload = self.payload("SOURCE_APPROVED", classification="NSE_SOURCE",
                               at="2099-12-31T23:59:59+00:00")
        with self.assertRaises(TrustVerificationError):
            _append_event(self.context, payload, self.signatures(payload, ["src"]))

    def test_12_revoked_reviewer_approval_is_no_longer_active(self):
        payload = self.payload("SOURCE_APPROVED", classification="NSE_SOURCE")
        self.append_and_checkpoint(payload, ["src"])
        from paper_trading.trust import revoke_reviewer
        revoke_reviewer(self.trust, self.root_private, self.passphrase, "src")
        context = _load_context(self.trust, self.data, expected_environment="TEST")
        self.assertIsNone(_verified_event_for(context, event_type="SOURCE_APPROVED",
            source_id=payload["source_id"], source_sha256=payload["source_sha256"]))

    def test_13_unauthorized_reviewer_role_is_rejected(self):
        payload = self.payload("SOURCE_APPROVED", classification="NSE_SOURCE")
        with self.assertRaises(TrustVerificationError):
            _append_event(self.context, payload, self.signatures(payload, ["id"]))

    def test_14_unknown_root_key_does_not_verify_registry(self):
        (self.trust / "root_public.ed25519").write_bytes(b"z" * 32)
        (self.trust / "root_fingerprint.sha256").write_text(hashlib.sha256(b"z" * 32).hexdigest())
        with self.assertRaises(TrustVerificationError):
            _load_context(self.trust, self.data, expected_environment="TEST")

    def test_15_modified_reviewer_registry_is_rejected(self):
        path = self.trust / "reviewers.json"
        path.write_text(path.read_text(encoding="utf-8").replace("source_reviewer", "administrator"), encoding="utf-8")
        with self.assertRaises(TrustVerificationError):
            _load_context(self.trust, self.data, expected_environment="TEST")

    def test_16_signature_reuse_for_different_source_is_rejected(self):
        payload = self.payload("SOURCE_APPROVED", classification="NSE_SOURCE")
        signatures = self.signatures(payload, ["src"])
        payload["source_id"] = "OTHER-SOURCE"
        with self.assertRaises(TrustVerificationError):
            _append_event(self.context, payload, signatures)

    def test_17_missing_checkpoint_is_rejected(self):
        (self.trust / "checkpoint.json").unlink()
        with self.assertRaises((TrustVerificationError, TrustWorkflowUnavailable, FileNotFoundError)):
            _load_context(self.trust, self.data, expected_environment="TEST")

    def test_18_truncated_log_is_detected_against_checkpoint(self):
        first = self.payload("SOURCE_APPROVED", source_id="ONE", classification="NSE_SOURCE")
        self.append_and_checkpoint(first, ["src"])
        second = self.payload("INDEX_APPROVED", source_id="TWO", classification="NSE_SOURCE")
        self.append_and_checkpoint(second, ["src"])
        log = self.data / "trust_events.jsonl"
        log.write_text(log.read_text(encoding="utf-8").splitlines()[0] + "\n", encoding="utf-8")
        with self.assertRaises(TrustVerificationError):
            _verify_log(_load_context(self.trust, self.data, expected_environment="TEST"))

    def test_19_replaced_log_is_detected_against_checkpoint(self):
        payload = self.payload("SOURCE_APPROVED", classification="NSE_SOURCE")
        self.append_and_checkpoint(payload, ["src"])
        (self.data / "trust_events.jsonl").write_text("{}\n", encoding="utf-8")
        with self.assertRaises(TrustVerificationError):
            _verify_log(_load_context(self.trust, self.data, expected_environment="TEST"))

    def test_20_test_registry_cannot_load_as_production(self):
        with self.assertRaises((TrustVerificationError, TrustWorkflowUnavailable)):
            _load_context(self.trust, self.data, expected_environment="PRODUCTION")

    def test_21_single_person_cannot_approve_high_impact_action(self):
        payload = self.payload("ACTION_APPROVED", classification="CORPORATE_ACTION")
        with self.assertRaises(TrustVerificationError):
            _append_event(self.context, payload, self.signatures(payload, ["ca1"]))

    def test_22_missing_original_archive_blocks_source_verification(self):
        src = self.base / "source.csv"
        src.write_bytes(b"source\n")
        meta = archive_source(src, self.data / "source_files", provider="SYNTHETIC",
            session_date="2026-12-04", adjustment_status="TEST")
        Path(meta["archived_path"]).unlink()
        with self.assertRaisesRegex(ValueError, "does not bind"):
            verify_archived_source(Path(meta["archived_path"] + ".metadata.json"), self.data / "source_files")

    def test_23_unsigned_callers_cannot_override_production_verifier(self):
        self.assertFalse(verify_protected_approval({"reviewer":"forged"}))
        self.assertFalse(verify_protected_approval(self.data, event_type="SOURCE_APPROVED",
            source_id="x", source_sha256="a" * 64, source_classification="NSE_SOURCE"))

    def test_24_admin_revocation_appends_without_rewriting_approval(self):
        original = self.payload("SOURCE_APPROVED", classification="NSE_SOURCE")
        approved = self.append_and_checkpoint(original, ["src"])
        original_bytes = (self.data / "trust_events.jsonl").read_bytes()
        revoke = self.payload("APPROVAL_REVOKED", source_id=original["source_id"],
            digest=original["source_sha256"], classification="NSE_SOURCE",
            details={"target_event_hash":approved["event_hash"], "reason":"synthetic test correction"})
        self.append_and_checkpoint(revoke, ["admin"])
        self.assertTrue((self.data / "trust_events.jsonl").read_bytes().startswith(original_bytes))
        self.assertIsNone(_verified_event_for(self.context, event_type="SOURCE_APPROVED",
            source_id=original["source_id"], source_sha256=original["source_sha256"]))

    def test_25_reviewer_cannot_approve_own_submission(self):
        payload = self.payload("SOURCE_APPROVED", classification="NSE_SOURCE",
                               details={"submitted_by":"src"})
        with self.assertRaisesRegex(TrustVerificationError, "cannot approve their own"):
            _append_event(self.context, payload, self.signatures(payload, ["src"]))

    def test_26_root_private_key_cannot_be_created_in_paper_data(self):
        with self.assertRaisesRegex(ValueError, "outside the repository, trust store, and paper-data"):
            initialize_trust_root(self.base / "second_trust", self.data / "root.pem",
                self.base / "second_trust" / "root_public.ed25519", self.passphrase,
                data_root=self.data, environment="TEST")

    def test_27_index_history_requires_its_own_signed_event_type(self):
        payload = self.payload("INDEX_APPROVED", source_id="INDEX:TEST:2026-12-04",
            classification="NSE_INDEX_SOURCE", details={"index":"NIFTY 50"})
        event = self.append_and_checkpoint(payload, ["src"])
        self.assertEqual("INDEX_APPROVED", event["payload"]["event_type"])
        self.assertEqual("NSE_INDEX_SOURCE", event["payload"]["source_classification"])

    def test_28_checkpoint_advance_accepts_valid_tail_but_never_shortened_prefix(self):
        first = self.payload("SOURCE_APPROVED", source_id="FIRST", classification="NSE_SOURCE")
        self.append_and_checkpoint(first, ["src"])
        second = self.payload("INDEX_APPROVED", source_id="SECOND", classification="NSE_INDEX_SOURCE")
        _append_event(self.context, second, self.signatures(second, ["src"]))
        self.assertEqual(2, len(_verify_log(self.context, allow_uncheckpointed_tail=True)))
        with self.assertRaises(TrustVerificationError):
            _verify_log(self.context)
        (self.data / "trust_events.jsonl").write_text("", encoding="utf-8")
        with self.assertRaises(TrustVerificationError):
            _verify_log(self.context, allow_uncheckpointed_tail=True)

    def test_29_malformed_signature_encoding_is_rejected(self):
        payload = self.payload("SOURCE_APPROVED", classification="NSE_SOURCE")
        with self.assertRaises(TrustVerificationError):
            _append_event(self.context, payload, [{"reviewer_id":"src", "signature":"not-base64!"}])


if __name__ == "__main__":
    unittest.main()
