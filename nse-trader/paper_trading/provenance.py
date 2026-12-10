"""Fail-closed provenance checks for official NSE paper-data inputs."""
from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .ingest import load_nifty50_history, load_udiff_bhavcopy
from .storage import (has_official_index_review, has_official_source_review,
                      verify_archived_source)
from .trust import verified_event, verified_events


@dataclass(frozen=True)
class EligibilityResult:
    eligible: bool
    symbol: str
    session_count: int
    reasons: tuple[str, ...]
    bars: tuple[dict, ...]
    source_hashes: tuple[str, ...]


def _archive_manifest(root: Path, digest: str) -> Path | None:
    if not re.fullmatch(r"[0-9a-f]{64}", digest or ""):
        return None
    matches = list((root / "source_files").glob(f"**/{digest}_*.metadata.json"))
    return matches[0] if len(matches) == 1 else None


def verified_raw_history(data_root: str | Path, symbol: str, *, as_of_date: str):
    """Read raw execution rows only if each exactly matches archived CM bytes."""
    root = Path(data_root).resolve()
    reasons, selected, hashes = [], {}, set()
    for path in sorted((root / "raw_execution").glob("*.csv")):
        with path.open(encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                if row.get("symbol") != symbol or date.fromisoformat(row["date"]) > date.fromisoformat(as_of_date):
                    continue
                digest = row.get("source_sha256", "")
                meta_path = _archive_manifest(root, digest)
                if not digest or meta_path is None:
                    reasons.append(f"unarchived_source:{digest}")
                    continue
                try:
                    meta = verify_archived_source(meta_path, root / "source_files",
                                                  provider_prefix="NSE CM UDiFF")
                    if not has_official_source_review(root / "source_approvals.jsonl", meta_path, meta):
                        reasons.append(f"source_not_explicitly_reviewed:{digest}")
                        continue
                    parsed = load_udiff_bhavcopy(meta["archived_path"], expected_session=meta["session_date"],
                                                 source_sha256=digest)
                except Exception as exc:
                    reasons.append(f"unverified_source:{digest}:{exc}")
                    continue
                if row.get("source_filename") != meta["source_filename"]:
                    reasons.append(f"raw_source_filename_mismatch:{symbol}:{row['date']}")
                    continue
                source_bar = next((b for b in parsed.rows if b.symbol == symbol and b.series == "EQ"), None)
                if source_bar is None or row["date"] != meta["session_date"]:
                    reasons.append(f"raw_bar_identity_or_date_mismatch:{symbol}:{row.get('date')}")
                    continue
                expected = tuple(map(str, (source_bar.open, source_bar.high, source_bar.low,
                                           source_bar.close, source_bar.volume)))
                actual = tuple(row[k] for k in ("open", "high", "low", "close", "volume"))
                if expected != actual:
                    reasons.append(f"raw_bar_differs_from_archived_source:{symbol}:{row['date']}")
                    continue
                if row["date"] in selected:
                    if selected[row["date"]]["_source_hash"] == digest:
                        continue  # Exact re-import of identical archived bytes is idempotent.
                    reasons.append(f"conflicting_imported_session:{symbol}:{row['date']}")
                    continue
                selected[row["date"]] = {"date": row["date"], "open": source_bar.open,
                    "high": source_bar.high, "low": source_bar.low, "close": source_bar.close,
                    "volume": source_bar.volume, "zero_volume": source_bar.zero_volume,
                    "isin": source_bar.isin, "fin_instrm_id": source_bar.fin_instrm_id,
                    "_source_hash": digest}
                hashes.add(digest)
    return [{k:v for k,v in selected[d].items() if k != "_source_hash"}
            for d in sorted(selected)], hashes, reasons


def verified_index_sessions(data_root: str | Path, *, as_of_date: str):
    """Reconstruct dates from imported index rows verified against source CSV."""
    root, sessions, reasons = Path(data_root).resolve(), set(), []
    for path in sorted((root / "index").glob("*.csv")):
        try:
            with path.open(encoding="utf-8", newline="") as f:
                rows = list(csv.DictReader(f))
            if not rows:
                continue
            digests = {r.get("source_sha256") for r in rows}
            if len(digests) != 1 or not next(iter(digests)):
                reasons.append(f"index_hash_inconsistent:{path.name}")
                continue
            digest = next(iter(digests))
            meta_path = _archive_manifest(root, digest)
            if meta_path is None:
                reasons.append(f"index_source_unarchived:{digest}")
                continue
            meta = verify_archived_source(meta_path, root / "source_files",
                                          provider_prefix="NSE Historical Index Data")
            if not has_official_source_review(root / "source_approvals.jsonl", meta_path, meta):
                reasons.append(f"index_source_not_explicitly_reviewed:{digest}")
                continue
            if not has_official_index_review(root / "index_approvals.jsonl", meta_path, meta):
                reasons.append(f"index_history_not_explicitly_reviewed:{digest}")
                continue
            official = {b.session_date: b for b in load_nifty50_history(meta["archived_path"])}
            for row in rows:
                bar = official.get(row["date"])
                if bar is None:
                    reasons.append(f"index_row_not_in_official_source:{path.name}:{row['date']}")
                    continue
                expected = tuple(map(str, (bar.open, bar.high, bar.low, bar.close,
                                           bar.shares_traded, bar.turnover_crore)))
                actual = tuple(row[k] for k in ("open", "high", "low", "close", "shares_traded", "turnover_crore"))
                if expected != actual or row.get("source_sha256") != digest:
                    reasons.append(f"index_values_or_hash_mismatch:{path.name}:{row['date']}")
                    continue
                if row["date"] <= as_of_date:
                    sessions.add(row["date"])
        except (OSError, ValueError, KeyError, csv.Error) as exc:
            reasons.append(f"invalid_index_import:{path.name}:{exc}")
    return sessions, reasons


def _verified_evidence_record(path: Path, archive: Path, symbol: str, as_of_date: str,
                              evidence_type: str, *, identity: dict | None = None,
                              provider_prefix: str | None = None) -> dict | None:
    data_root = archive.parent
    if evidence_type == "SECURITY_IDENTITY":
        if not identity:
            return None
        security_id = {"symbol":symbol, "isin":identity.get("isin"),
                       "fin_instrm_id":int(identity.get("fin_instrm_id"))}
        for raw_path in sorted((data_root / "raw_execution").glob("*.csv")):
            try:
                with raw_path.open(encoding="utf-8", newline="") as stream:
                    for row in csv.DictReader(stream):
                        if row.get("symbol") != symbol or row.get("date") != as_of_date:
                            continue
                        digest = row.get("source_sha256", "")
                        meta_path = _archive_manifest(data_root, digest)
                        if not meta_path:
                            continue
                        meta = verify_archived_source(meta_path, archive, provider_prefix=provider_prefix)
                        event_id = f"SECURITY_IDENTITY:{symbol}:{as_of_date}:{security_id['isin']}:{security_id['fin_instrm_id']}"
                        event = verified_event(data_root, event_type="SECURITY_IDENTITY_APPROVED",
                            source_id=event_id, source_sha256=digest,
                            source_classification="SECURITY_IDENTITY", security_id=security_id)
                        if event and event["payload"].get("details") == {
                                "from_date":as_of_date, "through_date":as_of_date}:
                            if not has_official_source_review(data_root / "source_approvals.jsonl", meta_path, meta):
                                continue
                            return {"symbol":symbol, "evidence_type":evidence_type,
                                    "isin":security_id["isin"], "fin_instrm_id":security_id["fin_instrm_id"],
                                    "from_date":as_of_date, "through_date":as_of_date,
                                    "source_metadata_path":str(meta_path), "source_sha256":digest,
                                    "approved_at":event["payload"]["approved_at_utc"]}
            except (OSError, ValueError, KeyError, csv.Error):
                return None
        return None
    if evidence_type == "CORPORATE_ACTION_COVERAGE":
        try:
            for event in verified_events(data_root, event_type="CORPORATE_ACTION_COVERAGE_APPROVED"):
                payload, details = event["payload"], event["payload"].get("details", {})
                if payload.get("security_id", {}).get("symbol") != symbol:
                    continue
                if not (details.get("from_date", "9999-12-31") <= as_of_date <= details.get("through_date", "0001-01-01")):
                    continue
                meta_path = _archive_manifest(data_root, payload.get("source_sha256", ""))
                if not meta_path:
                    continue
                meta = verify_archived_source(meta_path, archive, provider_prefix=provider_prefix)
                if not has_official_source_review(data_root / "source_approvals.jsonl", meta_path, meta):
                    continue
                return {"symbol":symbol, "evidence_type":evidence_type,
                    "from_date":details["from_date"], "through_date":details["through_date"],
                    "coverage_type":details["coverage_type"], "action_ids":details.get("action_ids", []),
                    "source_metadata_path":str(meta_path), "source_sha256":meta["sha256"],
                    "approved_at":payload["approved_at_utc"]}
        except (OSError, ValueError, KeyError):
            return None
    return None


def signal_eligibility(data_root: str | Path, symbol: str, *, as_of_date: str,
                       minimum_sessions: int = 252) -> EligibilityResult:
    if minimum_sessions < 252:
        raise ValueError("Signal eligibility cannot be lowered below 252 valid sessions")
    root = Path(data_root).resolve()
    bars, hashes, reasons = verified_raw_history(root, symbol, as_of_date=as_of_date)
    calendar, calendar_issues = verified_index_sessions(root, as_of_date=as_of_date)
    reasons.extend(calendar_issues)
    if not calendar:
        reasons.append("verified_official_session_calendar_missing")
    outside = [b["date"] for b in bars if b["date"] not in calendar]
    if outside:
        reasons.append(f"stock_dates_not_in_verified_index_calendar:{len(outside)}")
        bars = [b for b in bars if b["date"] in calendar]
    if len(bars) < minimum_sessions:
        reasons.append(f"insufficient_official_sessions:{len(bars)}/{minimum_sessions}")
    if bars and calendar and max(b["date"] for b in bars) < max(calendar):
        # A sufficiently long but stale history must not qualify for a signal
        # at a later index session. Missing stock sessions remain missing; the
        # caller must wait for a verified current bar rather than reuse old data.
        reasons.append(f"stale_stock_history:last_bar={max(b['date'] for b in bars)};"
                       f"latest_verified_session={max(calendar)}")
    identities = {(b["isin"], b["fin_instrm_id"]) for b in bars}
    if len(identities) > 1:
        reasons.append("mixed_security_identity_history")
    if not bars or any(not _verified_evidence_record(
            root / "security_approvals.jsonl", root / "source_files", symbol, b["date"],
            "SECURITY_IDENTITY", identity={"isin": b["isin"], "fin_instrm_id": b["fin_instrm_id"]},
            provider_prefix="NSE") for b in bars):
        reasons.append("approved_official_security_identity_missing")
    coverage = _verified_evidence_record(root / "corporate_action_coverage.jsonl", root / "source_files",
            symbol, as_of_date, "CORPORATE_ACTION_COVERAGE", provider_prefix="NSE Corporate Action")
    if not coverage or (bars and coverage.get("from_date", "9999-12-31") > bars[0]["date"]):
        reasons.append("verified_corporate_action_coverage_missing_or_incomplete")
    elif coverage.get("coverage_type") == "VERIFIED_ACTIONS":
        from .action_registry import approved_actions
        try:
            registry = root / "corporate_actions.jsonl"
            ids = {action.action_id for action in approved_actions(registry, archive_root=root / "source_files")}
            if not set(coverage.get("action_ids", ())).issubset(ids):
                reasons.append("corporate_action_coverage_references_unapproved_action")
        except (OSError, ValueError, KeyError):
            reasons.append("corporate_action_registry_unverifiable")
    elif coverage.get("coverage_type") != "VERIFIED_NO_ACTIONS":
        reasons.append("corporate_action_coverage_status_unknown")
    # Zero-volume rows remain valid price observations; consumers must reject
    # them only for signals that require volume confirmation.
    return EligibilityResult(not reasons, symbol, len(bars), tuple(dict.fromkeys(reasons)),
                             tuple(bars), tuple(sorted(hashes)))
