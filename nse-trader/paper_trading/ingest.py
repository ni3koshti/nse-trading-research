"""Strict raw NSE Bhavcopy and official index-table import/validation."""
from __future__ import annotations

import csv
import hashlib
import io
import re
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .schema import (INSTRUMENT_STOCK, NIFTY_CSV_FIELDS, PAPER_EQUITY_SERIES,
                     PRICE_FIELDS, SEGMENT_CM, SESSION_IDS, SOURCE_NSE, UDIFF_FIELDS,
                     UDIFF_REQUIRED_CM_FIELDS)


class DataValidationError(ValueError):
    pass


@dataclass(frozen=True)
class RawBar:
    session_date: str
    symbol: str
    series: str
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    isin: str
    fin_instrm_id: int
    source_sha256: str
    source_filename: str
    zero_volume: bool


@dataclass(frozen=True)
class ImportResult:
    rows: tuple[RawBar, ...]
    excluded_series_rows: int
    session_date: str
    source_sha256: str


def _as_date(value: str, field: str) -> date:
    try:
        return date.fromisoformat(value)
    except (ValueError, TypeError):
        raise DataValidationError(f"{field} must use YYYY-MM-DD: {value!r}") from None


def _decimal(value: str, field: str, *, positive: bool = False) -> Decimal:
    try:
        result = Decimal(value)
    except (InvalidOperation, TypeError):
        raise DataValidationError(f"Invalid numeric {field}: {value!r}") from None
    if not result.is_finite() or (positive and result <= 0):
        raise DataValidationError(f"Invalid {field}: {value!r}")
    return result


def _integer(value: str, field: str, *, maximum_digits: int | None = None) -> int:
    if not value or not re.fullmatch(r"-?\d+", value):
        raise DataValidationError(f"Invalid integer {field}: {value!r}")
    if maximum_digits is not None and len(value.lstrip("-")) > maximum_digits:
        raise DataValidationError(f"{field} exceeds its specified precision")
    return int(value)


def _read_csv_bytes(path: Path) -> tuple[bytes, str, str]:
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if zipfile.is_zipfile(io.BytesIO(data)):
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = [n for n in zf.namelist() if not n.endswith("/")]
            if len(names) != 1 or not names[0].lower().endswith(".csv"):
                raise DataValidationError("UDiFF ZIP must contain exactly one CSV member")
            return zf.read(names[0]), names[0], digest
    return data, path.name, digest


def load_udiff_bhavcopy(path: str | Path, *, expected_session: str | None = None,
                        supported_series: frozenset[str] = PAPER_EQUITY_SERIES,
                        source_sha256: str | None = None,
                        source_filename: str | None = None) -> ImportResult:
    """Parse verified 34-column NSE CM UDiFF final ZIP/CSV.

    Only CM/NSE/STK/EQ records become cash-equity bars. Other valid series are
    explicitly counted as out-of-scope, not treated as malformed records.
    """
    path = Path(path)
    raw, member_name, actual_digest = _read_csv_bytes(path)
    if source_sha256 is not None and source_sha256.lower() != actual_digest:
        raise DataValidationError("Caller-supplied source SHA-256 does not match actual source bytes")
    digest = actual_digest
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError as exc:
        raise DataValidationError("Official UDiFF file must be ASCII CSV") from exc
    reader = csv.DictReader(io.StringIO(text, newline=""))
    if tuple(reader.fieldnames or ()) != UDIFF_FIELDS:
        raise DataValidationError(f"UDiFF headers do not exactly match verified schema: {reader.fieldnames}")
    rows, seen, excluded = [], set(), 0
    source_name = source_filename or path.name
    filename_dates = re.findall(r"(?<!\d)(\d{8})(?!\d)", source_name)
    filename_session = datetime.strptime(filename_dates[-1], "%Y%m%d").date().isoformat() if filename_dates else None
    for line_no, row in enumerate(reader, start=2):
        if None in row or any(value is None for value in row.values()):
            raise DataValidationError(f"Malformed row length at line {line_no}")
        d = _as_date(row["TradDt"], "TradDt")
        if any(not row.get(field, "").strip() for field in UDIFF_REQUIRED_CM_FIELDS):
            raise DataValidationError(f"Missing required CM value (BizDt/SttlmPric) at line {line_no}")
        business_date = _as_date(row["BizDt"], "BizDt")
        if business_date != d:
            raise DataValidationError(f"BizDt disagrees with TradDt at line {line_no}")
        if expected_session and d != _as_date(expected_session, "expected_session"):
            raise DataValidationError(f"Unexpected session date {d.isoformat()}")
        if filename_session and d.isoformat() != filename_session:
            raise DataValidationError(f"Filename date {filename_session} disagrees with row date {d}")
        if row["Sgmt"] != SEGMENT_CM or row["Src"] != SOURCE_NSE or row["FinInstrmTp"] != INSTRUMENT_STOCK:
            raise DataValidationError(f"Unexpected UDiFF scope fields at line {line_no}")
        if row["SsnId"] not in SESSION_IDS:
            raise DataValidationError(f"Unsupported SsnId at line {line_no}: {row['SsnId']!r}")
        sym, series = row["TckrSymb"], row["SctySrs"]
        if not sym or len(sym) > 12 or not re.fullmatch(r"[A-Z0-9&._-]+", sym):
            raise DataValidationError(f"Invalid TckrSymb at line {line_no}: {sym!r}")
        if not series or len(series) > 4 or not re.fullmatch(r"[A-Z0-9]+", series):
            raise DataValidationError(f"Invalid SctySrs at line {line_no}: {series!r}")
        key = (d.isoformat(), sym, series)
        if key in seen:
            raise DataValidationError(f"Duplicate session/symbol/series row at line {line_no}: {key}")
        seen.add(key)
        required_text = ("FinInstrmId", "ISIN", "FinInstrmNm", "LastPric", "PrvsClsgPric",
                         "TtlTrfVal", "TtlNbOfTxsExctd", "NewBrdLotQty")
        if any(not row[field].strip() for field in required_text):
            raise DataValidationError(f"Missing required CM value at line {line_no}")
        _integer(row["FinInstrmId"], "FinInstrmId", maximum_digits=10)
        if len(row["ISIN"]) != 12:
            raise DataValidationError(f"CM ISIN must contain 12 characters at line {line_no}")
        _decimal(row["LastPric"], "LastPric", positive=True)
        _decimal(row["PrvsClsgPric"], "PrvsClsgPric", positive=True)
        _decimal(row["SttlmPric"], "SttlmPric", positive=True)
        transfer_value = _decimal(row["TtlTrfVal"], "TtlTrfVal")
        if transfer_value < 0:
            raise DataValidationError(f"Negative TtlTrfVal at line {line_no}")
        if _integer(row["TtlNbOfTxsExctd"], "TtlNbOfTxsExctd") < 0:
            raise DataValidationError(f"Negative TtlNbOfTxsExctd at line {line_no}")
        if _integer(row["NewBrdLotQty"], "NewBrdLotQty", maximum_digits=12) <= 0:
            raise DataValidationError(f"Invalid NewBrdLotQty at line {line_no}")
        if any(row[k].strip() for k in ("XpryDt", "FininstrmActlXpryDt", "StrkPric", "OptnTp",
                                       "UndrlygPric", "OpnIntrst", "ChngInOpnIntrst", "Rsvd1", "Rsvd2", "Rsvd3", "Rsvd4")):
            raise DataValidationError(f"Unexpected conditional/blank CM field at line {line_no}")
        o, h, l, c = (_decimal(row[k], k, positive=True) for k in PRICE_FIELDS)
        if h < max(o, l, c) or l > min(o, h, c):
            raise DataValidationError(f"Invalid OHLC relationship at line {line_no}")
        vol = _integer(row["TtlTradgVol"], "TtlTradgVol", maximum_digits=25)
        if vol < 0:
            raise DataValidationError(f"Negative volume at line {line_no}")
        if series not in supported_series:
            excluded += 1
            continue
        rows.append(RawBar(d.isoformat(), sym, series, o, h, l, c, vol, row["ISIN"],
                           int(row["FinInstrmId"]), digest,
                           source_name, vol == 0))
    if not rows:
        raise DataValidationError("No supported EQ stock bars found")
    return ImportResult(tuple(rows), excluded, rows[0].session_date, digest)


