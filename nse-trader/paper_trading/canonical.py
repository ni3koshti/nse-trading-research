"""Versioned, strict JSON encoding for signed trust payloads."""
from __future__ import annotations

import json
import math
import unicodedata
from decimal import Decimal
from pathlib import Path


class CanonicalizationError(ValueError):
    pass


def _nfc(value: str) -> str:
    return unicodedata.normalize("NFC", value)


def normalize_json(value):
    if isinstance(value, str):
        return _nfc(value)
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise CanonicalizationError("Non-finite Decimal values cannot be signed")
        return format(value, "f")
    if isinstance(value, Path):
        return _nfc(str(value))
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise CanonicalizationError("Signed JSON object keys must be strings")
            normalized_key = _nfc(key)
            if normalized_key in result:
                raise CanonicalizationError("JSON keys collide after Unicode NFC normalization")
            result[normalized_key] = normalize_json(item)
        return result
    if isinstance(value, (list, tuple)):
        return [normalize_json(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        raise CanonicalizationError("Non-finite float values cannot be signed")
    if value is None or isinstance(value, (bool, int, float)):
        return value
    raise CanonicalizationError(f"Unsupported signed JSON type: {type(value).__name__}")


def canonical_bytes(value: object) -> bytes:
    """NFC-normalized UTF-8 JSON with sorted keys and no ambiguous mapping keys."""
    return json.dumps(normalize_json(value), sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def strict_json_loads(raw: str | bytes):
    """Parse JSON while rejecting duplicate keys, including NFC-equivalent keys."""
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="strict")
    def object_pairs(pairs):
        result = {}
        normalized = set()
        for key, value in pairs:
            if key in result:
                raise CanonicalizationError(f"Duplicate JSON object key: {key!r}")
            nkey = _nfc(key)
            if nkey in normalized:
                raise CanonicalizationError("JSON keys collide after Unicode NFC normalization")
            normalized.add(nkey)
            result[key] = value
        return result
    try:
        return json.loads(raw, object_pairs_hook=object_pairs, parse_constant=lambda x: (_ for _ in ()).throw(
            CanonicalizationError(f"Invalid JSON numeric constant: {x}")))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CanonicalizationError(f"Invalid JSON: {exc}") from None
