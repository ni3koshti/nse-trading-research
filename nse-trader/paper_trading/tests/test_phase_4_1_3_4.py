"""Phase 4.1.3.4 remediation regressions; all data and keys are synthetic."""
from __future__ import annotations

import base64
import hashlib
import sys
import unittest
from dataclasses import replace
from datetime import datetime, timezone, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from paper_trading.canonical import canonical_bytes, strict_json_loads, CanonicalizationError
from paper_trading.corporate_actions import CorporateAction, apply_as_of_adjustments, CorporateActionReviewError
from paper_trading.witness import RemoteWitness, WitnessError, approval_digest
from paper_trading.windows_security import (WindowsTrustStorageError, verify_private_key_file,
                                           verify_registry_key, verify_trust_directory)
from paper_trading.trust import TrustVerificationError, _reviewer


def signed(private, payload):
    return {"payload":payload, "algorithm":"Ed25519",
            "signature":base64.b64encode(private.sign(canonical_bytes(payload))).decode("ascii")}


class CanonicalJsonTests(unittest.TestCase):
    def test_duplicate_and_unicode_equivalent_keys_rejected(self):
        with self.assertRaises(CanonicalizationError):
            strict_json_loads('{"a":1,"a":2}')
        with self.assertRaises(CanonicalizationError):
            strict_json_loads('{"é":1,"e\\u0301":2}')

    def test_canonical_unicode_is_stable_and_non_string_keys_rejected(self):
        self.assertEqual(canonical_bytes({"name":"Cafe\u0301"}), canonical_bytes({"name":"Café"}))
        with self.assertRaises(CanonicalizationError):
            canonical_bytes({1:"a"})


class WitnessReceiptTests(unittest.TestCase):
    def setUp(self):
        self.private = Ed25519PrivateKey.generate()
        self.public = self.private.public_key().public_bytes_raw()
        self.client = RemoteWitness("https://witness.example.invalid", self.public,
                                    require_client_auth=False)
        self.event = {"algorithm":"Ed25519", "payload":{"sequence":7,
            "previous_hash":"a"*64, "approved_at_utc":"1900-01-01T00:00:00+00:00"},
            "signatures":[{"reviewer_id":"r1", "signature":"not a real reviewer signature"}]}

    def test_production_witness_client_requires_mtls(self):
        with self.assertRaises(WitnessError):
            RemoteWitness("https://witness.example.invalid", self.public)

    def receipt(self, event=None, **overrides):
        event = event or self.event
        payload = {"schema_version":1, "approval_sha256":approval_digest(event),
            "sequence":event["payload"]["sequence"],
            "previous_hash":event["payload"]["previous_hash"],
            "received_at_utc":"2026-12-08T10:00:00+00:00"}
        payload.update(overrides)
        return signed(self.private, payload)

    def test_exact_event_receipt_is_accepted_and_signer_time_is_not_used(self):
        got = self.client.verify_event_receipt(self.event, self.receipt())
        self.assertEqual("2026-12-08T10:00:00+00:00", got["received_at_utc"])

    def test_receipt_cannot_be_replayed_for_another_event_or_sequence(self):
        receipt = self.receipt()
        changed = {**self.event, "payload":{**self.event["payload"], "sequence":8}}
        with self.assertRaises(WitnessError):
            self.client.verify_event_receipt(changed, receipt)

    def test_receipt_requires_trusted_utc_and_exact_approval_digest(self):
        with self.assertRaises(WitnessError):
            self.client.verify_event_receipt(self.event, self.receipt(received_at_utc="2026-12-08T10:00:00"))
        with self.assertRaises(WitnessError):
            self.client.verify_event_receipt(self.event, self.receipt(approval_sha256="0"*64))

    def test_state_rejects_checkpoint_ahead_of_event_chain(self):
        payload = {"schema_version":1, "event_head_hash":"0"*64,
            "checkpoint_head_hash":"0"*64, "registry_sha256":"0"*64,
            "event_sequence":1, "checkpoint_sequence":2, "registry_revision":0}
        client = self.client
        client._request = lambda *_args, **_kwargs: __import__("json").dumps(signed(self.private, payload)).encode()
        with self.assertRaises(WitnessError):
            client.get_state()

    def test_witness_unavailable_fails_closed(self):
        import urllib.error
        with patch("paper_trading.witness.urllib.request.urlopen",
                   side_effect=urllib.error.URLError("offline")):
            with self.assertRaises(WitnessError):
                self.client.get_state()

    def test_reviewer_window_uses_the_supplied_receipt_time(self):
        raw = b"reviewer key bytes for test model"
        import os
        raw = hashlib.sha256(raw).digest()
        fingerprint = hashlib.sha256(raw).hexdigest()
        context = SimpleNamespace(registry={"reviewers":{"r":{"algorithm":"Ed25519",
            "roles":["corporate_action_reviewer"], "registered_at_utc":"2026-01-01T00:00:00+00:00",
            "expires_at_utc":"2026-12-01T00:00:00+00:00", "revoked_at_utc":None,
            "public_key_b64":base64.b64encode(raw).decode(), "key_fingerprint_sha256":fingerprint}},
            "key_fingerprints":{fingerprint:{"reviewer_id":"r"}}})
        self.assertIsNotNone(_reviewer(context, "r", "corporate_action_reviewer", "2026-11-30T23:59:59+00:00"))
        with self.assertRaises(TrustVerificationError):
            _reviewer(context, "r", "corporate_action_reviewer", "2026-12-01T00:00:00+00:00")


