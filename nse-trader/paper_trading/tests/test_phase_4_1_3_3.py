"""Adversarial Phase 4.1.3.3 tests. All keys and records are synthetic TEST data."""
from __future__ import annotations

import base64
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from paper_trading.trust import (
    ROLE_BY_EVENT, TrustVerificationError, _append_event, _load_context,
    _make_event_payload, _private_key, _verify_log, _verified_event_for,
    _write_checkpoint, canonical_bytes, generate_encrypted_ed25519_key,
    initialize_trust_root, register_reviewer, revoke_reviewer,
    sign_approval_payload, TrustWorkflowUnavailable,
)


class AdversarialTrustTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.data = self.base / "data"
        self.trust = self.base / "trust"
        self.data.mkdir()
        self.root_private = self.base / "offline-root.pem"
        self.root_public = self.trust / "root_public.ed25519"
        self.root_pass = "test-only-root-passphrase"
        initialize_trust_root(self.trust, self.root_private, self.root_public,
            self.root_pass, data_root=self.data, environment="TEST")
        self.reviewers = {}
        roles = {
            "source": ["source_reviewer"],
            "identity": ["security_identity_reviewer"],
            "ca1": ["corporate_action_reviewer"],
            "ca2": ["corporate_action_reviewer"],
            "admin": ["administrator"],
        }
        for rid, reviewer_roles in roles.items():
            private = self.base / f"{rid}.pem"
            public = self.base / f"{rid}.pub"
            generate_encrypted_ed25519_key(private, public, f"test-{rid}-passphrase")
            register_reviewer(self.trust, self.root_private, self.root_pass,
                reviewer_id=rid, public_key_b64=base64.b64encode(public.read_bytes()).decode("ascii"),
                roles=reviewer_roles, expires_at_utc="2099-12-31T23:59:59+00:00", environment="TEST")
            self.reviewers[rid] = (private, f"test-{rid}-passphrase")
        self.context = _load_context(self.trust, self.data, expected_environment="TEST")

    def tearDown(self):
        self.temp.cleanup()

    def payload(self, event_type="SOURCE_APPROVED", *, source_id="SYNTH-SOURCE",
                digest=None, classification="NSE_SOURCE", security_id=None, details=None):
        digest = digest or hashlib.sha256(source_id.encode()).hexdigest()
        return _make_event_payload(self.data, event_type=event_type, source_id=source_id,
            source_sha256=digest, source_classification=classification,
            security_id=security_id, details=details or {}, environment="TEST")

    def signature(self, payload, reviewer="source", private=None):
        key, phrase = self.reviewers[reviewer]
        return sign_approval_payload(payload, reviewer_id=reviewer,
            private_key_path=private or key, passphrase=phrase)

    def append_checkpoint(self, payload, reviewers=("source",)):
        signatures = [self.signature(payload, rid) for rid in reviewers]
        _append_event(self.context, payload, signatures)
        _write_checkpoint(self.context, _private_key(self.root_private, self.root_pass))
        self.context = _load_context(self.trust, self.data, expected_environment="TEST")
        return _verify_log(self.context)[-1]

    def assert_payload_tamper_rejected(self, mutate):
        payload = self.payload()
        signed = self.signature(payload)
        mutate(payload)
        with self.assertRaises(TrustVerificationError):
            _append_event(self.context, payload, [signed])

    def test_01_positive_registered_source_approval_remains_usable(self):
        event = self.append_checkpoint(self.payload())
        self.assertIsNotNone(_verified_event_for(self.context,
            event_type="SOURCE_APPROVED", source_id="SYNTH-SOURCE",
            source_sha256=event["payload"]["source_sha256"]))

    def test_02_positive_two_reviewer_action_approval(self):
        payload = self.payload("ACTION_APPROVED", classification="CORPORATE_ACTION",
            security_id={"symbol":"SYNTH"}, details={"terms_sha256":"a" * 64})
        event = self.append_checkpoint(payload, ("ca1", "ca2"))
        self.assertEqual(2, len(event["signatures"]))

    def test_03_positive_checkpoint_reload_and_review_role(self):
        event = self.append_checkpoint(self.payload())
        self.assertEqual(1, self.context.checkpoint["sequence"])
        self.assertEqual("source", event["signatures"][0]["reviewer_id"])

    def test_04_changed_payload_hash_source_id_event_type_or_identity_rejected(self):
        variants = [
            lambda p: p.update(details={"changed":True}),
            lambda p: p.update(source_sha256="f" * 64),
            lambda p: p.update(source_id="OTHER"),
            lambda p: p.update(event_type="INDEX_APPROVED"),
            lambda p: p.update(security_id={"symbol":"OTHER","isin":"INE999A01000"}),
        ]
        for mutate in variants:
            with self.subTest(mutate=mutate):
                self.assert_payload_tamper_rejected(mutate)

    def test_05_wrong_key_malformed_signature_schema_and_algorithm_rejected(self):
        payload = self.payload()
        identity_key, identity_pass = self.reviewers["identity"]
        wrong = sign_approval_payload(payload, reviewer_id="source",
            private_key_path=identity_key, passphrase=identity_pass)
        with self.assertRaises(TrustVerificationError):
            _append_event(self.context, payload, [wrong])
        malformed = {"reviewer_id":"source", "signature":"not-base64!"}
        with self.assertRaises(TrustVerificationError):
            _append_event(self.context, payload, [malformed])
        good = self.append_checkpoint(self.payload(source_id="ALG"))
        log = self.data / "trust_events.jsonl"
        raw = log.read_text(encoding="utf-8").replace('"algorithm":"Ed25519"', '"algorithm":"Other"')
        log.write_text(raw, encoding="utf-8")
        with self.assertRaises(TrustVerificationError):
            _verify_log(self.context)

    def test_06_unsupported_schema_is_rejected_by_log_verifier(self):
        payload = dict(self.payload(source_id="SCHEMA"), schema_version=999)
        _append_event(self.context, payload, [self.signature(payload)])
        _write_checkpoint(self.context, _private_key(self.root_private, self.root_pass))
        self.context = _load_context(self.trust, self.data, expected_environment="TEST")
        with self.assertRaises(TrustVerificationError):
            _verify_log(self.context)

    def test_07_wrong_root_pin_and_missing_test_pin_fail_closed(self):
        with self.assertRaises(TrustVerificationError):
            _load_context(self.trust, self.data, expected_environment="TEST", pinned_fingerprint="0" * 64)
        (self.trust / "root_fingerprint.sha256").unlink()
        with self.assertRaises(TrustWorkflowUnavailable):
            _load_context(self.trust, self.data, expected_environment="TEST")

    def test_08_deleting_newest_events_and_replacing_only_log_are_detected(self):
        self.append_checkpoint(self.payload(source_id="ONE"))
        self.append_checkpoint(self.payload(source_id="TWO"))
        log = self.data / "trust_events.jsonl"
        first = log.read_text(encoding="utf-8").splitlines()[0]
        log.write_text(first + "\n", encoding="utf-8")
        with self.assertRaises(TrustVerificationError):
            _verify_log(self.context)
        log.write_text("{}\n", encoding="utf-8")
        with self.assertRaises(TrustVerificationError):
            _verify_log(self.context)

    def test_09_checkpoint_modification_and_replacement_fail_closed(self):
        self.append_checkpoint(self.payload())
        cp = self.trust / "checkpoint.json"
        original = cp.read_text(encoding="utf-8")
        cp.write_text(original.replace("Ed25519", "Other"), encoding="utf-8")
        with self.assertRaises(TrustVerificationError):
            _load_context(self.trust, self.data, expected_environment="TEST")

    def test_10_revocation_takes_effect_in_current_registry_and_log(self):
        event = self.append_checkpoint(self.payload())
        from paper_trading.trust import _make_event_payload
        revoke = _make_event_payload(self.data, event_type="APPROVAL_REVOKED",
            source_id="SYNTH-SOURCE", source_sha256=event["payload"]["source_sha256"],
            source_classification="NSE_SOURCE", security_id={},
            details={"target_event_hash":event["event_hash"],"reason":"test revocation"},
            environment="TEST")
        self.append_checkpoint(revoke, ("admin",))
        self.assertIsNone(_verified_event_for(self.context, event_type="SOURCE_APPROVED",
            source_id="SYNTH-SOURCE", source_sha256=event["payload"]["source_sha256"]))

    def test_11_key_substitution_and_registry_tampering_fail_with_current_pin(self):
        (self.trust / "root_public.ed25519").write_bytes(b"x" * 32)
        with self.assertRaises(TrustVerificationError):
            _load_context(self.trust, self.data, expected_environment="TEST")

    def test_12_duplicate_json_keys_are_rejected(self):
        payload = self.payload(source_id="OTHER")
        sig = self.signature(payload)
        payload_text = json.dumps(payload, separators=(",", ":")).replace(
            '"source_id":"OTHER"', '"source_id":"DUPLICATE","source_id":"OTHER"')
        line = ('{"algorithm":"Ed25519","payload":' + payload_text +
                ',"signatures":' + json.dumps([sig], separators=(",", ":")) + '}')
        (self.data / "trust_events.jsonl").write_text(line + "\n", encoding="utf-8")
        with self.assertRaises(TrustVerificationError):
            _verify_log(self.context)

    @unittest.expectedFailure
    def test_13_restore_old_log_checkpoint_and_registry_must_not_reactivate_approval(self):
        approved = self.append_checkpoint(self.payload())
        old_log = (self.data / "trust_events.jsonl").read_bytes()
        old_cp = (self.trust / "checkpoint.json").read_bytes()
        old_registry = (self.trust / "reviewers.json").read_bytes()
        revoke = _make_event_payload(self.data, event_type="APPROVAL_REVOKED",
            source_id="SYNTH-SOURCE", source_sha256=approved["payload"]["source_sha256"],
            source_classification="NSE_SOURCE", security_id={},
            details={"target_event_hash":approved["event_hash"],"reason":"rollback test"},
            environment="TEST")
        self.append_checkpoint(revoke, ("admin",))
        self.assertIsNone(_verified_event_for(self.context, event_type="SOURCE_APPROVED",
            source_id="SYNTH-SOURCE", source_sha256=approved["payload"]["source_sha256"]))
        (self.data / "trust_events.jsonl").write_bytes(old_log)
        (self.trust / "checkpoint.json").write_bytes(old_cp)
        (self.trust / "reviewers.json").write_bytes(old_registry)
        rolled_back = _load_context(self.trust, self.data, expected_environment="TEST")
        self.assertIsNone(_verified_event_for(rolled_back, event_type="SOURCE_APPROVED", source_id="SYNTH-SOURCE",
                            source_sha256=approved["payload"]["source_sha256"]))

    def test_14_two_distinct_reviewer_ids_must_not_share_one_public_key(self):
        ca1_public = self.reviewers["ca1"][0]
        public_raw = _private_key(ca1_public, "test-ca1-passphrase").public_key().public_bytes(
            __import__("cryptography.hazmat.primitives.serialization", fromlist=["Encoding"]).Encoding.Raw,
            __import__("cryptography.hazmat.primitives.serialization", fromlist=["PublicFormat"]).PublicFormat.Raw)
        with self.assertRaises(ValueError):
            register_reviewer(self.trust, self.root_private, self.root_pass,
            reviewer_id="ca1-alias", public_key_b64=base64.b64encode(public_raw).decode("ascii"),
            roles=["corporate_action_reviewer"], expires_at_utc="2099-12-31T23:59:59+00:00", environment="TEST")

    def test_15_root_signed_but_unsupported_registry_schema_must_be_rejected(self):
        from paper_trading.trust import _root_envelope
        root = _private_key(self.root_private, self.root_pass)
        registry = {"schema_version":999,"environment":"TEST","reviewers":{}}
        (self.trust / "reviewers.json").write_text(json.dumps(_root_envelope(registry, root)), encoding="utf-8")
        with self.assertRaises(TrustVerificationError):
            _load_context(self.trust, self.data, expected_environment="TEST")

    def test_16_unicode_normalization_forms_have_the_same_canonical_signature_bytes(self):
        composed = {"name":"Café"}
        decomposed = {"name":"Cafe\u0301"}
        self.assertEqual(canonical_bytes(composed), canonical_bytes(decomposed))

    @unittest.expectedFailure
    def test_17_expired_key_cannot_backdate_a_new_approval(self):
        from paper_trading.trust import _root_envelope
        registry_path = self.trust / "reviewers.json"
        envelope = json.loads(registry_path.read_text(encoding="utf-8"))
        registry = envelope["payload"]
        registry["reviewers"]["source"]["registered_at_utc"] = "2020-01-01T00:00:00+00:00"
        registry["reviewers"]["source"]["expires_at_utc"] = "2025-01-01T00:00:00+00:00"
        root = _private_key(self.root_private, self.root_pass)
        registry_path.write_text(json.dumps(_root_envelope(registry, root)), encoding="utf-8")
        self.context = _load_context(self.trust, self.data, expected_environment="TEST")
        payload = _make_event_payload(self.data, event_type="SOURCE_APPROVED", source_id="BACKDATED",
            source_sha256=hashlib.sha256(b"BACKDATED").hexdigest(),
            source_classification="NSE_SOURCE", security_id={}, details={},
            approved_at_utc="2024-06-01T12:00:00+00:00", environment="TEST")
        _append_event(self.context, payload, [self.signature(payload, "source")])
        _write_checkpoint(self.context, root)
        self.context = _load_context(self.trust, self.data, expected_environment="TEST")
        self.assertIsNone(_verified_event_for(self.context, event_type="SOURCE_APPROVED", source_id="BACKDATED",
            source_sha256=payload["source_sha256"]))

    def test_18_canonical_mapping_rejects_non_string_or_colliding_keys(self):
        with self.assertRaises(ValueError):
            canonical_bytes({1:"integer-key", "1":"string-key"})

    @unittest.expectedFailure
    def test_19_approval_requires_authenticated_distinct_submitter(self):
        payload = self.payload("SOURCE_APPROVED", details={})
        with self.assertRaises(TrustVerificationError):
            _append_event(self.context, payload, [self.signature(payload, "source")])


if __name__ == "__main__":
    unittest.main()
