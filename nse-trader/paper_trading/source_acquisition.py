"""Controlled NSE HTTPS retrieval and untrusted manual staging.

Retrieval establishes transport evidence only. Without the separately
provisioned signer/checkpoint service, results cannot become eligible inputs.
"""
from __future__ import annotations

import json
import shutil
import hashlib
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .storage import sha256_file
from .trust import TrustWorkflowUnavailable


OFFICIAL_NSE_HOSTS = frozenset({
    "nseindia.com", "www.nseindia.com", "nsearchives.nseindia.com",
    "nseindia.in", "www.nseindia.in",
})
MAX_SOURCE_BYTES = 200 * 1024 * 1024


class SourceAcquisitionError(ValueError):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _validate_official_url(url: str) -> None:
    parsed = urlsplit(url)
    try:
        port = parsed.port
    except ValueError:
        raise SourceAcquisitionError("Invalid source URL port") from None
    if (parsed.scheme.lower() != "https" or (parsed.hostname or "").lower() not in OFFICIAL_NSE_HOSTS
            or port not in (None, 443) or parsed.username or parsed.password or not parsed.path):
        raise SourceAcquisitionError("URL is outside the exact official NSE HTTPS allowlist")


def acquire_official_source(url: str, archive_root: str | Path, *, source_kind: str,
                            session_date: str, timeout: float = 30.0) -> dict:
    """Fetch and archive exact bytes from an allowlisted NSE host.

    Caller-provided URL is treated only as a fetch request, never as proof.
    Redirects are rejected. An authenticated acquisition receipt is not
    produced while the protected trust service is unavailable.
    """
    _validate_official_url(url)
    if source_kind not in {"CM_UDIFF_BHAVCOPY", "NIFTY50_INDEX"}:
        raise SourceAcquisitionError("Unsupported official source kind")
    try:
        date.fromisoformat(session_date)
    except (TypeError, ValueError):
        raise SourceAcquisitionError("Session date must be YYYY-MM-DD") from None
    request = Request(url, headers={"User-Agent": "NSE research data validator"})
    opener = build_opener(_NoRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            status = response.status
            headers = dict(response.headers.items())
            content = response.read(MAX_SOURCE_BYTES + 1)
            final_url = response.geturl()
    except HTTPError as exc:
        if 300 <= exc.code < 400:
            raise SourceAcquisitionError(
                f"Redirect rejected pending explicit allowlist review: {exc.headers.get('Location', '')}"
            ) from None
        raise SourceAcquisitionError(f"NSE source returned HTTP {exc.code}") from None
    except (URLError, TimeoutError, OSError) as exc:
        raise SourceAcquisitionError(f"NSE retrieval failed: {exc}") from None
    if status != 200 or final_url != url:
        raise SourceAcquisitionError("Source response was not a direct HTTP 200 response")
    if len(content) > MAX_SOURCE_BYTES:
        raise SourceAcquisitionError("NSE response exceeds configured size limit")
    root = Path(archive_root)
    root.mkdir(parents=True, exist_ok=True)
    # This staging write is not an approval and must not overwrite a source archive.
    with tempfile.NamedTemporaryFile(dir=root, prefix=".acquire-", suffix=".tmp", delete=False) as stream:
        temp = Path(stream.name)
        stream.write(content)
        stream.flush()
    digest = hashlib.sha256(content).hexdigest()
    filename = Path(urlsplit(url).path).name or f"{source_kind}_{session_date}.bin"
    temp_source = root / f"{digest}_{filename}"
    if temp_source.exists():
        if sha256_file(temp_source) != digest:
            temp.unlink(missing_ok=True)
            raise SourceAcquisitionError("Existing archive path fails content-address verification")
        temp.unlink(missing_ok=True)
    else:
        temp.replace(temp_source)
    record = {
        "state": "TRANSPORT_CAPTURED_UNTRUSTED",
        "source_kind": source_kind,
        "requested_url": url,
        "final_url": final_url,
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
        "http_status": status,
        "content_type": headers.get("Content-Type", ""),
        "response_headers": headers,
        "session_date": session_date,
        "source_filename": filename,
        "byte_count": len(content),
        "sha256": digest,
        "archived_path": str(temp_source.resolve()),
        "trust_note": "HTTPS transport and hash are not an NSE digital signature or human approval",
    }
    # No approval record is minted here. Receipt is retained as observational metadata only.
    receipt = temp_source.with_name(temp_source.name + ".transport.json")
    if receipt.exists() and receipt.read_text(encoding="utf-8") != json.dumps(record, sort_keys=True, indent=2) + "\n":
        raise SourceAcquisitionError("Conflicting transport receipt for archived bytes")
    if not receipt.exists():
        receipt.write_text(json.dumps(record, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    return record


def stage_manual_source(source: str | Path, staging_root: str | Path, *, claimed_source: str = "") -> dict:
    """Preserve local bytes as untrusted staging; never mint official provenance."""
    source_path = Path(source)
    if not source_path.is_file():
        raise FileNotFoundError(source_path)
    root = Path(staging_root)
    root.mkdir(parents=True, exist_ok=True)
    digest = sha256_file(source_path)
    archived = root / f"{digest}_{source_path.name}"
    if archived.exists() and sha256_file(archived) != digest:
        raise SourceAcquisitionError("Existing staged bytes fail their content hash")
    if not archived.exists():
        shutil.copyfile(source_path, archived)
        if sha256_file(archived) != digest:
            archived.unlink(missing_ok=True)
            raise SourceAcquisitionError("Staged bytes changed during archival")
    return {"state": "STAGED_UNVERIFIED", "sha256": digest,
            "source_filename": source_path.name, "claimed_source": claimed_source,
            "archived_path": str(archived.resolve()),
            "warning": "A claim or local filename is not official-source verification"}


def approve_staged_source(*_args, **_kwargs):
    """Approval is unavailable until protected keys and external anchoring exist."""
    raise TrustWorkflowUnavailable(
        "Manual source approval is disabled until protected reviewer keys and checkpoint are provisioned"
    )