class WindowsAclPolicyTests(unittest.TestCase):
    SYSTEM = "S-1-5-18"
    ADMINS = "S-1-5-32-544"
    SERVICE = "S-1-5-80-1-2-3-4-5"
    USERS = "S-1-5-32-545"

    def test_directory_allows_protected_service_acl_and_rejects_users_write(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            aces = [{"sid":self.SYSTEM, "rights":2032127, "allow":True},
                    {"sid":self.ADMINS, "rights":2032127, "allow":True},
                    {"sid":self.SERVICE, "rights":1, "allow":True},
                    {"sid":self.USERS, "rights":1, "allow":True}]
            with patch("paper_trading.windows_security._check_path_reparse"), \
                 patch("paper_trading.windows_security._query_acl", return_value={"protected":True,"aces":aces}):
                verify_trust_directory(tmp, service_sid=self.SERVICE)
            aces[-1]["rights"] = 2
            with patch("paper_trading.windows_security._check_path_reparse"), \
                 patch("paper_trading.windows_security._query_acl", return_value={"protected":True,"aces":aces}):
                with self.assertRaises(WindowsTrustStorageError):
                    verify_trust_directory(tmp, service_sid=self.SERVICE)

    def test_registry_must_be_protected_and_not_writable_by_users(self):
        aces = [{"sid":self.SYSTEM,"rights":983103,"allow":True},
                {"sid":self.ADMINS,"rights":983103,"allow":True},
                {"sid":self.SERVICE,"rights":131097,"allow":True}]
        with patch("paper_trading.windows_security._query_acl", return_value={"protected":True,"reparse":False,"aces":aces}):
            verify_registry_key(service_sid=self.SERVICE)
        aces.append({"sid":self.USERS,"rights":2,"allow":True})
        with patch("paper_trading.windows_security._query_acl", return_value={"protected":True,"reparse":False,"aces":aces}):
            with self.assertRaises(WindowsTrustStorageError):
                verify_registry_key(service_sid=self.SERVICE)

    def test_private_key_owner_and_acl_are_restricted(self):
        import tempfile
        with tempfile.NamedTemporaryFile() as f:
            aces = [{"sid":self.SYSTEM,"rights":2032127,"allow":True},
                    {"sid":self.ADMINS,"rights":2032127,"allow":True}]
            with patch("paper_trading.windows_security._check_path_reparse"), \
                 patch("paper_trading.windows_security._query_acl", return_value={"owner":self.ADMINS,"aces":aces}):
                verify_private_key_file(f.name, owner_sid=self.SERVICE)
            aces.append({"sid":self.USERS,"rights":2,"allow":True})
            with patch("paper_trading.windows_security._check_path_reparse"), \
                 patch("paper_trading.windows_security._query_acl", return_value={"owner":self.ADMINS,"aces":aces}):
                with self.assertRaises(WindowsTrustStorageError):
                    verify_private_key_file(f.name, owner_sid=self.SERVICE)


class CorporateActionIdentityTests(unittest.TestCase):
    def action(self, **changes):
        action = CorporateAction(action_id="SYNTH-CA-1", symbol="SYNTH", action_type="DIVIDEND",
            announcement_date="2026-12-01", ex_date="2026-12-03", source="SYNTHETIC TEST ONLY",
            approved_at="2026-12-04T10:00:00+05:30", public_announcement_at="2026-12-01T10:00:00+05:30",
            public_announcement_timezone="Asia/Kolkata", official_source_reference="synthetic source",
            official_source_sha256="a"*64, official_source_metadata_path="synthetic",
            reviewer="synthetic reviewer", reviewed_at="2026-12-04T10:00:00+05:30",
            cash_amount=10, verified_previous_close=100, isin="INE000000001", fin_instrm_id=42,
            source_record_id="ROW-19")
        return replace(action, **changes)

    def test_valid_synthetic_action_adjusts_prior_price_without_volume_adjustment(self):
        rows = [{"date":"2026-12-02", "open":100, "high":100, "low":100, "close":100, "volume":7, "isin":"INE000000001", "fin_instrm_id":42}]
        adjusted = apply_as_of_adjustments(rows, [self.action()], as_of_date="2026-12-04", symbol="SYNTH")
        self.assertEqual(90, adjusted[0]["close"])
        self.assertEqual(7, adjusted[0]["volume"])
        self.assertEqual(100, rows[0]["close"])

    def test_missing_or_substituted_security_identity_is_blocked(self):
        rows = [{"date":"2026-12-02", "open":100, "high":100, "low":100, "close":100, "volume":7, "isin":"INE000000001", "fin_instrm_id":42}]
        for changes in ({"isin":None}, {"isin":"INE999999999"}, {"fin_instrm_id":43},
                        {"source_record_id":None}):
            with self.subTest(changes=changes), self.assertRaises(CorporateActionReviewError):
                apply_as_of_adjustments(rows, [self.action(**changes)],
                    as_of_date="2026-12-04", symbol="SYNTH")

    def test_action_cannot_be_applied_under_a_different_symbol(self):
        rows = [{"date":"2026-12-02", "open":100, "high":100, "low":100, "close":100, "volume":7, "isin":"INE000000001", "fin_instrm_id":42}]
        result = apply_as_of_adjustments(rows, [self.action()], as_of_date="2026-12-04", symbol="OTHER")
        self.assertEqual(100, result[0]["close"])


if __name__ == "__main__":
    unittest.main()
