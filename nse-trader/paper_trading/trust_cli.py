"""Offline operator interface for NSE paper-data trust administration.

This CLI is deliberately separate from import/strategy code. It never contacts
NSE and never places orders. Private keys are loaded only for the requested
interactive signing operation and passphrases are prompted, not command-line args.
"""
from __future__ import annotations

import argparse
import base64
import getpass
import json
from pathlib import Path
from .canonical import strict_json_loads

from .trust import (PRODUCTION_TRUST_DIR, approval_draft, checkpoint_approval_log,
                    generate_encrypted_ed25519_key, initialize_trust_root,
                    register_reviewer, revoke_reviewer, revocation_draft,
                    append_signed_approval, sign_approval_payload)


def _read_json(path: str) -> dict:
    value = strict_json_loads(Path(path).read_bytes())
    if not isinstance(value, dict):
        raise ValueError("Expected one JSON object")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline NSE paper-data trust administration")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init-root", help="Explicitly initialize a production trust root once")
    p.add_argument("--private-key", required=True, help="Offline root private PEM path, outside repo/data")
    p.add_argument("--data-root", required=True, help="Ordinary paper-data directory to exclude from key storage")

    p = sub.add_parser("new-reviewer-key", help="Generate an encrypted reviewer keypair")
    p.add_argument("--private-key", required=True)
    p.add_argument("--public-key", required=True, help="Raw Ed25519 public key output")
    p.add_argument("--data-root", required=True, help="Ordinary paper-data directory to exclude from key storage")

    p = sub.add_parser("register-reviewer", help="Root-authenticated reviewer registration")
    p.add_argument("--root-private-key", required=True)
    p.add_argument("--reviewer-id", required=True)
    p.add_argument("--public-key", required=True, help="Raw 32-byte public-key file")
    p.add_argument("--operator-sid", required=True, help="Reviewer SID verified out-of-band by the root administrator")
    p.add_argument("--roles", required=True, help="Comma-separated allowed roles")
    p.add_argument("--expires-at-utc", required=True, help="ISO 8601 timestamp with UTC offset")

    p = sub.add_parser("revoke-reviewer", help="Root-authenticated reviewer revocation")
    p.add_argument("--root-private-key", required=True)
    p.add_argument("--reviewer-id", required=True)

    p = sub.add_parser("draft", help="Create a production-bound unsigned approval draft")
    p.add_argument("--data-root", required=True)
    p.add_argument("--event-type", required=True)
    p.add_argument("--source-id", required=True)
    p.add_argument("--source-sha256", required=True)
    p.add_argument("--source-classification", required=True)
    p.add_argument("--details", required=True, help="JSON file containing reviewed signed details")
    p.add_argument("--security-id", help="Optional JSON file with exact security identity")
    p.add_argument("--output", required=True)

    p = sub.add_parser("draft-revocation", help="Create an administrator-signed approval-revocation draft")
    p.add_argument("--data-root", required=True)
    p.add_argument("--target-event-hash", required=True)
    p.add_argument("--reason", required=True)
    p.add_argument("--submitted-by", required=True)
    p.add_argument("--output", required=True)

    p = sub.add_parser("sign-payload", help="Sign a pre-reviewed canonical approval draft offline")
    p.add_argument("--payload", required=True, help="JSON draft file from the data steward")
    p.add_argument("--reviewer-id", required=True)
    p.add_argument("--private-key", required=True)
    p.add_argument("--output", required=True)

    p = sub.add_parser("approve-source", help="Validate and append a signed archived-source approval")
    p.add_argument("--metadata", required=True)
    p.add_argument("--archive-root", required=True)
    p.add_argument("--approval-log", required=True)
    p.add_argument("--envelope", required=True)

    p = sub.add_parser("approve-index", help="Validate and append a signed NSE index-history approval")
    p.add_argument("--metadata", required=True)
    p.add_argument("--archive-root", required=True)
    p.add_argument("--approval-log", required=True)
    p.add_argument("--envelope", required=True)

    p = sub.add_parser("revoke-approval", help="Append an admin-signed revocation without rewriting history")
    p.add_argument("--data-root", required=True)
    p.add_argument("--envelope", required=True)

    p = sub.add_parser("checkpoint", help="Offline root checkpoint of the verified approval log")
    p.add_argument("--data-root", required=True)
    p.add_argument("--root-private-key", required=True)

    args = parser.parse_args(argv)
    if args.command == "init-root":
        phrase = getpass.getpass("New root-key passphrase (12+ characters): ")
        public = PRODUCTION_TRUST_DIR / "root_public.ed25519"
        fingerprint = initialize_trust_root(PRODUCTION_TRUST_DIR, args.private_key, public,
                                            phrase, data_root=args.data_root, environment="PRODUCTION")
        print(f"Root fingerprint: {fingerprint}")
        print("Independently verify this fingerprint, then pin it in HKLM\\SOFTWARE\\NSEPaperTrust as RootFingerprint.")
    elif args.command == "new-reviewer-key":
        phrase = getpass.getpass("New reviewer-key passphrase (12+ characters): ")
        print(generate_encrypted_ed25519_key(args.private_key, args.public_key, phrase,
                                             forbidden_roots=(Path.cwd(), Path(args.data_root).resolve())))
    elif args.command == "register-reviewer":
        phrase = getpass.getpass("Root-key passphrase: ")
        public = base64.b64encode(Path(args.public_key).read_bytes()).decode("ascii")
        register_reviewer(PRODUCTION_TRUST_DIR, args.root_private_key, phrase,
            reviewer_id=args.reviewer_id, public_key_b64=public,
            roles=[x.strip() for x in args.roles.split(",") if x.strip()],
            expires_at_utc=args.expires_at_utc, operator_sid=args.operator_sid,
            environment="PRODUCTION")
    elif args.command == "revoke-reviewer":
        phrase = getpass.getpass("Root-key passphrase: ")
        revoke_reviewer(PRODUCTION_TRUST_DIR, args.root_private_key, phrase, args.reviewer_id)
    elif args.command == "sign-payload":
        phrase = getpass.getpass("Reviewer-key passphrase: ")
        payload = _read_json(args.payload)
        signature = sign_approval_payload(payload, reviewer_id=args.reviewer_id,
            private_key_path=args.private_key, passphrase=phrase)
        envelope = {"algorithm":"Ed25519", "payload":payload, "signatures":[signature]}
        Path(args.output).write_text(json.dumps(envelope, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    elif args.command == "draft":
        details = _read_json(args.details)
        security = _read_json(args.security_id) if args.security_id else None
        payload = approval_draft(args.data_root, event_type=args.event_type,
            source_id=args.source_id, source_sha256=args.source_sha256,
            source_classification=args.source_classification, details=details, security_id=security)
        Path(args.output).write_text(json.dumps(payload, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    elif args.command == "draft-revocation":
        payload = revocation_draft(args.data_root, target_event_hash=args.target_event_hash,
                                   reason=args.reason, submitted_by=args.submitted_by)
        Path(args.output).write_text(json.dumps(payload, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    elif args.command == "approve-source":
        envelope = _read_json(args.envelope)
        from .storage import approve_official_source
        approve_official_source(args.metadata, args.archive_root, args.approval_log,
                               signed_event=envelope)
    elif args.command == "approve-index":
        envelope = _read_json(args.envelope)
        from .storage import approve_official_index_source
        approve_official_index_source(args.metadata, args.archive_root, args.approval_log,
                                     signed_event=envelope)
    elif args.command == "revoke-approval":
        envelope = _read_json(args.envelope)
        payload = envelope.get("payload", {})
        if payload.get("event_type") != "APPROVAL_REVOKED":
            raise ValueError("Only an administrator-signed APPROVAL_REVOKED event can revoke an approval")
        append_signed_approval(args.data_root, payload, envelope.get("signatures", []))
    elif args.command == "checkpoint":
        phrase = getpass.getpass("Root-key passphrase: ")
        checkpoint_approval_log(args.data_root, root_private_path=args.root_private_key, passphrase=phrase)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
