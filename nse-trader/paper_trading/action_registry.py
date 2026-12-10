"""Append-only JSONL corporate-action record and approval registry."""
from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from .corporate_actions import CorporateAction
from .storage import has_official_source_review, verify_archived_source
from .ingest import load_udiff_bhavcopy
from .trust import (TrustVerificationError, append_signed_approval, canonical_bytes,
                    verified_event, verified_events)
from .canonical import strict_json_loads
import hashlib


def _details_match(actual: dict, expected: dict) -> bool:
    if not isinstance(actual, dict):
        return False
    if set(actual) not in (set(expected), set(expected) | {"submitted_by_sid"}):
        return False
    if any(actual.get(key) != value for key, value in expected.items()):
        return False
    if "submitted_by_sid" in actual and (not isinstance(actual["submitted_by_sid"], str)
                                          or not actual["submitted_by_sid"].startswith("S-1-")):
        return False
    return True


def _append(path: str | Path, event: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(event, sort_keys=True, default=str) + "\n")


def record_action(path: str | Path, action: CorporateAction, *, archive_root: str | Path) -> None:
    """Append a pending proposal. This local record alone never authorizes adjustment."""
    if action.approved_at:
        raise ValueError("Record an action as pending approval; append approval separately")
    import re
    if (not action.isin or not re.fullmatch(r"IN[A-Z0-9]{10}", action.isin)
            or not isinstance(action.fin_instrm_id, int) or action.fin_instrm_id <= 0
            or not action.source_record_id):
        raise ValueError("Action proposal requires ISIN, NSE instrument ID and source record ID")
    for old in read_action_events(path):
        if old.get("action_id") == action.action_id:
            raise ValueError(f"Corporate action ID already exists: {action.action_id}")
    if not action.official_source_metadata_path or not action.official_source_sha256:
        raise ValueError("Action must cite an immutable archived official source")
    source_meta = verify_archived_source(action.official_source_metadata_path, archive_root)
    if source_meta["sha256"] != action.official_source_sha256:
        raise ValueError("Action source hash does not match archived official bytes")
    if any(old.get("event_type") == "ACTION_RECORDED" and old.get("symbol") == action.symbol
           and old.get("action_type") == action.action_type and old.get("ex_date") == action.ex_date
           for old in read_action_events(path)):
        raise ValueError("Duplicate economic corporate action for symbol/type/ex-date")
    record = asdict(action)
    record["event_type"] = "ACTION_RECORDED"
    record["recorded_at_utc"] = datetime.now(timezone.utc).isoformat()
    _append(path, record)


def approve_action(path: str | Path, action_id: str, *, archive_root: str | Path,
                   signed_event: dict | None = None, approver: str | None = None,
                   verified_terms: str | None = None) -> None:
    if signed_event is None:
        raise TrustVerificationError("Two authorized reviewer signatures over exact action terms are required")
    events = read_action_events(path)
    records = {e["action_id"]: e for e in events if e.get("event_type") == "ACTION_RECORDED"}
    if action_id not in records:
        raise KeyError(action_id)
    record = records[action_id]
    if not record.get("official_source_metadata_path") or not record.get("official_source_sha256"):
        raise ValueError("An action without immutable official source bytes cannot be approved")
    source = verify_archived_source(record["official_source_metadata_path"], archive_root)
    if source["sha256"] != record["official_source_sha256"]:
        raise ValueError("Action source hash does not match archived official bytes")
    if not has_official_source_review(Path(path).resolve().parent / "source_approvals.jsonl",
                                     record["official_source_metadata_path"], source):
        raise TrustVerificationError("Corporate-action source lacks an independently verified source approval")
    terms_hash = hashlib.sha256(canonical_bytes({k:v for k,v in record.items()
        if k not in {"event_type", "recorded_at_utc", "approved_at"}})).hexdigest()
    envelope = signed_event
    payload = envelope.get("payload", {})
    if (payload.get("event_type") != "ACTION_APPROVED" or payload.get("source_id") != action_id
            or payload.get("source_sha256") != source["sha256"]
            or payload.get("source_classification") != "CORPORATE_ACTION"
            or payload.get("security_id") != {"symbol":record["symbol"], "isin":record["isin"],
                                                "fin_instrm_id":record["fin_instrm_id"]}
            or not _details_match(payload.get("details"), {"terms_sha256":terms_hash,
                "action_type":record["action_type"], "announcement_date":record["announcement_date"],
                "public_announcement_at":record.get("public_announcement_at"),
                "public_announcement_timezone":record.get("public_announcement_timezone"),
                "ex_date":record["ex_date"], "source_record_id":record["source_record_id"],
                "schema_version":1})):
        raise TrustVerificationError("Corporate-action approval does not bind to the archived source and exact terms")
    append_signed_approval(Path(path).resolve().parent, payload, envelope.get("signatures", []))


