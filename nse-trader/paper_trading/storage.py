"""Content-addressed immutable source-file archive and import metadata."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from datetime import date
from datetime import datetime, timezone
from pathlib import Path
from .trust import (TrustVerificationError, append_signed_approval, approval_draft,
                    verify_index_approval, verify_source_approval)
from .canonical import strict_json_loads


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def archive_source(source: str | Path, archive_root: str | Path, *, provider: str,
                   session_date: str, adjustment_status: str) -> dict:
    """Archive exact bytes by hash; exact repeats are idempotent, conflicts fail."""
    source, root = Path(source), Path(archive_root)
    date.fromisoformat(session_date)
    if not provider.strip() or not adjustment_status.strip():
        raise ValueError("Provider and adjustment status are required import metadata")
    if not source.is_file():
        raise FileNotFoundError(source)
    digest = sha256_file(source)
    target_dir = root / digest[:2]
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{digest}_{source.name}"
    if target.exists() and sha256_file(target) != digest:
        raise ValueError(f"Archived source hash mismatch: {target}")
    if not target.exists():
        temporary = target.with_name(target.name + f".{os.getpid()}.tmp")
        shutil.copyfile(source, temporary)
        if sha256_file(temporary) != digest:
            temporary.unlink(missing_ok=True)
            raise IOError("Source changed while being archived")
        try:
            os.replace(temporary, target)
        except FileExistsError:
            temporary.unlink(missing_ok=True)

    metadata = {
        "provider": provider,
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
        "session_date": session_date,
        "source_filename": source.name,
        "adjustment_status": adjustment_status,
        "sha256": digest,
        "archived_path": str(target),
    }
    metadata_path = target.with_name(target.name + ".metadata.json")
    if metadata_path.exists():
        existing = strict_json_loads(metadata_path.read_bytes())
        stable = ("provider", "session_date", "source_filename", "adjustment_status", "sha256")
        if any(existing.get(key) != metadata[key] for key in stable):
            raise ValueError("Same source bytes were imported with conflicting metadata")
        return existing
    temp_meta = metadata_path.with_suffix(metadata_path.suffix + ".tmp")
    temp_meta.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    os.replace(temp_meta, metadata_path)
    return metadata


def verify_archive(path: str | Path, expected_sha256: str) -> bool:
    return sha256_file(path) == expected_sha256


def verify_archived_source(metadata_path: str | Path, archive_root: str | Path,
                           *, provider_prefix: str | None = None) -> dict:
    """Verify a persisted source manifest and the exact bytes it names.

    A caller-supplied digest is never evidence by itself: the archive path must
    be inside the configured archive, its content-addressed filename must
    match, and the bytes are re-hashed on every read.
    """
    metadata_path, root = Path(metadata_path).resolve(), Path(archive_root).resolve()
    try:
        metadata_path.relative_to(root)
    except ValueError:
        raise ValueError("Source manifest is outside the configured immutable archive") from None
    metadata = strict_json_loads(metadata_path.read_bytes())
    required = {"provider", "retrieved_at_utc", "session_date", "source_filename",
                "adjustment_status", "sha256", "archived_path"}
    if not required.issubset(metadata):
        raise ValueError("Source manifest is incomplete")
    digest = metadata["sha256"]
    if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        raise ValueError("Source manifest has an invalid SHA-256")
    archived = Path(metadata["archived_path"]).resolve()
    try:
        archived.relative_to(root)
    except ValueError:
        raise ValueError("Archived bytes are outside the configured immutable archive") from None
    if archived.name != f"{digest}_{metadata['source_filename']}" or not archived.is_file():
        raise ValueError("Source manifest does not bind to a content-addressed archived file")
    if sha256_file(archived) != digest:
        raise ValueError("Archived source bytes do not match the persisted SHA-256")
    date.fromisoformat(metadata["session_date"])
    datetime.fromisoformat(metadata["retrieved_at_utc"])
    if provider_prefix and not metadata["provider"].startswith(provider_prefix):
        raise ValueError("Archived source provider is not approved for this import path")
    return metadata


def approve_official_source(metadata_path: str | Path, archive_root: str | Path,
                            approval_log: str | Path, *, signed_event: dict | None = None,
                            source_reference: str | None = None, reviewer: str | None = None) -> dict:
    """Append a signed source approval; it remains inactive until root-checkpointed."""
    if signed_event is None:
        raise TrustVerificationError("A reviewer-signed event is required; URL/reviewer strings are not proof")
    metadata = verify_archived_source(metadata_path, archive_root)
    source_id = f"{metadata['session_date']}:{metadata['source_filename']}:{metadata['sha256']}"
    data_root = Path(approval_log).resolve().parent
    envelope = signed_event
    payload = envelope.get("payload", {})
    if (payload.get("event_type") != "SOURCE_APPROVED" or payload.get("source_id") != source_id
            or payload.get("source_sha256") != metadata["sha256"]
            or payload.get("source_classification") != "NSE_SOURCE"):
        raise TrustVerificationError("Signed approval does not bind to this exact archived source")
    return append_signed_approval(data_root, payload, envelope.get("signatures", []))


def require_trusted_approval_service() -> None:
    """Compatibility helper now validates the configured protected trust store."""
    from .trust import require_protected_trust_service
    require_protected_trust_service()


def has_official_source_review(approval_log: str | Path, metadata_path: str | Path,
                               metadata: dict) -> bool:
    source_id = f"{metadata.get('session_date')}:{metadata.get('source_filename')}:{metadata.get('sha256')}"
    data_root = Path(approval_log).resolve().parent
    return verify_source_approval(data_root, source_id=source_id,
        source_sha256=metadata.get("sha256", ""), source_classification="NSE_SOURCE")


def approve_official_index_source(metadata_path: str | Path, archive_root: str | Path,
                                  approval_log: str | Path, *, signed_event: dict | None = None) -> dict:
    if signed_event is None:
        raise TrustVerificationError("A reviewer-signed index-history event is required")
    metadata = verify_archived_source(metadata_path, archive_root,
                                     provider_prefix="NSE Historical Index Data")
    source_id = f"{metadata['session_date']}:{metadata['source_filename']}:{metadata['sha256']}"
    envelope, payload = signed_event, signed_event.get("payload", {})
    if (payload.get("event_type") != "INDEX_APPROVED" or payload.get("source_id") != source_id
            or payload.get("source_sha256") != metadata["sha256"]
            or payload.get("source_classification") != "NSE_INDEX_SOURCE"):
        raise TrustVerificationError("Index approval does not bind to this exact archived index source")
    return append_signed_approval(Path(approval_log).resolve().parent, payload, envelope.get("signatures", []))


def has_official_index_review(approval_log: str | Path, metadata_path: str | Path,
                              metadata: dict) -> bool:
    if not metadata.get("provider", "").startswith("NSE Historical Index Data"):
        return False
    source_id = f"{metadata.get('session_date')}:{metadata.get('source_filename')}:{metadata.get('sha256')}"
    return verify_index_approval(Path(approval_log).resolve().parent, source_id=source_id,
        source_sha256=metadata.get("sha256", ""))
