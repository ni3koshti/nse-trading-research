"""Strict validation and session alignment for normalized research CSV inputs."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import math
import re
from pathlib import Path

import pandas as pd

from nse_calendar import (
    CALENDAR_VERSION,
    CalendarValidationError,
    migrate_legacy_calendar,
)

REQUIRED_COLUMNS = {"Date", "Open", "High", "Low", "Close", "Volume",
                    "valid_price_observation"}
PRICE_COLUMNS = ("Open", "High", "Low", "Close")
OHLCV = (*PRICE_COLUMNS, "Volume")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def canonical_symbol(value: str) -> str:
    value = str(value).strip().upper()
    return value[:-3] if value.endswith(".NS") else value


@dataclass
class SessionCalendar:
    dates: tuple[pd.Timestamp, ...]
    sha256: str
    source_file: str
    status: str = "EXPLICIT_HASH_BOUND_SEQUENCE_SOURCE_UNAUTHENTICATED"
    version: str = "LEGACY"
    records: tuple = ()


@dataclass
class SymbolHistory:
    symbol: str
    cutoff_date: pd.Timestamp
    frame: pd.DataFrame
    source_file: str
    source_sha256: str
    available_observations: int
    invalid_observations: int
    zero_volume_count: int
    cutoff_zero_volume: bool
    missing_sessions: tuple[str, ...]
    issues: tuple[str, ...]
    quality_flags: tuple[str, ...]
    price_basis: str
    source_description: str = "Normalized research CSV; provider not independently authenticated"

    @property
    def cutoff_has_valid_bar(self) -> bool:
        if self.frame.empty:
            return False
        row = self.frame.loc[self.frame.Date.eq(self.cutoff_date)]
        return bool(not row.empty and row.valid_price_observation.iloc[-1])


def load_calendar(path: str | Path | None, expected_sha256: str | None) -> SessionCalendar | None:
    if path is None:
        if expected_sha256:
            raise ValueError("Calendar SHA-256 supplied without a calendar file")
        return None
    path = Path(path)
    if not expected_sha256 or not re.fullmatch(r"[0-9a-f]{64}", expected_sha256.lower()):
        raise ValueError("A 64-character expected calendar SHA-256 is required")
    actual = sha256_file(path)
    if actual != expected_sha256.lower():
        raise ValueError("Session calendar SHA-256 does not match supplied expected hash")
    frame = pd.read_csv(path, dtype=str)
    if "trading_date" in frame.columns:
        try:
            from nse_calendar import load_versioned_calendar
            records = load_versioned_calendar(path)
        except CalendarValidationError as exc:
            raise ValueError(str(exc)) from exc
        dates = tuple(pd.Timestamp(record.trading_date) for record in records)
        return SessionCalendar(
            dates,
            actual,
            path.name,
            "VERSIONED_HASH_BOUND_SOURCE_UNAUTHENTICATED",
            records[0].calendar_version if records else CALENDAR_VERSION,
            tuple(records),
        )
    if "Date" not in frame.columns or frame.empty:
        raise ValueError("Session calendar must contain a non-empty Date column")
    dates: list[pd.Timestamp] = []
    for row_no, value in enumerate(frame["Date"].tolist(), start=2):
        if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError(f"Malformed calendar date at row {row_no}")
        try:
            dates.append(pd.Timestamp(value))
        except ValueError:
            raise ValueError(f"Malformed calendar date at row {row_no}") from None
    if len(dates) != len(set(dates)) or dates != sorted(dates):
        raise ValueError("Session calendar dates must be unique and chronologically sorted")
    legacy_frame = pd.DataFrame({
        "Date": frame["Date"],
        "session_type": frame.get("session_type", "regular_or_index_baseline"),
        "is_special_session": frame.get("is_special_session", False),
        "source": frame.get("source", "NIFTY50.csv date baseline"),
    })
    try:
        records = migrate_legacy_calendar(legacy_frame)
    except CalendarValidationError as exc:
        raise ValueError(str(exc)) from exc
    return SessionCalendar(
        tuple(dates),
        actual,
        path.name,
        "LEGACY_HASH_BOUND_SEQUENCE_SOURCE_UNAUTHENTICATED",
        records[0].calendar_version if records else "LEGACY",
        tuple(records),
    )


def _truth(value: object) -> bool:
    return value if isinstance(value, bool) else str(value).strip().lower() in {"true", "1", "yes"}


def load_symbol_history(path: str | Path, *, symbol: str, cutoff: pd.Timestamp,
                        calendar: SessionCalendar | None) -> SymbolHistory:
    path = Path(path)
    digest_before = sha256_file(path)
    original = pd.read_csv(path, dtype=object)
    digest_after = sha256_file(path)
    if digest_before != digest_after:
        raise ValueError("INPUT_CHANGED_DURING_SCAN")
    issues: list[str] = []
    missing_columns = sorted(REQUIRED_COLUMNS - set(original.columns))
    if missing_columns:
        issues.append("MISSING_COLUMNS:" + ",".join(missing_columns))
        original = original.reindex(columns=[*original.columns, *missing_columns])

    parsed_dates: list[pd.Timestamp | None] = []
    malformed_count = 0
    for row_no, value in enumerate(original.get("Date", pd.Series(dtype=object)).tolist(), start=2):
        text = str(value).strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            parsed_dates.append(None); malformed_count += 1; continue
        try:
            parsed_dates.append(pd.Timestamp(text))
        except ValueError:
            parsed_dates.append(None); malformed_count += 1
    if malformed_count:
        issues.append(f"MALFORMED_DATES:{malformed_count}")
    original["_parsed_date"] = parsed_dates
    # Any malformed date makes its temporal position unknowable, so the source
    # cannot safely support a point-in-time scan.
    if malformed_count:
        issues.append("UNLOCATABLE_OBSERVATION")
    known = original.loc[original._parsed_date.notna() & (original._parsed_date <= cutoff)].copy()
    duplicate_mask = known._parsed_date.duplicated(keep=False)
    duplicate_count = int(duplicate_mask.sum())
    if duplicate_count:
        issues.append(f"DUPLICATE_DATES:{duplicate_count}")

    records: dict[pd.Timestamp, dict] = {}
    invalid_observations = 0
    zero_volume_count = 0
    cutoff_zero = False
    quality_flags: set[str] = set()
    basis_values = (sorted(set(original.get("price_adjustment_status", pd.Series(dtype=object))
                               .dropna().astype(str)))
                    if "price_adjustment_status" in original else [])
    price_basis = ";".join(basis_values) if basis_values else "UNKNOWN_UNVERIFIED"

    for idx, row in known.iterrows():
        d = row["_parsed_date"]
        if bool(duplicate_mask.loc[idx]):
            invalid_observations += 1
            continue
        if calendar and d not in calendar.dates:
            issues.append(f"OBSERVATION_OUTSIDE_CALENDAR:{d.date()}")
            invalid_observations += 1
            continue
        flags = str(row.get("data_quality_flags", "") or "").strip()
        if flags and flags.lower() != "nan":
            quality_flags.update(flag for flag in flags.split(";") if flag)
        try:
            values = {field: float(row[field]) for field in OHLCV}
        except (KeyError, TypeError, ValueError, OverflowError):
            invalid_observations += 1
            issues.append(f"INVALID_OHLCV:{d.date()}")
            continue
        if not all(math.isfinite(v) for v in values.values()):
            invalid_observations += 1
            issues.append(f"NONFINITE_OHLCV:{d.date()}")
            continue
        o, h, l, c, v = (values[k] for k in OHLCV)
        valid_flag = _truth(row.get("valid_price_observation", False))
        if (not valid_flag or min(o, h, l, c) <= 0 or v < 0 or
                h < max(o, c) or l > min(o, c) or h < l):
            invalid_observations += 1
            issues.append(f"INVALID_OHLC_RELATIONSHIP_OR_QUALITY_FLAG:{d.date()}")
            continue
        if v == 0:
            zero_volume_count += 1
            cutoff_zero = cutoff_zero or d == cutoff
        records[d] = {"Date": d, **values, "valid_price_observation": True}

    observed_dates = sorted(set(known._parsed_date.dropna()))
    if calendar and observed_dates:
        first = observed_dates[0]
        expected = [d for d in calendar.dates if first <= d <= cutoff]
        missing_dates = [d for d in expected if d not in records]
    else:
        missing_dates = []
    if missing_dates:
        issues.append(f"MISSING_EXPECTED_SESSIONS:{len(missing_dates)}")

    if calendar:
        start = (observed_dates[0] if observed_dates else cutoff)
        session_dates = [d for d in calendar.dates if start <= d <= cutoff]
    else:
        session_dates = sorted(set(observed_dates))
    aligned = []
    count = 0
    for d in session_dates:
        rec = records.get(d)
        if rec is None:
            aligned.append({"Date": d, **{field: float("nan") for field in OHLCV},
                            "valid_price_observation": False, "valid_session_count": count})
        else:
            count += 1
            aligned.append({**rec, "valid_session_count": count})
    frame = pd.DataFrame(aligned, columns=["Date", *OHLCV, "valid_price_observation", "valid_session_count"])
    return SymbolHistory(symbol, cutoff, frame, path.name, digest_before, len(records),
                         invalid_observations, zero_volume_count, cutoff_zero,
                         tuple(d.strftime("%Y-%m-%d") for d in missing_dates),
                         tuple(sorted(set(issues))), tuple(sorted(quality_flags)), price_basis)