def record_coverage(path: str | Path, *, symbol: str, from_date: str, through_date: str,
                    coverage_type: str, source_metadata_path: str | Path,
                    archive_root: str | Path, reviewer: str,
                    action_ids: list[str] | None = None, signed_event: dict | None = None) -> None:
    """Record an explicitly reviewed action or no-action interval with source proof."""
    if signed_event is None:
        raise TrustVerificationError("Signed two-person coverage approval is required")
    from datetime import date
    if coverage_type not in {"VERIFIED_ACTIONS", "VERIFIED_NO_ACTIONS"}:
        raise ValueError("Coverage must distinguish verified actions from verified no-action")
    if not symbol.strip() or not reviewer.strip() or date.fromisoformat(from_date) > date.fromisoformat(through_date):
        raise ValueError("Invalid coverage identity, reviewer, or period")
    metadata = verify_archived_source(source_metadata_path, archive_root)
    if (not metadata["provider"].startswith("NSE Corporate Action") or not has_official_source_review(
            Path(archive_root).resolve().parent / "source_approvals.jsonl", source_metadata_path, metadata)):
        raise ValueError("Coverage requires an explicitly reviewed NSE corporate-action source")
    if coverage_type == "VERIFIED_ACTIONS" and not action_ids:
        raise ValueError("Verified action coverage must enumerate its approved action IDs")
    if coverage_type == "VERIFIED_NO_ACTIONS" and action_ids:
        raise ValueError("Verified no-action coverage cannot list action IDs")
    payload = signed_event.get("payload", {})
    source_id = f"CA_COVERAGE:{symbol}:{from_date}:{through_date}"
    details = {"coverage_type":coverage_type, "action_ids":action_ids or [],
               "from_date":from_date, "through_date":through_date}
    if (payload.get("event_type") != "CORPORATE_ACTION_COVERAGE_APPROVED"
            or payload.get("source_id") != source_id or payload.get("source_sha256") != metadata["sha256"]
            or payload.get("source_classification") != "CORPORATE_ACTION_COVERAGE"
            or payload.get("security_id") != {"symbol":symbol} or payload.get("details") != details):
        raise TrustVerificationError("Coverage signatures do not bind to this source, symbol, interval and status")
    append_signed_approval(Path(path).resolve().parent, payload, signed_event.get("signatures", []))


