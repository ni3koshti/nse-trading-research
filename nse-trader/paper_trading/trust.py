"""Ed25519 trust registry, signed event chain, and external checkpoint.

Production paths are fixed under ProgramData, outside paper market data. Test
contexts are private helpers and are never accepted by production entry points.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from .canonical import CanonicalizationError, canonical_bytes, strict_json_loads


SCHEMA_VERSION = 1
ZERO_HASH = "0" * 64
PRODUCTION_TRUST_DIR = Path(r"C:\ProgramData\NSEPaperTrust")
ROLE_BY_EVENT = {
    "SOURCE_APPROVED": ("source_reviewer", 1),
    "INDEX_APPROVED": ("source_reviewer", 1),
    "SECURITY_IDENTITY_APPROVED": ("security_identity_reviewer", 1),
    "ACTION_APPROVED": ("corporate_action_reviewer", 2),
    "COVERAGE_APPROVED": ("corporate_action_reviewer", 2),
    "CORPORATE_ACTION_COVERAGE_APPROVED": ("corporate_action_reviewer", 2),
    "APPROVAL_REVOKED": ("administrator", 1),
}


class TrustWorkflowUnavailable(ValueError, RuntimeError):
    """Raised when an approval cannot be authenticated and independently anchored."""


class TrustVerificationError(ValueError):
    pass


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _decode_b64(value: str, length: int, label: str) -> bytes:
    try:
        decoded = base64.b64decode(value, validate=True)
    except (ValueError, TypeError):
        raise TrustVerificationError(f"Malformed {label} base64") from None
    if len(decoded) != length:
        raise TrustVerificationError(f"Invalid {label} length")
    return decoded


def _private_key(path: str | Path, passphrase: str) -> Ed25519PrivateKey:
    try:
        key = serialization.load_pem_private_key(Path(path).read_bytes(),
            password=passphrase.encode("utf-8"))
    except (ValueError, TypeError, OSError) as exc:
        raise TrustVerificationError(f"Cannot load encrypted Ed25519 private key: {exc}") from None
    if not isinstance(key, Ed25519PrivateKey):
        raise TrustVerificationError("Unsupported private-key algorithm; Ed25519 is required")
    return key


def _public_raw(key: Ed25519PublicKey) -> bytes:
    return key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def generate_encrypted_ed25519_key(private_path: str | Path, public_path: str | Path,
                                   passphrase: str, *, forbidden_roots=()) -> str:
    """Explicit one-time key creation; refuses overwrite and forbidden locations."""
    private_path, public_path = Path(private_path).resolve(), Path(public_path).resolve()
    if not passphrase or len(passphrase) < 12:
        raise ValueError("Use a passphrase of at least 12 characters")
    for forbidden in forbidden_roots:
        base = Path(forbidden).resolve()
        if private_path == base or base in private_path.parents:
            raise ValueError("Private signing keys cannot be stored in data or repository directories")
    if private_path.exists() or public_path.exists():
        raise FileExistsError("Refusing to overwrite an existing key")
    private_path.parent.mkdir(parents=True, exist_ok=True)
    public_path.parent.mkdir(parents=True, exist_ok=True)
    key = Ed25519PrivateKey.generate()
    private_bytes = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.BestAvailableEncryption(passphrase.encode("utf-8")))
    public_bytes = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    # Exclusive creation prevents accidental replacement by a second init.
    with private_path.open("xb") as stream:
        stream.write(private_bytes)
    with public_path.open("xb") as stream:
        stream.write(public_bytes)
    return hashlib.sha256(public_bytes).hexdigest()


def _root_envelope(payload: dict, root_key: Ed25519PrivateKey) -> dict:
    encoded = base64.b64encode(root_key.sign(canonical_bytes(payload))).decode("ascii")
    return {"payload": payload, "algorithm": "Ed25519", "signature": encoded}


def initialize_trust_root(trust_dir: str | Path, root_private_path: str | Path,
                          root_public_path: str | Path, passphrase: str, *, data_root: str | Path,
                          environment="PRODUCTION") -> str:
    """Explicit bootstrap. Never called implicitly and refuses an existing root."""
    trust_dir = Path(trust_dir).resolve()
    root_private_path = Path(root_private_path).resolve()
    root_public_path = Path(root_public_path).resolve()
    data_root = Path(data_root).resolve()
    if root_public_path != (trust_dir / "root_public.ed25519").resolve():
        raise ValueError("Pinned public key must be stored as root_public.ed25519 in the trust directory")
    repository_root = Path(__file__).resolve().parents[2]
    for forbidden in (trust_dir, data_root, repository_root):
        if root_private_path == forbidden or forbidden in root_private_path.parents:
            raise ValueError("Root private key must be outside the repository, trust store, and paper-data directories")
    if environment == "PRODUCTION":
        if not trust_dir.is_dir():
            raise TrustWorkflowUnavailable("Provision and verify the protected Windows trust directory before root initialization")
        from .windows_security import verify_registry_key, verify_trust_directory
        verify_registry_key()
        import winreg
        settings = {}
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\NSEPaperTrust") as key:
            for name in ("ServiceSid", "RootFingerprint", "PaperDataRoot", "WitnessUrl",
                         "WitnessPublicKey", "WitnessClientCertificate", "WitnessClientPrivateKey"):
                settings[name] = winreg.QueryValueEx(key, name)[0]
        service_sid = settings["ServiceSid"]
        verify_trust_directory(trust_dir, service_sid=service_sid)
    else:
        trust_dir.mkdir(parents=True, exist_ok=True)
    pin_path = trust_dir / "root_fingerprint.sha256"
    registry_path = trust_dir / "reviewers.json"
    checkpoint_path = trust_dir / "checkpoint.json"
    public_path = Path(root_public_path)
    if (any(p.exists() for p in (pin_path, registry_path, checkpoint_path))
            or (environment != "PRODUCTION" and root_private_path.exists())
            or (environment == "PRODUCTION" and not root_private_path.is_file())):
        raise FileExistsError("Trust root already exists; refusing silent reinitialization")
    if environment == "PRODUCTION":
        if not public_path.is_file():
            raise TrustWorkflowUnavailable(
                "Import the separately generated offline root public key into the provisioned trust directory first")
        from .windows_security import current_windows_sid, verify_private_key_file, verify_trust_file
        verify_trust_file(public_path, service_sid=service_sid)
        verify_private_key_file(root_private_path, owner_sid=current_windows_sid())
        key = _private_key(root_private_path, passphrase)
        pub_candidate = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        pub = public_path.read_bytes()
        if pub != pub_candidate:
            raise TrustVerificationError("Offline root private key does not match the provisioned public key")
        digest = hashlib.sha256(pub).hexdigest()
        if digest.lower() != settings.get("RootFingerprint", "").lower():
            raise TrustVerificationError("Offline root does not match the HKLM root fingerprint")
    else:
        if public_path.exists():
            raise FileExistsError("Trust root already exists; refusing silent reinitialization")
        digest = generate_encrypted_ed25519_key(root_private_path, public_path, passphrase,
                                                 forbidden_roots=(trust_dir, data_root, repository_root))
    pub = public_path.read_bytes()
    pin_path.write_text(digest + "\n", encoding="ascii")
    key = _private_key(root_private_path, passphrase)
    registry_payload = {"schema_version": SCHEMA_VERSION, "environment": environment,
                        "data_root":str(data_root),
                        "registry_revision": 0, "reviewers": {}, "reviewer_history": [],
                        "key_fingerprints": {}}
    registry_envelope = _root_envelope(registry_payload, key)
    registry_path.write_text(json.dumps(registry_envelope, sort_keys=True, indent=2) + "\n",
                             encoding="utf-8")
    checkpoint_payload = {"schema_version": SCHEMA_VERSION, "environment": environment,
                          "sequence": 0, "head_hash": ZERO_HASH, "updated_at_utc": _utc_now()}
    checkpoint_envelope = _root_envelope(checkpoint_payload, key)
    if environment == "PRODUCTION":
        settings = {}
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\NSEPaperTrust") as winreg_key:
            for name in ("RootFingerprint", "PaperDataRoot", "WitnessUrl", "WitnessPublicKey",
                         "WitnessClientCertificate", "WitnessClientPrivateKey"):
                settings[name] = winreg.QueryValueEx(winreg_key, name)[0]
        from .witness import RemoteWitness
        witness = RemoteWitness.from_registry_values(settings)
        bootstrap = witness.bootstrap_root(root_fingerprint=digest,
            registry_envelope=registry_envelope, checkpoint_envelope=checkpoint_envelope)
        receipt = witness.verify_signed_envelope(bootstrap, "root bootstrap receipt")
        checkpoint_receipt = receipt.get("checkpoint_receipt")
        expected_registry_sha = hashlib.sha256(canonical_bytes(registry_payload)).hexdigest()
        if (receipt.get("root_fingerprint") != digest
                or receipt.get("registry_sha256") != expected_registry_sha
                or receipt.get("checkpoint_sha256") != hashlib.sha256(canonical_bytes(checkpoint_envelope)).hexdigest()
                or receipt.get("registry_revision") != 0):
            raise TrustVerificationError("Witness bootstrap receipt does not bind the initialized trust root")
        verified_checkpoint_receipt = witness.verify_signed_envelope(
            checkpoint_receipt, "initial checkpoint receipt")
        expected_checkpoint_sha = hashlib.sha256(canonical_bytes(checkpoint_envelope)).hexdigest()
        if (verified_checkpoint_receipt.get("checkpoint_sha256") != expected_checkpoint_sha
                or verified_checkpoint_receipt.get("sequence") != 0
                or verified_checkpoint_receipt.get("head_hash") != ZERO_HASH
                or verified_checkpoint_receipt.get("previous_checkpoint_hash") != ZERO_HASH):
            raise TrustVerificationError("Initial witness checkpoint receipt does not bind the empty root checkpoint")
        state = witness.get_state()
        if (state.get("root_fingerprint") != digest or state.get("event_sequence") != 0
                or state.get("event_head_hash") != ZERO_HASH or state.get("checkpoint_sequence") != 0
                or state.get("checkpoint_head_hash") != ZERO_HASH
                or state.get("registry_sha256") != expected_registry_sha):
            raise TrustVerificationError("Remote witness bootstrap did not establish the expected empty root state")
        wrapper = {"root_checkpoint":checkpoint_envelope, "witness_receipt":checkpoint_receipt}
        checkpoint_path.write_text(json.dumps(wrapper, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    else:
        checkpoint_path.write_text(json.dumps(checkpoint_envelope, sort_keys=True, indent=2) + "\n",
                                   encoding="utf-8")
    return hashlib.sha256(pub).hexdigest()


def _verify_root_envelope_value(envelope: dict, root_public: Ed25519PublicKey, label: str) -> dict:
    try:
        if envelope.get("algorithm") != "Ed25519" or not isinstance(envelope.get("payload"), dict):
            raise TrustVerificationError("Unsupported or malformed root-signed document")
        signature = _decode_b64(envelope.get("signature"), 64, "root signature")
        root_public.verify(signature, canonical_bytes(envelope["payload"]))
        return envelope["payload"]
    except InvalidSignature:
        raise TrustVerificationError(f"Invalid root signature: {label}") from None
    except (OSError, json.JSONDecodeError, AttributeError, CanonicalizationError) as exc:
        raise TrustVerificationError(f"Cannot read root-signed {label}: {exc}") from None


def _verify_root_envelope(path: Path, root_public: Ed25519PublicKey) -> dict:
    try:
        envelope = strict_json_loads(path.read_bytes())
    except (OSError, CanonicalizationError) as exc:
        raise TrustVerificationError(f"Cannot read root-signed {path.name}: {exc}") from None
    return _verify_root_envelope_value(envelope, root_public, path.name)


class _TrustContext:
    def __init__(self, trust_dir: Path, data_root: Path, environment: str,
                 root_public: Ed25519PublicKey, registry: dict, checkpoint: dict,
                 *, witness=None, witness_state=None, registry_envelope=None,
                 checkpoint_envelope=None, witness_receipt=None, service_sid=None):
        self.trust_dir, self.data_root, self.environment = trust_dir, data_root, environment
        self.root_public, self.registry, self.checkpoint = root_public, registry, checkpoint
        self.witness, self.witness_state = witness, witness_state
        self.registry_envelope, self.checkpoint_envelope = registry_envelope, checkpoint_envelope
        self.witness_receipt, self.service_sid = witness_receipt, service_sid


def _load_context(trust_dir: str | Path, data_root: str | Path, *, expected_environment: str,
                  pinned_fingerprint: str | None = None) -> _TrustContext:
    trust_dir, data_root = Path(trust_dir).resolve(), Path(data_root).resolve()
    production_settings = None
    service_sid = None
    if expected_environment == "PRODUCTION":
        if trust_dir != PRODUCTION_TRUST_DIR.resolve() or pinned_fingerprint is not None:
            raise TrustVerificationError("Production trust must use the fixed ProgramData root and HKLM pin")
        try:
            import winreg
            from .windows_security import verify_registry_key
            verify_registry_key()
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\NSEPaperTrust") as key:
                production_settings = {name:winreg.QueryValueEx(key, name)[0] for name in (
                    "RootFingerprint", "ServiceSid", "PaperDataRoot", "WitnessUrl", "WitnessPublicKey",
                    "WitnessClientCertificate", "WitnessClientPrivateKey")}
            service_sid = production_settings["ServiceSid"]
            from .windows_security import verify_trust_directory
            verify_trust_directory(trust_dir, service_sid=service_sid)
        except (OSError, ImportError, KeyError) as exc:
            raise TrustWorkflowUnavailable(f"Protected Windows trust storage is not provisioned safely: {exc}") from None
    if trust_dir == data_root or data_root in trust_dir.parents:
        raise TrustVerificationError("Trust root/checkpoint must be outside the ordinary paper-data directory")
    try:
        raw_public_path = trust_dir / "root_public.ed25519"
        if expected_environment == "PRODUCTION":
            from .windows_security import verify_trust_file
            verify_trust_file(raw_public_path, service_sid=service_sid)
        raw_public = raw_public_path.read_bytes()
        if pinned_fingerprint is None:
            if expected_environment == "PRODUCTION":
                pinned_fingerprint = production_settings["RootFingerprint"]
            else:
                pinned_fingerprint = (trust_dir / "root_fingerprint.sha256").read_text(encoding="ascii")
        pin = str(pinned_fingerprint).strip().lower()
        if len(raw_public) != 32 or not re.fullmatch(r"[0-9a-f]{64}", pin):
            raise TrustVerificationError("Malformed independently pinned root key")
        fingerprint = hashlib.sha256(raw_public).hexdigest()
        if fingerprint != pin:
            raise TrustVerificationError("Root key does not match the manually pinned fingerprint")
        root_public = Ed25519PublicKey.from_public_bytes(raw_public)
    except OSError as exc:
        raise TrustWorkflowUnavailable(f"Protected trust root is not provisioned: {exc}") from None
    if expected_environment == "PRODUCTION":
        from .windows_security import verify_trust_file
        verify_trust_file(trust_dir / "reviewers.json", service_sid=service_sid)
        verify_trust_file(trust_dir / "checkpoint.json", service_sid=service_sid)
    registry_envelope = strict_json_loads((trust_dir / "reviewers.json").read_bytes())
    registry = _verify_root_envelope_value(registry_envelope, root_public, "reviewers.json")
    checkpoint_container = strict_json_loads((trust_dir / "checkpoint.json").read_bytes())
    if expected_environment == "PRODUCTION":
        if set(checkpoint_container) != {"root_checkpoint", "witness_receipt"}:
            raise TrustVerificationError("Production checkpoint lacks its external witness receipt")
        checkpoint_envelope = checkpoint_container["root_checkpoint"]
        witness_receipt = checkpoint_container["witness_receipt"]
    else:
        checkpoint_envelope = checkpoint_container
        witness_receipt = None
    checkpoint = _verify_root_envelope_value(checkpoint_envelope, root_public, "checkpoint.json")
    if registry.get("schema_version") != SCHEMA_VERSION or checkpoint.get("schema_version") != SCHEMA_VERSION:
        raise TrustVerificationError("Unsupported root-signed registry/checkpoint schema version")
    if registry.get("environment") != expected_environment or checkpoint.get("environment") != expected_environment:
        raise TrustVerificationError("Test and production trust registries cannot be interchanged")
    fingerprints = registry.get("key_fingerprints", {})
    if not isinstance(fingerprints, dict):
        raise TrustVerificationError("Reviewer key fingerprint history is malformed")
    observed = set()
    for reviewer_id, row in registry.get("reviewers", {}).items():
        key_bytes = _decode_b64(row.get("public_key_b64"), 32, "reviewer public key")
        fingerprint = hashlib.sha256(key_bytes).hexdigest()
        if fingerprint in observed or row.get("key_fingerprint_sha256") != fingerprint:
            raise TrustVerificationError("Reviewer public key is duplicated or has a mismatched fingerprint")
        observed.add(fingerprint)
        history = fingerprints.get(fingerprint)
        if not history or history.get("reviewer_id") != reviewer_id:
            raise TrustVerificationError("Reviewer public key is missing from root-signed fingerprint history")
        if expected_environment == "PRODUCTION" and not re.fullmatch(r"S-1-(?:\d+-)+\d+", row.get("operator_sid", "")):
            raise TrustVerificationError("Production reviewer entry lacks its root-verified operator SID")
    return _TrustContext(trust_dir, data_root, expected_environment, root_public, registry, checkpoint,
                         registry_envelope=registry_envelope, checkpoint_envelope=checkpoint_envelope,
                         witness_receipt=witness_receipt, service_sid=service_sid)


def _production_context(data_root: str | Path) -> _TrustContext:
    try:
        context = _load_context(PRODUCTION_TRUST_DIR, data_root, expected_environment="PRODUCTION")
        from .witness import RemoteWitness, WitnessError
        settings = {}
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\NSEPaperTrust") as key:
            for name in ("RootFingerprint", "ServiceSid", "WitnessUrl", "WitnessPublicKey",
                         "WitnessClientCertificate", "WitnessClientPrivateKey", "PaperDataRoot"):
                settings[name] = winreg.QueryValueEx(key, name)[0]
        registered_data_root = Path(settings["PaperDataRoot"]).resolve()
        if Path(data_root).resolve() != registered_data_root:
            raise TrustVerificationError("Requested data root differs from the independently provisioned paper-data root")
        if Path(context.registry.get("data_root", "")).resolve() != registered_data_root:
            raise TrustVerificationError("Root-signed reviewer registry is bound to a different paper-data root")
        context.witness = RemoteWitness.from_registry_values(settings)
        state = context.witness.get_state()
        root_fingerprint = hashlib.sha256(_public_raw(context.root_public)).hexdigest()
        registry_hash = hashlib.sha256(canonical_bytes(context.registry)).hexdigest()
        if (state.get("root_fingerprint") != root_fingerprint
                or state.get("registry_revision") != context.registry.get("registry_revision")
                or state.get("registry_sha256") != registry_hash):
            raise TrustVerificationError("Local root/reviewer registry differs from independent witness state")
        local_sequence, local_head = _current_head(context.data_root)
        if (state.get("event_sequence") != local_sequence
                or state.get("event_head_hash") != local_head
                or state.get("checkpoint_sequence") != context.checkpoint.get("sequence")
                or state.get("checkpoint_head_hash") != context.checkpoint.get("head_hash")):
            raise TrustVerificationError("Local log/checkpoint differs from independent witness state")
        receipt = context.witness.verify_signed_envelope(context.witness_receipt, "checkpoint receipt")
        expected_checkpoint_hash = hashlib.sha256(canonical_bytes(context.checkpoint_envelope)).hexdigest()
        if (receipt.get("checkpoint_sha256") != expected_checkpoint_hash
                or receipt.get("sequence") != context.checkpoint.get("sequence")
                or receipt.get("head_hash") != context.checkpoint.get("head_hash")
                or receipt.get("sequence") != state.get("checkpoint_sequence")
                or receipt.get("head_hash") != state.get("checkpoint_head_hash")):
            raise TrustVerificationError("Checkpoint receipt does not match the independent witness head")
        context.witness_state = state
        return context
    except (OSError, ImportError, FileNotFoundError) as exc:
        raise TrustWorkflowUnavailable(f"Protected trust root or independent HKLM pin is unavailable: {exc}") from None


def _reviewer(context: _TrustContext, reviewer_id: str, role: str, at_utc: str) -> Ed25519PublicKey:
    row = context.registry.get("reviewers", {}).get(reviewer_id)
    if not row or row.get("algorithm") != "Ed25519" or role not in row.get("roles", []):
        raise TrustVerificationError("Unknown reviewer or unauthorized reviewer role")
    try:
        approved_at = datetime.fromisoformat(at_utc.replace("Z", "+00:00"))
        starts = datetime.fromisoformat(row["registered_at_utc"].replace("Z", "+00:00"))
        expires = datetime.fromisoformat(row["expires_at_utc"].replace("Z", "+00:00"))
    except (KeyError, ValueError, TypeError):
        raise TrustVerificationError("Reviewer registration timestamps are malformed") from None
    if (approved_at.tzinfo is None or starts.tzinfo is None or expires.tzinfo is None
            or approved_at.utcoffset() != timedelta(0)):
        raise TrustVerificationError("Approval timestamp must be timezone-aware UTC")
    if not starts <= approved_at < expires:
        raise TrustVerificationError("Reviewer key was not valid at approval time")
    revoked = row.get("revoked_at_utc")
    if revoked:
        revoked_at = datetime.fromisoformat(revoked.replace("Z", "+00:00"))
        if revoked_at.tzinfo is None or revoked_at <= approved_at:
            raise TrustVerificationError("Reviewer key was revoked before this approval")
    key = _decode_b64(row.get("public_key_b64"), 32, "reviewer public key")
    fingerprint = hashlib.sha256(key).hexdigest()
    if row.get("key_fingerprint_sha256") != fingerprint:
        raise TrustVerificationError("Reviewer key fingerprint does not match the registered key")
    history = context.registry.get("key_fingerprints", {}).get(fingerprint)
    if not history or history.get("reviewer_id") != reviewer_id:
        raise TrustVerificationError("Reviewer key fingerprint history is inconsistent")
    return Ed25519PublicKey.from_public_bytes(key)


def _event_hash(envelope: dict) -> str:
    return hashlib.sha256(canonical_bytes(envelope)).hexdigest()


def _verify_log(context: _TrustContext, *, allow_uncheckpointed_tail: bool = False) -> list[dict]:
    log_path = context.data_root / "trust_events.jsonl"
    if not log_path.is_file():
        if context.checkpoint.get("sequence") != 0 or context.checkpoint.get("head_hash") != ZERO_HASH:
            raise TrustVerificationError("Approval log is missing while checkpoint records events")
        return []
    events, prev, sequence, hashes = [], ZERO_HASH, 0, []
    for line_no, line in enumerate(log_path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            raise TrustVerificationError(f"Blank approval event at line {line_no}")
        try:
            envelope = strict_json_loads(line)
            payload = envelope["payload"]
            signatures = envelope["signatures"]
            if envelope.get("algorithm") != "Ed25519" or not isinstance(payload, dict) or not isinstance(signatures, list):
                raise TrustVerificationError("Malformed signed event envelope")
            sequence += 1
            if payload.get("schema_version") != SCHEMA_VERSION or payload.get("sequence") != sequence:
                raise TrustVerificationError("Approval log sequence/schema mismatch")
            if payload.get("previous_hash") != prev or payload.get("environment") != context.environment:
                raise TrustVerificationError("Approval log chain/environment mismatch")
            event_type = payload.get("event_type")
            if event_type not in ROLE_BY_EVENT:
                raise TrustVerificationError("Unsupported approval event type")
            role, minimum = ROLE_BY_EVENT[event_type]
            receipt_payload = None
            if context.environment == "PRODUCTION":
                signed_receipt = envelope.get("witness_receipt")
                if context.witness is None or not isinstance(signed_receipt, dict):
                    raise TrustVerificationError("Production approval lacks an independent witness receipt")
                body = {"algorithm":envelope["algorithm"], "payload":payload, "signatures":signatures}
                receipt_payload = context.witness.verify_event_receipt(body, signed_receipt)
                if receipt_payload.get("root_fingerprint") != hashlib.sha256(_public_raw(context.root_public)).hexdigest():
                    raise TrustVerificationError("Witness receipt is bound to a different trust root")
            seen = set()
            fingerprints = set()
            if context.environment == "PRODUCTION":
                details = payload.get("details")
                submitter_sid = details.get("submitted_by_sid") if isinstance(details, dict) else None
                if not isinstance(submitter_sid, str) or not re.fullmatch(r"S-1-(?:\d+-)+\d+", submitter_sid):
                    raise TrustVerificationError("Persisted production approval lacks authenticated submitter identity")
            for item in signatures:
                rid = item.get("reviewer_id")
                if not rid or rid in seen:
                    raise TrustVerificationError("Missing or duplicate signing reviewer")
                seen.add(rid)
                auth_time = (receipt_payload["received_at_utc"] if receipt_payload else
                             payload.get("approved_at_utc", ""))
                key = _reviewer(context, rid, role, auth_time)
                row = context.registry["reviewers"][rid]
                if context.environment == "PRODUCTION" and row.get("operator_sid") == submitter_sid:
                    raise TrustVerificationError("Persisted approval was signed by its authenticated submitter")
                fingerprint = row["key_fingerprint_sha256"]
                if fingerprint in fingerprints:
                    raise TrustVerificationError("Two-person approval requires distinct reviewer key fingerprints")
                fingerprints.add(fingerprint)
                signature = _decode_b64(item.get("signature"), 64, "reviewer signature")
                key.verify(signature, canonical_bytes(payload))
            if len(seen) < minimum:
                raise TrustVerificationError("Approval lacks the required number of distinct reviewers")
            prev = _event_hash(envelope)
            envelope["event_hash"] = prev
            if event_type == "APPROVAL_REVOKED":
                target_hash = payload.get("details", {}).get("target_event_hash")
                target = next((e for e in events if e.get("event_hash") == target_hash), None)
                if (target is None or target["payload"].get("event_type") == "APPROVAL_REVOKED"
                        or not payload.get("details", {}).get("reason", "").strip()):
                    raise TrustVerificationError("Revocation must identify an earlier approval and give a reason")
                original = target["payload"]
                if any(payload.get(k) != original.get(k) for k in
                       ("source_id", "source_sha256", "source_classification", "security_id")):
                    raise TrustVerificationError("Revocation source binding differs from its target approval")
            events.append(envelope)
            hashes.append(prev)
        except InvalidSignature:
            raise TrustVerificationError(f"Invalid event signature at line {line_no}") from None
        except (OSError, json.JSONDecodeError, KeyError, TypeError, AttributeError, CanonicalizationError) as exc:
            raise TrustVerificationError(f"Malformed approval event at line {line_no}: {exc}") from None
    cp = context.checkpoint
    checkpoint_sequence = cp.get("sequence")
    checkpoint_head = cp.get("head_hash")
    if (not isinstance(checkpoint_sequence, int) or checkpoint_sequence < 0
            or checkpoint_sequence > sequence):
        raise TrustVerificationError("Approval log is shorter than its independently stored checkpoint")
    prefix_head = ZERO_HASH if checkpoint_sequence == 0 else hashes[checkpoint_sequence - 1]
    if checkpoint_head != prefix_head:
        raise TrustVerificationError("Checkpointed approval-log prefix has changed")
    if not allow_uncheckpointed_tail and (checkpoint_sequence != sequence or checkpoint_head != prev):
        raise TrustVerificationError("Approval log does not match independently stored checkpoint")
    return events


def _current_head(data_root: Path) -> tuple[int, str]:
    path = data_root / "trust_events.jsonl"
    if not path.exists():
        return 0, ZERO_HASH
    seq, head = 0, ZERO_HASH
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            raise TrustVerificationError("Blank approval log line")
        seq += 1
        try:
            head = _event_hash(strict_json_loads(line))
        except (CanonicalizationError, TypeError, ValueError) as exc:
            raise TrustVerificationError(f"Malformed approval log JSON at event {seq}: {exc}") from None
    return seq, head


def _make_event_payload(data_root: str | Path, *, event_type: str, source_id: str,
                        source_sha256: str, source_classification: str,
                        security_id: dict | None, details: dict, approved_at_utc: str | None = None,
                        environment="PRODUCTION") -> dict:
    data_root = Path(data_root).resolve()
    if event_type not in ROLE_BY_EVENT:
        raise ValueError("Unsupported approval event")
    if not re.fullmatch(r"[0-9a-f]{64}", source_sha256):
        raise ValueError("Source SHA-256 must be lowercase hexadecimal")
    sequence, previous = _current_head(data_root)
    return {"schema_version": SCHEMA_VERSION, "environment": environment,
        "sequence": sequence + 1, "previous_hash": previous, "event_type": event_type,
        "source_id": source_id, "source_sha256": source_sha256,
        "source_classification": source_classification, "security_id": security_id or {},
        "details": details, "approved_at_utc": approved_at_utc or _utc_now()}


def _sign_payload_for_tests(payload: dict, reviewer_private: Ed25519PrivateKey, reviewer_id: str) -> dict:
    return {"reviewer_id": reviewer_id,
            "signature": base64.b64encode(reviewer_private.sign(canonical_bytes(payload))).decode("ascii")}


def _append_event(context: _TrustContext, payload: dict, signatures: list[dict],
                  *, witness_receipt: dict | None = None) -> dict:
    # Verify against the test/prod registry and correct chain before append.
    role, minimum = ROLE_BY_EVENT.get(payload.get("event_type"), (None, None))
    if role is None or len(signatures) < minimum:
        raise TrustVerificationError("Approval event type or reviewer count is invalid")
    sequence, previous = _current_head(context.data_root)
    if (payload.get("sequence") != sequence + 1 or payload.get("previous_hash") != previous
            or payload.get("environment") != context.environment
            or not re.fullmatch(r"[0-9a-f]{64}", payload.get("source_sha256", ""))):
        raise TrustVerificationError("Signed event is stale or not bound to the current source log")
    if context.environment == "PRODUCTION" and not witness_receipt:
        raise TrustVerificationError("Production event must be receipted by the independent witness first")
    if context.environment == "PRODUCTION":
        details = payload.get("details")
        submitter_sid = details.get("submitted_by_sid") if isinstance(details, dict) else None
        if not isinstance(submitter_sid, str) or not submitter_sid.startswith("S-1-"):
            raise TrustVerificationError("Authenticated Windows submitter SID is required")
        for item in signatures:
            row = context.registry.get("reviewers", {}).get(item.get("reviewer_id"), {})
            if row.get("operator_sid") == submitter_sid:
                raise TrustVerificationError("An authenticated submitter cannot approve their own import/action")
        receipt_body = {"algorithm":"Ed25519", "payload":payload, "signatures":signatures}
        receipt_payload = context.witness.verify_event_receipt(receipt_body, witness_receipt)
        auth_time = receipt_payload["received_at_utc"]
    else:
        auth_time = payload["approved_at_utc"]
    seen = set()
    fingerprints = set()
    for item in signatures:
        rid = item.get("reviewer_id")
        if rid in seen:
            raise TrustVerificationError("Two-person approvals require distinct reviewers")
        seen.add(rid)
        submitter = payload.get("details", {}).get("submitted_by")
        if submitter and submitter == rid:
            raise TrustVerificationError("A reviewer cannot approve their own submitted import/action")
        key = _reviewer(context, rid, role, auth_time)
        row = context.registry["reviewers"][rid]
        fingerprint = row.get("key_fingerprint_sha256")
        if fingerprint in fingerprints:
            raise TrustVerificationError("Two-person approval requires different reviewer public keys")
        fingerprints.add(fingerprint)
        try:
            key.verify(_decode_b64(item.get("signature"), 64, "reviewer signature"), canonical_bytes(payload))
        except InvalidSignature:
            raise TrustVerificationError("Reviewer signature does not match the complete event payload") from None
    envelope = {"algorithm": "Ed25519", "payload": payload, "signatures": signatures}
    if context.environment == "PRODUCTION":
        envelope["witness_receipt"] = witness_receipt
    path = context.data_root / "trust_events.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(envelope, sort_keys=True, separators=(",", ":")) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    return envelope


def _write_checkpoint(context: _TrustContext, root_private: Ed25519PrivateKey) -> dict:
    if context.environment == "PRODUCTION":
        raise TrustWorkflowUnavailable("Production checkpoints must be advanced through the remote witness")
    sequence, head = _current_head(context.data_root)
    payload = {"schema_version": SCHEMA_VERSION, "environment": context.environment,
               "sequence": sequence, "head_hash": head, "updated_at_utc": _utc_now()}
    envelope = _root_envelope(payload, root_private)
    dest = context.trust_dir / "checkpoint.json"
    temp = dest.with_suffix(".json.tmp")
    temp.write_text(json.dumps(envelope, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, dest)
    context.checkpoint = payload
    return payload


def _verified_event_for(context: _TrustContext, *, event_type: str, source_id: str,
                        source_sha256: str, security_id: dict | None = None) -> dict | None:
    events = _verify_log(context)
    revoked = {e["payload"].get("details", {}).get("target_event_hash")
               for e in events if e["payload"].get("event_type") == "APPROVAL_REVOKED"}
    matches = []
    for event in events:
        payload = event["payload"]
        signer_revoked = any(context.registry.get("reviewers", {}).get(sig["reviewer_id"], {})
                             .get("revoked_at_utc") for sig in event.get("signatures", []))
        if (payload.get("event_type") == event_type and payload.get("source_id") == source_id
                and payload.get("source_sha256") == source_sha256
                and (security_id is None or payload.get("security_id") == security_id)
                and event.get("event_hash") not in revoked and not signer_revoked):
            matches.append(event)
    return matches[-1] if matches else None


def verify_source_approval(data_root: str | Path, *, source_id: str, source_sha256: str,
                           source_classification: str, security_id: dict | None = None) -> bool:
    return verify_protected_approval(data_root, event_type="SOURCE_APPROVED", source_id=source_id,
        source_sha256=source_sha256, source_classification=source_classification, security_id=security_id)


def verify_index_approval(data_root: str | Path, *, source_id: str, source_sha256: str,
                          source_classification: str = "NSE_INDEX_SOURCE") -> bool:
    return verify_protected_approval(data_root, event_type="INDEX_APPROVED", source_id=source_id,
        source_sha256=source_sha256, source_classification=source_classification)


def register_reviewer(trust_dir: str | Path, root_private_path: str | Path, passphrase: str,
                      *, reviewer_id: str, public_key_b64: str, roles: list[str],
                      expires_at_utc: str, operator_sid: str | None = None,
                      environment="PRODUCTION") -> None:
    if not reviewer_id or not set(roles) or set(roles) - {
            "source_reviewer", "security_identity_reviewer", "corporate_action_reviewer", "administrator"}:
        raise ValueError("Reviewer ID and supported roles are required")
    key_bytes = _decode_b64(public_key_b64, 32, "reviewer public key")
    Ed25519PublicKey.from_public_bytes(key_bytes)
    trust_dir = Path(trust_dir).resolve()
    production_context = None
    if environment == "PRODUCTION":
        if trust_dir != PRODUCTION_TRUST_DIR.resolve():
            raise TrustVerificationError("Production reviewer registry path is fixed under ProgramData")
        current_registry = strict_json_loads((trust_dir / "reviewers.json").read_bytes())
        data_root = current_registry.get("payload", {}).get("data_root")
        production_context = _production_context(data_root)
        if not isinstance(operator_sid, str) or not re.fullmatch(r"S-1-(?:\d+-)+\d+", operator_sid):
            raise ValueError("Production reviewer registration requires an authenticated Windows operator SID")
    root_key = _private_key(root_private_path, passphrase)
    if environment == "PRODUCTION":
        from .windows_security import current_windows_sid, verify_private_key_file
        verify_private_key_file(root_private_path, owner_sid=current_windows_sid())
    root_public = root_key.public_key()
    registry_path = trust_dir / "reviewers.json"
    current = _verify_root_envelope(registry_path, root_public)
    if current.get("schema_version") != SCHEMA_VERSION:
        raise TrustVerificationError("Unsupported reviewer-registry schema version")
    if current.get("environment") != environment:
        raise TrustVerificationError("Cannot register a key in a different trust environment")
    if reviewer_id in current.get("reviewers", {}):
        raise ValueError("Reviewer ID already exists")
    expiry = datetime.fromisoformat(expires_at_utc.replace("Z", "+00:00"))
    if expiry.tzinfo is None:
        raise ValueError("Reviewer expiry must be timezone-aware UTC")
    now = _utc_now()
    current.setdefault("reviewer_history", [])
    fingerprint = hashlib.sha256(key_bytes).hexdigest()
    key_history = current.setdefault("key_fingerprints", {})
    if fingerprint in key_history:
        raise ValueError("Reviewer public key fingerprint was previously registered or revoked")
    key_history[fingerprint] = {"reviewer_id":reviewer_id, "registered_at_utc":now,
                                "revoked_at_utc":None}
    current["reviewers"][reviewer_id] = {"algorithm":"Ed25519", "public_key_b64":public_key_b64,
        "key_fingerprint_sha256":fingerprint, "roles":sorted(set(roles)), "registered_at_utc":now,
        "expires_at_utc":expiry.astimezone(timezone.utc).isoformat(), "revoked_at_utc":None,
        "operator_sid":operator_sid}
    current["registry_revision"] = int(current.get("registry_revision", 0)) + 1
    current["reviewer_history"].append({"event":"REGISTERED", "reviewer_id":reviewer_id,
                                        "at_utc":now, "roles":sorted(set(roles))})
    envelope = _root_envelope(current, root_key)
    if production_context:
        result = production_context.witness.register_registry(registry_envelope=envelope,
            expected_revision=production_context.registry.get("registry_revision", 0),
            previous_sha256=hashlib.sha256(canonical_bytes(production_context.registry)).hexdigest())
        result_payload = production_context.witness.verify_signed_envelope(result, "registry receipt")
        expected_hash = hashlib.sha256(canonical_bytes(current)).hexdigest()
        if (result_payload.get("registry_revision") != current["registry_revision"]
                or result_payload.get("registry_sha256") != expected_hash):
            raise TrustVerificationError("Witness did not record this reviewer-registry revision")
    temp = registry_path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(envelope, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, registry_path)


def revoke_reviewer(trust_dir: str | Path, root_private_path: str | Path, passphrase: str,
                    reviewer_id: str) -> None:
    trust_dir, root_key = Path(trust_dir).resolve(), _private_key(root_private_path, passphrase)
    current_envelope = strict_json_loads((trust_dir / "reviewers.json").read_bytes())
    environment = current_envelope.get("payload", {}).get("environment")
    production_context = None
    if environment == "PRODUCTION":
        if trust_dir != PRODUCTION_TRUST_DIR.resolve():
            raise TrustVerificationError("Production reviewer registry path is fixed under ProgramData")
        production_context = _production_context(current_envelope["payload"].get("data_root"))
        from .windows_security import current_windows_sid, verify_private_key_file
        verify_private_key_file(root_private_path, owner_sid=current_windows_sid())
    registry_path = trust_dir / "reviewers.json"
    registry = _verify_root_envelope(registry_path, root_key.public_key())
    if reviewer_id not in registry.get("reviewers", {}):
        raise KeyError(reviewer_id)
    if registry["reviewers"][reviewer_id].get("revoked_at_utc"):
        raise ValueError("Reviewer is already revoked")
    now = _utc_now()
    registry["reviewers"][reviewer_id]["revoked_at_utc"] = now
    fingerprint = registry["reviewers"][reviewer_id].get("key_fingerprint_sha256")
    if fingerprint in registry.get("key_fingerprints", {}):
        registry["key_fingerprints"][fingerprint]["revoked_at_utc"] = now
    registry.setdefault("reviewer_history", []).append({"event":"REVOKED", "reviewer_id":reviewer_id,
                                                         "at_utc":now})
    registry["registry_revision"] = int(registry.get("registry_revision", 0)) + 1
    envelope = _root_envelope(registry, root_key)
    if production_context:
        result = production_context.witness.register_registry(registry_envelope=envelope,
            expected_revision=production_context.registry.get("registry_revision", 0),
            previous_sha256=hashlib.sha256(canonical_bytes(production_context.registry)).hexdigest())
        result_payload = production_context.witness.verify_signed_envelope(result, "registry receipt")
        expected_hash = hashlib.sha256(canonical_bytes(registry)).hexdigest()
        if (result_payload.get("registry_revision") != registry["registry_revision"]
                or result_payload.get("registry_sha256") != expected_hash):
            raise TrustVerificationError("Witness did not record this reviewer revocation")
    temp = registry_path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(envelope, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, registry_path)


def approval_draft(data_root: str | Path, *, event_type: str, source_id: str,
                   source_sha256: str, source_classification: str, details: dict,
                   security_id: dict | None = None) -> dict:
    """Build a production approval payload; it does not itself grant trust."""
    context = _production_context(data_root)
    _verify_log(context)
    signed_details = dict(details)
    from .windows_security import current_windows_sid
    submitter_sid = current_windows_sid()
    if signed_details.get("submitted_by_sid") not in (None, submitter_sid):
        raise TrustVerificationError("Caller-supplied submitter SID differs from the authenticated Windows principal")
    signed_details["submitted_by_sid"] = submitter_sid
    return _make_event_payload(data_root, event_type=event_type, source_id=source_id,
        source_sha256=source_sha256, source_classification=source_classification,
        security_id=security_id, details=signed_details, environment="PRODUCTION")


def revocation_draft(data_root: str | Path, *, target_event_hash: str, reason: str,
                     submitted_by: str | None = None) -> dict:
    """Create an admin-signed revocation event; the original approval stays in history."""
    context = _production_context(data_root)
    events = _verify_log(context)
    target = next((e for e in events if e.get("event_hash") == target_event_hash), None)
    if target is None or target["payload"].get("event_type") in {"APPROVAL_REVOKED"}:
        raise TrustVerificationError("Revocation target is not an approval in the verified log")
    source = target["payload"]
    from .windows_security import current_windows_sid
    details = {"target_event_hash":target_event_hash, "reason":reason.strip(),
               "submitted_by_sid":current_windows_sid()}
    if not details["reason"]:
        raise ValueError("A revocation reason is required")
    return _make_event_payload(data_root, event_type="APPROVAL_REVOKED",
        source_id=source["source_id"], source_sha256=source["source_sha256"],
        source_classification=source["source_classification"], security_id=source.get("security_id"),
        details=details, environment="PRODUCTION")


def sign_approval_payload(payload: dict, *, reviewer_id: str,
                          private_key_path: str | Path, passphrase: str) -> dict:
    """Offline reviewer operation; import and strategy code never receives private keys."""
    if payload.get("environment") == "PRODUCTION":
        from .windows_security import current_windows_sid, verify_private_key_file
        verify_private_key_file(private_key_path, owner_sid=current_windows_sid())
    key = _private_key(private_key_path, passphrase)
    return _sign_payload_for_tests(payload, key, reviewer_id)


def append_signed_approval(data_root: str | Path, payload: dict, signatures: list[dict]) -> dict:
    """Append a signed event. It is not active until the offline root checkpoints it."""
    context = _production_context(data_root)
    _verify_log(context)
    expected = _make_event_payload(data_root, event_type=payload.get("event_type"),
        source_id=payload.get("source_id"), source_sha256=payload.get("source_sha256"),
        source_classification=payload.get("source_classification"),
        security_id=payload.get("security_id"), details=payload.get("details", {}),
        approved_at_utc=payload.get("approved_at_utc"), environment="PRODUCTION")
    if payload != expected:
        raise TrustVerificationError("Signed event draft is stale or has altered context")
    if context.environment != "PRODUCTION" or context.witness is None:
        raise TrustWorkflowUnavailable("Approval appends require the independent production witness")
    from .windows_security import current_windows_sid
    details = payload.get("details", {})
    current_sid = current_windows_sid()
    if details.get("submitted_by_sid") != current_sid:
        raise TrustVerificationError("Approval submission principal differs from the authenticated draft submitter")
    proposal = {"algorithm":"Ed25519", "payload":payload, "signatures":signatures}
    receipt = context.witness.append_event(proposal)
    envelope = _append_event(context, payload, signatures, witness_receipt=receipt)
    return envelope


def checkpoint_approval_log(data_root: str | Path, *, root_private_path: str | Path,
                             passphrase: str) -> dict:
    """Offline root step: submit a checkpoint to the independent remote witness."""
    context = _production_context(data_root)
    from .windows_security import current_windows_sid, verify_private_key_file
    verify_private_key_file(root_private_path, owner_sid=current_windows_sid())
    root_key = _private_key(root_private_path, passphrase)
    if _public_raw(root_key.public_key()) != _public_raw(context.root_public):
        raise TrustVerificationError("Checkpoint signer is not the independently pinned root")
    _verify_log(context, allow_uncheckpointed_tail=True)
    sequence, head = _current_head(context.data_root)
    if sequence < context.checkpoint.get("sequence", 0):
        raise TrustVerificationError("Cannot checkpoint a sequence older than the last trusted checkpoint")
    payload = {"schema_version":SCHEMA_VERSION, "environment":"PRODUCTION",
        "sequence":sequence, "head_hash":head, "updated_at_utc":_utc_now()}
    root_envelope = _root_envelope(payload, root_key)
    signed_receipt = context.witness.checkpoint(root_envelope)
    receipt = context.witness.verify_signed_envelope(signed_receipt, "checkpoint receipt")
    if (receipt.get("checkpoint_sha256") != hashlib.sha256(canonical_bytes(root_envelope)).hexdigest()
            or receipt.get("sequence") != sequence or receipt.get("head_hash") != head
            or receipt.get("previous_checkpoint_hash") != context.witness_state.get("checkpoint_head_hash")):
        raise TrustVerificationError("Witness checkpoint receipt conflicts with the previous trusted head")
    state = context.witness.get_state()
    if (state.get("checkpoint_sequence") != sequence or state.get("checkpoint_head_hash") != head
            or state.get("event_sequence") != sequence or state.get("event_head_hash") != head):
        raise TrustVerificationError("Witness did not advance to the submitted checkpoint state")
    wrapper = {"root_checkpoint":root_envelope, "witness_receipt":signed_receipt}
    destination = context.trust_dir / "checkpoint.json"
    temporary = destination.with_suffix(".json.tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(wrapper, sort_keys=True, indent=2) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, destination)
    return payload


def require_protected_trust_service() -> None:
    """Compatibility API: only a valid pinned production trust store passes."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\NSEPaperTrust") as key:
            data_root = winreg.QueryValueEx(key, "PaperDataRoot")[0]
    except (OSError, ImportError) as exc:
        raise TrustWorkflowUnavailable(f"Protected paper-data root is not configured: {exc}") from None
    _production_context(data_root)