@dataclass(frozen=True)
class IndexBar:
    session_date: str
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    shares_traded: int
    turnover_crore: Decimal


def load_nifty50_history(path: str | Path) -> tuple[IndexBar, ...]:
    """Load the actual NSE Historical Index Data CSV export schema."""
    path = Path(path)
    text = path.read_text(encoding="utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    fields = tuple((h or "").strip() for h in (reader.fieldnames or ()))
    if fields != NIFTY_CSV_FIELDS:
        raise DataValidationError(f"Nifty CSV header is not the verified table schema: {reader.fieldnames}")
    reader.fieldnames = list(fields)
    result, seen = [], set()
    for line_no, row in enumerate(reader, start=2):
        raw_date = (row["Date"] or "").strip()
        try:
            d = datetime.strptime(raw_date, "%d-%b-%Y").date()
        except ValueError:
            try:
                d = date.fromisoformat(raw_date)
            except ValueError:
                raise DataValidationError(f"Invalid Nifty DATE at line {line_no}: {raw_date!r}") from None
        ds = d.isoformat()
        if ds in seen:
            raise DataValidationError(f"Duplicate Nifty date: {ds}")
        seen.add(ds)
        o, h, l, c = (_decimal(row[k].replace(",", ""), k, positive=True)
                      for k in ("Open", "High", "Low", "Close"))
        if h < max(o, l, c) or l > min(o, h, c):
            raise DataValidationError(f"Invalid Nifty OHLC at line {line_no}")
        shares = _integer(row["Shares Traded"].replace(",", ""), "Shares Traded")
        turnover = _decimal(row[NIFTY_CSV_FIELDS[-1]].replace(",", ""), "TURNOVER")
        if shares < 0 or turnover < 0:
            raise DataValidationError(f"Negative Nifty volume/turnover at line {line_no}")
        result.append(IndexBar(ds, o, h, l, c, shares, turnover))
    if not result:
        raise DataValidationError("Nifty history contains no data rows")
    return tuple(sorted(result, key=lambda x: x.session_date))


def diagnose_date_alignment(stock_bars, index_bars) -> dict[str, tuple[str, ...]]:
    """Report date mismatches only; never synthesize or forward-fill observations."""
    stock_dates = {str(row.session_date if hasattr(row, "session_date") else row["date"])[:10]
                   for row in stock_bars}
    index_dates = {str(row.session_date if hasattr(row, "session_date") else row["date"])[:10]
                   for row in index_bars}
    return {"stock_dates_absent_from_index": tuple(sorted(stock_dates - index_dates)),
            "index_sessions_missing_stock_bar": tuple(sorted(index_dates - stock_dates))}
