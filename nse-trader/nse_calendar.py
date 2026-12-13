"""Versioned NSE exchange-calendar schema and migration helpers."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
from typing import Iterable

import pandas as pd


CALENDAR_VERSION = "NSE-CALENDAR-1"
CALENDAR_FIELDS = [
    "trading_date",
    "session_type",
    "session_status",
    "source_type",
    "source_id",
    "source_url",
    "source_publication_date",
    "verification_status",
    "calendar_version",
    "source_record_hash",
    "calendar_record_hash",
    "replacement_of",
]

SESSION_TYPES = {"REGULAR", "MUHURAT", "SPECIAL_LIVE", "BUDGET", "EXCEPTIONAL"}
SESSION_STATUSES = {"CONFIRMED", "SCHEDULED", "CLOSED", "CANCELLED", "SUPERSEDED"}
VERIFICATION_STATUSES = {
    "VERIFIED",
    "PENDING_VERIFICATION",
    "LEGACY_UNVERIFIED",
    "SUPERSEDED",
    "REJECTED",
}
DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")


class CalendarValidationError(ValueError):
    pass


@dataclass(frozen=True)
class CalendarRecord:
    trading_date: str
    session_type: str
    session_status: str
    source_type: str
    source_id: str
    source_url: str
    source_publication_date: str
    verification_status: str
    calendar_version: str
    source_record_hash: str
    calendar_record_hash: str
    replacement_of: str = ""

    def to_dict(self) -> dict[str, str]:
        return {field: getattr(self, field) for field in CALENDAR_FIELDS}


def _canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"))


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_frame(records: Iterable[CalendarRecord]) -> pd.DataFrame:
    frame = pd.DataFrame([record.to_dict() for record in records], columns=CALENDAR_FIELDS)
    if not frame.empty:
        frame = frame.sort_values("trading_date", kind="stable").reset_index(drop=True)
    return frame


def serialize_calendar(records: Iterable[CalendarRecord]) -> str:
    frame = canonical_frame(records)
    return frame.to_csv(index=False, lineterminator="\n")


def calendar_sha256(records: Iterable[CalendarRecord]) -> str:
    return sha256_text(serialize_calendar(records))


def _validate_date(value: str, where: str) -> None:
    if not DATE_PATTERN.fullmatch(value or ""):
        raise CalendarValidationError(f"{where}: trading_date must be YYYY-MM-DD")
    try:
        pd.Timestamp(value)
    except ValueError:
        raise CalendarValidationError(f"{where}: invalid trading_date {value!r}") from None


def validate_record(record: CalendarRecord, *, verify_record_hash: bool = True) -> None:
    where = f"calendar record {record.trading_date}"
    _validate_date(record.trading_date, where)
    if record.session_type not in SESSION_TYPES:
        raise CalendarValidationError(f"{where}: invalid session_type {record.session_type!r}")
    if record.session_status not in SESSION_STATUSES:
        raise CalendarValidationError(f"{where}: invalid session_status {record.session_status!r}")
    if record.verification_status not in VERIFICATION_STATUSES:
        raise CalendarValidationError(
            f"{where}: invalid verification_status {record.verification_status!r}"
        )
    if not record.calendar_version:
        raise CalendarValidationError(f"{where}: calendar_version is required")

    if record.verification_status == "VERIFIED":
        if not record.source_type or not record.source_id or not record.source_url:
            raise CalendarValidationError(
                f"{where}: VERIFIED records require source_type, source_id, and source_url"
            )
        if not record.source_publication_date:
            raise CalendarValidationError(
                f"{where}: VERIFIED records require source_publication_date"
            )
        _validate_date(record.source_publication_date, f"{where}.source_publication_date")

    if record.source_record_hash and not SHA256_PATTERN.fullmatch(record.source_record_hash):
        raise CalendarValidationError(f"{where}: invalid source_record_hash")
    if record.source_record_hash and not record.source_record_hash:
        raise CalendarValidationError(f"{where}: source_record_hash is required")

    if record.replacement_of:
        if ":" not in record.replacement_of:
            raise CalendarValidationError(
                f"{where}: replacement_of must use CALENDAR-VERSION:YYYY-MM-DD"
            )
        old_version, old_date = record.replacement_of.rsplit(":", 1)
        if not old_version:
            raise CalendarValidationError(f"{where}: malformed replacement_of")
        _validate_date(old_date, f"{where}.replacement_of")

    if verify_record_hash:
        if not SHA256_PATTERN.fullmatch(record.calendar_record_hash):
            raise CalendarValidationError(f"{where}: invalid calendar_record_hash")
        expected = calendar_record_hash(record)
        if record.calendar_record_hash != expected:
            raise CalendarValidationError(f"{where}: calendar_record_hash mismatch")


def calendar_record_hash(record: CalendarRecord) -> str:
    data = record.to_dict()
    data["calendar_record_hash"] = ""
    return sha256_text(_canonical_json(data))


def record_from_dict(values: dict[str, object]) -> CalendarRecord:
    def text(field: str) -> str:
        value = values.get(field, "")
        if value is None or (not isinstance(value, str) and pd.isna(value)):
            return ""
        return str(value).strip()

    record = CalendarRecord(
        trading_date=text("trading_date"),
        session_type=text("session_type"),
        session_status=text("session_status"),
        source_type=text("source_type"),
        source_id=text("source_id"),
        source_url=text("source_url"),
        source_publication_date=text("source_publication_date"),
        verification_status=text("verification_status"),
        calendar_version=text("calendar_version"),
        source_record_hash=text("source_record_hash"),
        calendar_record_hash=text("calendar_record_hash"),
        replacement_of=text("replacement_of"),
    )
    return record


def _legacy_truth(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in {"true", "1", "yes"}


def parse_source_id(source_url: str) -> str:
    if not source_url:
        return ""
    match = re.search(r"/([^/]+)\.pdf(?:$|\?)", source_url, flags=re.I)
    return match.group(1) if match else ""


def migrate_legacy_calendar(
    legacy: pd.DataFrame,
    *,
    calendar_version: str = CALENDAR_VERSION,
) -> list[CalendarRecord]:
    required = {"Date", "session_type", "is_special_session", "source"}
    missing = sorted(required - set(legacy.columns))
    if missing:
        raise CalendarValidationError(
            "Legacy calendar missing required columns: " + ",".join(missing)
        )

    records: list[CalendarRecord] = []
    for row_no, row in legacy.iterrows():
        trading_date = str(row["Date"]).strip()
        legacy_type = str(row["session_type"]).strip().lower()
        is_special = _legacy_truth(row["is_special_session"])
        if legacy_type in {"regular_or_index_baseline"}:
            session_type = "REGULAR"
        elif legacy_type in {"muhurat"}:
            session_type = "MUHURAT"
        elif legacy_type in {"special_live_trading"}:
            session_type = "SPECIAL_LIVE"
        elif legacy_type in {"budget_special_session"}:
            session_type = "BUDGET"
        else:
            session_type = "REGULAR" if not is_special else "EXCEPTIONAL"

        source_url = ""
        source_type = "LEGACY_NIFTY50_BASELINE"
        if is_special:
            source_url = str(row["source"]).strip()
            source_type = "NSE_CIRCULAR_REFERENCE"
        elif str(row["source"]).strip() == "NIFTY50.csv date baseline":
            source_url = ""
            source_type = "LEGACY_NIFTY50_BASELINE"

        source_id = parse_source_id(source_url)
        source_record = _canonical_json({
            "Date": trading_date,
            "session_type": legacy_type,
            "is_special_session": is_special,
            "source": str(row["source"]).strip(),
        })
        record_data = {
            "trading_date": trading_date,
            "session_type": session_type,
            "session_status": "CONFIRMED",
            "source_type": source_type,
            "source_id": source_id,
            "source_url": source_url,
            "source_publication_date": "",
            "verification_status": "LEGACY_UNVERIFIED",
            "calendar_version": calendar_version,
            "source_record_hash": sha256_text(source_record),
            "calendar_record_hash": "",
            "replacement_of": "",
        }
        record = record_from_dict(record_data)
        object.__setattr__(record, "calendar_record_hash", calendar_record_hash(record))
        records.append(record)

    validate_calendar_records(records)
    return records


def validate_calendar_records(records: Iterable[CalendarRecord]) -> list[CalendarRecord]:
    ordered = list(records)
    dates: list[str] = []
    versions: set[str] = set()
    for record in ordered:
        validate_record(record)
        dates.append(record.trading_date)
        versions.add(record.calendar_version)
    if len(dates) != len(set(dates)):
        raise CalendarValidationError("Duplicate trading dates are not allowed")
    if dates != sorted(dates):
        raise CalendarValidationError("Trading dates must be chronologically sorted")

    references = set((record.calendar_version, record.trading_date) for record in ordered)
    for record in ordered:
        if not record.replacement_of:
            continue
        if ":" not in record.replacement_of:
            raise CalendarValidationError(
                f"calendar record {record.trading_date}: replacement_of must use "
                "CALENDAR-VERSION:YYYY-MM-DD"
            )
        old_version, old_date = record.replacement_of.rsplit(":", 1)
        if not old_version or not old_date:
            raise CalendarValidationError(
                f"calendar record {record.trading_date}: malformed replacement_of"
            )
        _validate_date(old_date, f"calendar record {record.trading_date}.replacement_of")
        if old_version == record.calendar_version and (old_version, old_date) not in references:
            raise CalendarValidationError(
                f"calendar record {record.trading_date}: replacement_of target does not exist "
                f"in this calendar snapshot"
            )
    return ordered


def load_versioned_calendar(path: str | Path) -> list[CalendarRecord]:
    """Load and validate a versioned calendar CSV, preserving all source fields."""
    path = Path(path)
    frame = pd.read_csv(path, dtype=str)
    missing = sorted(set(CALENDAR_FIELDS) - set(frame.columns))
    if missing:
        raise CalendarValidationError(
            "Versioned calendar missing required columns: " + ",".join(missing)
        )
    records = [record_from_dict(row.to_dict()) for _, row in frame.iterrows()]
    validate_calendar_records(records)
    return records

