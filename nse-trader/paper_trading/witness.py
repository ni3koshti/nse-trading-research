"""HTTPS client for a separately administered append-only trust witness.

No local fallback is provided. This repository defines and verifies the client
protocol; an independently deployed witness service is still required.
"""
from __future__ import annotations

import base64
import hashlib
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .canonical import canonical_bytes, strict_json_loads


WITNESS_SCHEMA_VERSION = 1


class WitnessError(ValueError):
    """Unavailable, invalid, conflicting or untrusted witness state."""


def _b64(value: str, length: int, what: str) -> bytes:
    try:
        data = base64.b64decode(value, validate=True)
    except (ValueError, TypeError):
        raise WitnessError(f"Malformed witness {what} encoding") from None
    if len(data) != length:
        raise WitnessError(f"Invalid witness {what} length")
    return data


def _validate_utc(value: str) -> datetime:
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        raise WitnessError("Witness receipt timestamp is invalid") from None
    if stamp.tzinfo is None or stamp.utcoffset() != timedelta(0):
        raise WitnessError("Witness receipt time must be timezone-aware UTC")
    return stamp


def approval_digest(envelope: dict) -> str:
    """Hash reviewer-signed event content before the witness receipt is attached."""
    body = {"algorithm": envelope.get("algorithm"), "payload": envelope.get("payload"),
            "signatures": envelope.get("signatures")}
    return hashlib.sha256(canonical_bytes(body)).hexdigest()


def event_hash(envelope: dict) -> str:
    return hashlib.sha256(canonical_bytes(envelope)).hexdigest()