def approve_security_identity(path: str | Path, *, symbol: str, isin: str,
                              fin_instrm_id: int, from_date: str, through_date: str,
                              source_metadata_path: str | Path, archive_root: str | Path,
                              approver: str | None = None, signed_event: dict | None = None) -> None:
    """Append a human approval bound to the exact NSE bar proving the identity."""
    if signed_event is None:
        raise TrustVerificationError("Signed security-identity review is required")
    from datetime import date
    if not approver.strip() or date.fromisoformat(from_date) > date.fromisoformat(through_date):
        raise ValueError("Invalid identity approval or date interval")
    metadata = verify_archived_source(source_metadata_path, archive_root,
                                     provider_prefix="NSE CM UDiFF")
    if not has_official_source_review(Path(archive_root).resolve().parent / "source_approvals.jsonl",
                                      source_metadata_path, metadata):
        raise ValueError("Identity evidence requires an explicitly reviewed NSE source")
    if from_date != metadata["session_date"] or through_date != metadata["session_date"]:
        raise ValueError("A single-session Bhavcopy cannot approve identity across a historical date range")
    parsed = load_udiff_bhavcopy(metadata["archived_path"], expected_session=metadata["session_date"],
                                 source_sha256=metadata["sha256"])
    match = any(bar.symbol == symbol and bar.series == "EQ" and bar.isin == isin
                and bar.fin_instrm_id == int(fin_instrm_id) for bar in parsed.rows)
    if not match:
        raise ValueError("Official archived CM source does not prove this symbol/ISIN/instrument identity")
    for prior in read_action_events(path):
        if (prior.get("evidence_type") == "SECURITY_IDENTITY" and prior.get("symbol") == symbol
                and prior.get("from_date") == from_date and
                (prior.get("isin") != isin or str(prior.get("fin_instrm_id")) != str(fin_instrm_id))):
            raise ValueError("Conflicting symbol identity approval already exists for this date")
    source_id = f"SECURITY_IDENTITY:{symbol}:{from_date}:{isin}:{int(fin_instrm_id)}"
    details = {"from_date":from_date, "through_date":through_date}
    security_id = {"symbol":symbol, "isin":isin, "fin_instrm_id":int(fin_instrm_id)}
    payload = signed_event.get("payload", {})
    if (payload.get("event_type") != "SECURITY_IDENTITY_APPROVED" or payload.get("source_id") != source_id
            or payload.get("source_sha256") != metadata["sha256"]
            or payload.get("source_classification") != "SECURITY_IDENTITY"
            or payload.get("security_id") != security_id or payload.get("details") != details):
        raise TrustVerificationError("Identity approval does not bind to the source, symbol, ISIN and instrument")
    append_signed_approval(Path(path).resolve().parent, payload, signed_event.get("signatures", []))


def read_action_events(path: str | Path) -> list[dict]:
    path = Path(path)
    if not path.exists():
        return []
    events = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            events.append(strict_json_loads(line))
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid corporate-action registry JSONL line {line_no}") from exc
    return events


def approved_actions(path: str | Path, *, archive_root: str | Path) -> list[CorporateAction]:
    """Fold the append-only registry into verified, approved action objects."""
    events = read_action_events(path)
    if not events:
        return []
    result = []
    for record in events:
        if record.get("event_type") != "ACTION_RECORDED":
            continue
        source_meta = verify_archived_source(record["official_source_metadata_path"], archive_root)
        if source_meta["sha256"] != record.get("official_source_sha256"):
            raise ValueError(f"Action source hash mismatch: {record['action_id']}")
        if not has_official_source_review(Path(path).resolve().parent / "source_approvals.jsonl",
                                          record["official_source_metadata_path"], source_meta):
            continue
        terms_hash = hashlib.sha256(canonical_bytes({k:v for k,v in record.items()
            if k not in {"event_type", "recorded_at_utc", "approved_at"}})).hexdigest()
        approval = verified_event(Path(path).resolve().parent, event_type="ACTION_APPROVED",
            source_id=record["action_id"], source_sha256=source_meta["sha256"],
            source_classification="CORPORATE_ACTION", security_id={"symbol":record["symbol"],
                "isin":record.get("isin"), "fin_instrm_id":record.get("fin_instrm_id")})
        expected_details = {"terms_sha256":terms_hash, "action_type":record["action_type"],
            "announcement_date":record["announcement_date"],
            "public_announcement_at":record.get("public_announcement_at"),
            "public_announcement_timezone":record.get("public_announcement_timezone"),
            "ex_date":record["ex_date"], "source_record_id":record.get("source_record_id"),
            "schema_version":1}
        if not approval or not _details_match(approval["payload"].get("details"), expected_details):
            continue
        identities = [e["payload"] for e in verified_events(Path(path).resolve().parent,
                                                              event_type="SECURITY_IDENTITY_APPROVED")]
        identity = {"symbol":record["symbol"], "isin":record["isin"],
                    "fin_instrm_id":record["fin_instrm_id"]}
        identity_ok = any(p.get("security_id") == identity
            and p.get("details", {}).get("from_date", "9999") <= record["ex_date"]
            and p.get("details", {}).get("through_date", "0000") >= record["ex_date"]
            for p in identities)
        if not identity_ok:
            continue
        from decimal import Decimal
        for key in ("new_shares", "old_shares", "cash_amount", "verified_previous_close"):
            if record.get(key) is not None:
                record[key] = Decimal(str(record[key]))
        record.pop("event_type", None)
        record.pop("recorded_at_utc", None)
        record["approved_at"] = approval["payload"]["approved_at_utc"]
        result.append(CorporateAction(**record))
    return result