def verify_protected_approval(data_root: str | Path | object = None, *, event_type: str | None = None,
                              source_id: str | None = None, source_sha256: str | None = None,
                              source_classification: str | None = None,
                              security_id: dict | None = None) -> bool:
    """Verify a signed, anchored approval rather than trusting passed metadata."""
    if (data_root is None or event_type is None or source_id is None or source_sha256 is None
            or source_classification is None):
        return False
    try:
        context = _production_context(data_root)
        event = _verified_event_for(context, event_type=event_type, source_id=source_id,
                                    source_sha256=source_sha256, security_id=security_id)
        return bool(event and event["payload"].get("source_classification") == source_classification)
    except (TrustVerificationError, TrustWorkflowUnavailable, OSError, ValueError):
        return False


def verified_event(data_root: str | Path, *, event_type: str, source_id: str,
                   source_sha256: str, source_classification: str,
                   security_id: dict | None = None) -> dict | None:
    """Return the active anchored signed event, or None when any trust check fails."""
    try:
        context = _production_context(data_root)
        event = _verified_event_for(context, event_type=event_type, source_id=source_id,
                                    source_sha256=source_sha256, security_id=security_id)
        if event and event["payload"].get("source_classification") == source_classification:
            return event
    except (TrustVerificationError, TrustWorkflowUnavailable, OSError, ValueError):
        pass
    return None


def verified_events(data_root: str | Path, *, event_type: str) -> list[dict]:
    """Return active, signed, checkpointed events of one type."""
    context = _production_context(data_root)
    events = _verify_log(context)
    revoked = {e["payload"].get("details", {}).get("target_event_hash")
               for e in events if e["payload"].get("event_type") == "APPROVAL_REVOKED"}
    output = []
    for event in events:
        payload = event["payload"]
        signer_revoked = any(context.registry.get("reviewers", {}).get(sig["reviewer_id"], {})
                             .get("revoked_at_utc") for sig in event.get("signatures", []))
        if payload.get("event_type") == event_type and event.get("event_hash") not in revoked and not signer_revoked:
            output.append(event)
    return output