class RemoteWitness:
    """Pinned Ed25519 witness client; authenticated mTLS is required by default."""

    def __init__(self, endpoint: str, witness_public_key_raw: bytes, *,
                 client_cert: str | None = None, client_key: str | None = None,
                 require_client_auth: bool = True,
                 timeout_seconds: float = 5.0):
        parsed = urllib.parse.urlsplit(endpoint)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise WitnessError("Witness endpoint must be an HTTPS URL without embedded credentials")
        if parsed.query or parsed.fragment:
            raise WitnessError("Witness base endpoint cannot contain a query or fragment")
        if len(witness_public_key_raw) != 32:
            raise WitnessError("Witness Ed25519 public key must be 32 bytes")
        if bool(client_cert) != bool(client_key):
            raise WitnessError("Both witness client certificate and private-key paths are required")
        if require_client_auth and not client_cert:
            raise WitnessError("Witness submissions require an authenticated mTLS client certificate")
        self.endpoint = endpoint.rstrip("/")
        self.key = Ed25519PublicKey.from_public_bytes(witness_public_key_raw)
        self.timeout_seconds = timeout_seconds
        self.ssl_context = ssl.create_default_context()
        if client_cert:
            self.ssl_context.load_cert_chain(client_cert, client_key)

    @classmethod
    def from_registry_values(cls, values: dict) -> "RemoteWitness":
        try:
            public = _b64(values["WitnessPublicKey"], 32, "public key")
            return cls(values["WitnessUrl"], public,
                       client_cert=values.get("WitnessClientCertificate"),
                       client_key=values.get("WitnessClientPrivateKey"))
        except (KeyError, TypeError) as exc:
            raise WitnessError(f"Witness settings are incomplete: {exc}") from None

    def _signed(self, response: bytes, label: str) -> dict:
        try:
            envelope = strict_json_loads(response)
            return self.verify_signed_envelope(envelope, label)
        except InvalidSignature:
            raise WitnessError(f"Invalid witness {label} signature") from None
        except (ValueError, AttributeError, TypeError) as exc:
            if isinstance(exc, WitnessError):
                raise
            raise WitnessError(f"Malformed witness {label}: {exc}") from None

    def verify_signed_envelope(self, envelope: dict, label: str) -> dict:
        if (not isinstance(envelope, dict) or envelope.get("algorithm") != "Ed25519"
                or not isinstance(envelope.get("payload"), dict)):
            raise WitnessError(f"Unsupported or malformed witness {label}")
        sig = _b64(envelope.get("signature"), 64, f"{label} signature")
        try:
            self.key.verify(sig, canonical_bytes(envelope["payload"]))
        except InvalidSignature:
            raise WitnessError(f"Invalid witness {label} signature") from None
        if envelope["payload"].get("schema_version") != WITNESS_SCHEMA_VERSION:
            raise WitnessError(f"Unsupported witness {label} schema")
        return envelope["payload"]

    def _request(self, method: str, path: str, body: dict | None = None) -> bytes:
        url = self.endpoint + path
        data = canonical_bytes(body) if body is not None else None
        request = urllib.request.Request(url, data=data, method=method,
            headers={"Accept":"application/json", "Content-Type":"application/json"})
        try:
            with urllib.request.urlopen(request, context=self.ssl_context,
                                       timeout=self.timeout_seconds) as response:
                if response.status != 200:
                    raise WitnessError(f"Witness returned HTTP {response.status}")
                raw = response.read(1024 * 1024 + 1)
                if len(raw) > 1024 * 1024:
                    raise WitnessError("Witness response exceeds the 1 MiB protocol limit")
                return raw
        except (OSError, urllib.error.URLError, TimeoutError) as exc:
            raise WitnessError(f"Independent trust witness is unavailable: {exc}") from None

    def get_state(self) -> dict:
        state = self._signed(self._request("GET", "/v1/state"), "state")
        if (not re.fullmatch(r"[0-9a-f]{64}", state.get("event_head_hash", ""))
                or not re.fullmatch(r"[0-9a-f]{64}", state.get("checkpoint_head_hash", ""))
                or not re.fullmatch(r"[0-9a-f]{64}", state.get("registry_sha256", ""))):
            raise WitnessError("Witness state hashes are malformed")
        for field in ("event_sequence", "checkpoint_sequence", "registry_revision"):
            if not isinstance(state.get(field), int) or state[field] < 0:
                raise WitnessError(f"Witness state {field} is invalid")
        if state["checkpoint_sequence"] > state["event_sequence"]:
            raise WitnessError("Witness checkpoint is ahead of its event chain")
        return state

    def append_event(self, envelope: dict) -> dict:
        raw = self._request("POST", "/v1/events", envelope)
        signed_receipt = strict_json_loads(raw)
        self.verify_event_receipt(envelope, signed_receipt)
        return signed_receipt

    def verify_event_receipt(self, envelope: dict, signed_receipt: dict) -> dict:
        receipt = self.verify_signed_envelope(signed_receipt, "event receipt")
        if (receipt.get("schema_version") != WITNESS_SCHEMA_VERSION
                or receipt.get("approval_sha256") != approval_digest(envelope)
                or receipt.get("sequence") != envelope.get("payload", {}).get("sequence")
                or receipt.get("previous_hash") != envelope.get("payload", {}).get("previous_hash")):
            raise WitnessError("Witness receipt is not bound to this approval, sequence and prior head")
        _validate_utc(receipt.get("received_at_utc"))
        return receipt

    def register_registry(self, *, registry_envelope: dict, expected_revision: int,
                          previous_sha256: str) -> dict:
        body = {"registry_envelope":registry_envelope, "expected_revision":expected_revision,
                "previous_sha256":previous_sha256}
        result = strict_json_loads(self._request("POST", "/v1/registry", body))
        self.verify_signed_envelope(result, "registry receipt")
        return result

    def bootstrap_root(self, *, root_fingerprint: str, registry_envelope: dict,
                       checkpoint_envelope: dict) -> dict:
        body = {"root_fingerprint":root_fingerprint, "registry_envelope":registry_envelope,
                "checkpoint_envelope":checkpoint_envelope}
        result = strict_json_loads(self._request("POST", "/v1/bootstrap", body))
        self.verify_signed_envelope(result, "bootstrap receipt")
        return result

    def checkpoint(self, root_checkpoint_envelope: dict) -> dict:
        result = strict_json_loads(self._request("POST", "/v1/checkpoints", root_checkpoint_envelope))
        self.verify_signed_envelope(result, "checkpoint receipt")
        return result

    def get_event_receipt(self, sequence: int) -> dict:
        return self._signed(self._request("GET", f"/v1/events/{int(sequence)}"), "event receipt")

