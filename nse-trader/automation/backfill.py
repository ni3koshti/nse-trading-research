"""Phase 6.2 official NSE 5-year historical backfill, corporate-action audit, and coverage report."""
from __future__ import annotations

import csv
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
from pathlib import Path
import re
import sqlite3
import sys
import time
from typing import Any
import zipfile

import pandas as pd
import requests

NSE_DIR = Path(__file__).resolve().parents[1]
if str(NSE_DIR) not in sys.path:
    sys.path.insert(0, str(NSE_DIR))

from app.services import AppPaths, default_paths
from automation.daily_job import (
    NSE_INDEX_BASIS,
    NSE_UNADJUSTED_BASIS,
    audit_price_basis_consistency,
    classify_nse_session,
    import_official_nifty_index,
)
from data_quality import validate as dq_validate, write_report as dq_write_report
from free_data_pipeline.pipeline import (
    bhavcopy_url,
    download_bhavcopy,
    ingest_bhavcopy,
    sha256_file,
)
from free_data_pipeline.registry import Registry
from normalize_data import (
    HOLIDAY_EXCLUSIONS,
    MIN_HISTORY_SESSIONS,
    SPECIAL_SESSIONS as NORMALIZE_SPECIAL_SESSIONS,
    build_calendar,
    normalize_file,
)
from nse_calendar import migrate_legacy_calendar, serialize_calendar
from paper_trading.ingest import DataValidationError, ImportResult, RawBar

UDIFF_START_DATE = date(2024, 1, 1)
EQUITY_L_URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
SME_EQUITY_L_URL = "https://nsearchives.nseindia.com/content/equities/SME_EQUITY_L.csv"
NSE_CA_API = "https://www.nseindia.com/api/corporates-corporateActions"

BASIS_NO_CA = "NSE_OFFICIAL_UNADJUSTED_NO_SPLIT_BONUS"
BASIS_SPLIT_BONUS = "NSE_OFFICIAL_SPLIT_BONUS_ADJUSTED"
BASIS_BLOCKED_CA = "BLOCKED_UNRESOLVED_CORPORATE_ACTION"

COMPLEX_CA_KEYWORDS = (
    "demerger",
    "merger",
    "amalgamation",
    "rights",
    "consolidation",
    "reduction",
    "spin off",
    "spin-off",
    "scheme of arrangement",
)


def legacy_cm_bhavcopy_url(session: date) -> str:
    mon = session.strftime("%b").upper()
    day = session.strftime("%d%b%Y").upper()
    return f"https://nsearchives.nseindia.com/content/historical/EQUITIES/{session.year}/{mon}/cm{day}bhav.csv.zip"


def sme_bhavcopy_url(session: date) -> str:
    return f"https://nsearchives.nseindia.com/archives/sme/bhavcopy/sme{session.strftime('%d%m%Y')}.csv"


def _nse_headers() -> dict[str, str]:
    return {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "*/*",
        "Referer": "https://www.nseindia.com/",
    }


def _parse_decimal(value: str, field: str, *, positive: bool = False) -> Decimal:
    try:
        dec = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise DataValidationError(f"Invalid {field}: {value!r}") from None
    if not dec.is_finite() or (positive and dec <= 0):
        raise DataValidationError(f"Non-positive or non-finite {field}: {value!r}")
    return dec


def _parse_int(value: str, field: str) -> int:
    text = str(value).strip()
    if not re.fullmatch(r"\d+", text):
        raise DataValidationError(f"Invalid integer {field}: {value!r}")
    return int(text)


def load_legacy_cm_bhavcopy(
    path: str | Path,
    *,
    expected_session: str,
    supported_series: frozenset[str] = frozenset({"EQ", "SM"}),
    source_sha256: str | None = None,
    source_filename: str | None = None,
) -> ImportResult:
    """Parse pre-2024 official NSE cmDDMMMYYYYbhav.csv.zip strictly by ISIN and series."""
    path = Path(path)
    raw = path.read_bytes()
    actual_sha = hashlib.sha256(raw).hexdigest()
    if source_sha256 and source_sha256.lower() != actual_sha:
        raise DataValidationError("Legacy Bhavcopy SHA-256 mismatch")

    if zipfile.is_zipfile(io.BytesIO(raw)):
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            names = [n for n in zf.namelist() if not n.endswith("/") and n.lower().endswith(".csv")]
            if len(names) != 1:
                raise DataValidationError("Legacy Bhavcopy ZIP must contain exactly one CSV")
            text = zf.read(names[0]).decode("utf-8-sig", errors="replace")
    else:
        text = raw.decode("utf-8-sig", errors="replace")

    reader = csv.DictReader(io.StringIO(text, newline=""))
    required = {"SYMBOL", "SERIES", "OPEN", "HIGH", "LOW", "CLOSE", "TOTTRDQTY", "TIMESTAMP", "ISIN"}
    fields = {str(h).strip() for h in (reader.fieldnames or []) if h}
    if not required.issubset(fields):
        raise DataValidationError(f"Legacy Bhavcopy missing columns: {sorted(required - fields)}")

    expected_dt = date.fromisoformat(expected_session)
    rows: list[RawBar] = []
    seen: set[tuple[str, str, str]] = set()
    excluded = 0
    invalid_rows = 0
    src_name = source_filename or path.name

    for line_no, raw_row in enumerate(reader, start=2):
        row = {str(k).strip(): (v or "").strip() for k, v in raw_row.items() if k}
        ts_raw = row.get("TIMESTAMP", "")
        parsed_dt = None
        for fmt in ("%d-%b-%Y", "%Y-%m-%d", "%d-%m-%Y"):
            try:
                parsed_dt = datetime.strptime(ts_raw, fmt).date()
                break
            except ValueError:
                continue
        if parsed_dt is None or parsed_dt != expected_dt:
            raise DataValidationError(f"Unexpected legacy Bhavcopy TIMESTAMP {ts_raw!r} at line {line_no}")

        sym = row.get("SYMBOL", "").upper()
        series = row.get("SERIES", "").upper()
        isin = row.get("ISIN", "").upper()
        if not sym or not series:
            raise DataValidationError(f"Missing symbol/series at line {line_no}")
        if series not in supported_series:
            excluded += 1
            continue
        if len(isin) != 12 or not re.fullmatch(r"INE[A-Z0-9]{9}", isin):
            excluded += 1
            continue

        key = (expected_session, isin, series)
        if key in seen:
            raise DataValidationError(f"Duplicate ISIN/series row at line {line_no}: {key}")
        seen.add(key)

        o = _parse_decimal(row["OPEN"], "OPEN", positive=True)
        h = _parse_decimal(row["HIGH"], "HIGH", positive=True)
        l = _parse_decimal(row["LOW"], "LOW", positive=True)
        c = _parse_decimal(row["CLOSE"], "CLOSE", positive=True)
        if h < max(o, l, c) or l > min(o, h, c):
            raise DataValidationError(f"Invalid OHLC relationship at line {line_no}")
        vol = _parse_int(row["TOTTRDQTY"], "TOTTRDQTY")
        rows.append(
            RawBar(
                session_date=expected_session,
                symbol=sym,
                series=series,
                open=o,
                high=h,
                low=l,
                close=c,
                volume=vol,
                isin=isin,
                fin_instrm_id=0,
                source_sha256=actual_sha,
                source_filename=src_name,
                zero_volume=(vol == 0),
            )
        )

    if not rows:
        raise DataValidationError(f"No supported EQ/SM rows in legacy Bhavcopy {src_name}")
    return ImportResult(tuple(rows), excluded, expected_session, actual_sha)


def ingest_legacy_cm_bhavcopy(
    source: str | Path,
    data_dir: str | Path,
    *,
    trade_date: str,
    universe_path: str | Path | None = None,
    source_url: str | None = None,
) -> dict[str, Any]:
    """Archive and ingest a pre-2024 legacy official NSE CM Bhavcopy idempotently."""
    source, data_dir = Path(source), Path(data_dir)
    archive_dir = data_dir / "archives"
    archive_dir.mkdir(parents=True, exist_ok=True)
    digest = sha256_file(source)
    archived = archive_dir / f"{digest}_{source.name}"
    if not archived.exists():
        archived.write_bytes(source.read_bytes())

    parsed = load_legacy_cm_bhavcopy(
        archived,
        expected_session=trade_date,
        supported_series=frozenset({"EQ", "SM"}),
        source_sha256=digest,
        source_filename=archived.name,
    )

    registry = Registry(data_dir / "nse_pipeline.sqlite3")
    uni_by_isin: dict[str, str] = {}
    if universe_path and Path(universe_path).is_file():
        uni = pd.read_csv(universe_path, dtype=str)
        for _, r in uni.iterrows():
            isin = str(r.get("ISIN Code") or "").strip().upper()
            cname = str(r.get("Company Name") or "").strip()
            if isin:
                uni_by_isin[isin] = cname

    new_bars = duplicate_bars = 0
    try:
        registry.record_source({
            "sha256": digest,
            "source_type": "NSE_CM_LEGACY_BHAVCOPY",
            "source_url": source_url or legacy_cm_bhavcopy_url(date.fromisoformat(trade_date)),
            "source_filename": source.name,
            "retrieval_time_utc": datetime.now(timezone.utc).isoformat(),
            "trade_date": trade_date,
            "parser_version": "nse-legacy-cm-v1",
            "file_status": "IMPORTED",
        })
        for bar in parsed.rows:
            segment = "SME" if bar.series == "SM" else "MAIN_BOARD"
            registry.upsert_security({
                "isin": bar.isin,
                "symbol": bar.symbol,
                "company_name": uni_by_isin.get(bar.isin, ""),
                "exchange_segment": "NSE",
                "series": bar.series,
                "security_type": "EQUITY",
                "listing_status": "LISTED",
                "suspended": 0,
                "mapping_status": "ISIN_VERIFIED",
                "segment": segment,
                "source": "NSE_CM_LEGACY",
                "effective_date": trade_date,
                "last_update_date": trade_date,
            })
            is_new = registry.upsert_bar({
                "isin": bar.isin,
                "trade_date": bar.session_date,
                "symbol": bar.symbol,
                "series": bar.series,
                "open": str(bar.open),
                "high": str(bar.high),
                "low": str(bar.low),
                "close": str(bar.close),
                "volume": bar.volume,
                "turnover": None,
                "source_sha256": digest,
                "source_filename": source.name,
                "adjusted": 0,
            })
            if is_new:
                new_bars += 1
            else:
                duplicate_bars += 1
        registry.commit()
    except Exception:
        registry.connection.rollback()
        raise
    finally:
        registry.close()

    return {
        "status": "SUCCESS",
        "trade_date": trade_date,
        "source_filename": source.name,
        "source_sha256": digest,
        "parser_version": "nse-legacy-cm-v1",
        "valid_bars": len(parsed.rows),
        "excluded_series_rows": parsed.excluded_series_rows,
        "new_bars": new_bars,
        "duplicate_bars": duplicate_bars,
        "invalid_rows": 0,
        "securities_updated": len(parsed.rows),
    }


def _load_udiff_compat_rows(
    path: Path,
    *,
    expected_session: str,
    digest: str,
    source_filename: str,
    supported_series: frozenset[str] = frozenset({"EQ", "SM"}),
) -> ImportResult:
    """Parse early-2024 or UTF-8 official UDiFF CM Bhavcopy archives (e.g. Rsvd01..04 trailing comma)."""
    raw = path.read_bytes()
    if zipfile.is_zipfile(io.BytesIO(raw)):
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            names = [n for n in zf.namelist() if not n.endswith("/") and n.lower().endswith(".csv")]
            if len(names) != 1:
                raise DataValidationError("UDiFF Bhavcopy ZIP must contain exactly one CSV")
            text = zf.read(names[0]).decode("utf-8-sig", errors="replace")
    else:
        text = raw.decode("utf-8-sig", errors="replace")

    reader = csv.DictReader(io.StringIO(text, newline=""))
    fields = {str(h).strip() for h in (reader.fieldnames or []) if h and str(h).strip()}
    required = {
        "TradDt", "BizDt", "Sgmt", "Src", "FinInstrmTp", "FinInstrmId",
        "ISIN", "TckrSymb", "SctySrs", "OpnPric", "HghPric", "LwPric",
        "ClsPric", "TtlTradgVol", "SsnId",
    }
    if not required.issubset(fields):
        raise DataValidationError(f"UDiFF compat missing required fields: {sorted(required - fields)}")
    # Allow only known Rsvd1..4 or Rsvd01..04 + FinInstrm fields.
    extra_rsvd = fields - required
    allowed_optional = {
        "XpryDt", "FininstrmActlXpryDt", "StrkPric", "OptnTp", "FinInstrmNm",
        "LastPric", "PrvsClsgPric", "UndrlygPric", "SttlmPric", "OpnIntrst",
        "ChngInOpnIntrst", "TtlTrfVal", "TtlNbOfTxsExctd", "NewBrdLotQty", "Rmks",
        "Rsvd1", "Rsvd2", "Rsvd3", "Rsvd4", "Rsvd01", "Rsvd02", "Rsvd03", "Rsvd04",
    }
    if not extra_rsvd.issubset(allowed_optional):
        raise DataValidationError(f"Unexpected UDiFF compat columns: {sorted(extra_rsvd - allowed_optional)}")

    expected_dt = date.fromisoformat(expected_session)
    rows: list[RawBar] = []
    seen: set[tuple[str, str, str]] = set()
    excluded = 0
    invalid_rows = 0

    for line_no, raw_row in enumerate(reader, start=2):
        trad_raw = (raw_row.get("TradDt") or "").strip()
        biz_raw = (raw_row.get("BizDt") or "").strip()
        if trad_raw != expected_dt.isoformat() or biz_raw != expected_dt.isoformat():
            raise DataValidationError(f"Unexpected UDiFF TradDt/BizDt at line {line_no}: {trad_raw!r}/{biz_raw!r}")
        if (raw_row.get("Sgmt") or "").strip() != "CM" or (raw_row.get("Src") or "").strip() != "NSE":
            raise DataValidationError(f"Unexpected UDiFF Sgmt/Src at line {line_no}")
        if (raw_row.get("FinInstrmTp") or "").strip() != "STK":
            excluded += 1
            continue
        series = (raw_row.get("SctySrs") or "").strip().upper()
        sym = (raw_row.get("TckrSymb") or "").strip().upper()
        isin = (raw_row.get("ISIN") or "").strip().upper()
        if series not in supported_series:
            excluded += 1
            continue
        if len(isin) != 12 or not re.fullmatch(r"INE[A-Z0-9]{9}", isin):
            excluded += 1
            continue
        key = (expected_session, isin, series)
        if key in seen:
            raise DataValidationError(f"Duplicate UDiFF ISIN/series row at line {line_no}: {key}")
        seen.add(key)

        try:
            o = _parse_decimal(raw_row.get("OpnPric", ""), "OpnPric", positive=True)
            h = _parse_decimal(raw_row.get("HghPric", ""), "HghPric", positive=True)
            l = _parse_decimal(raw_row.get("LwPric", ""), "LwPric", positive=True)
            c = _parse_decimal(raw_row.get("ClsPric", ""), "ClsPric", positive=True)
            if h < max(o, l, c) or l > min(o, h, c):
                raise DataValidationError(f"Invalid OHLC relationship at line {line_no}")
            vol = _parse_int(raw_row.get("TtlTradgVol", ""), "TtlTradgVol")
            inst_id = _parse_int(raw_row.get("FinInstrmId", "0"), "FinInstrmId")
        except DataValidationError:
            invalid_rows += 1
            continue
        rows.append(
            RawBar(
                session_date=expected_session,
                symbol=sym,
                series=series,
                open=o,
                high=h,
                low=l,
                close=c,
                volume=vol,
                isin=isin,
                fin_instrm_id=inst_id,
                source_sha256=digest,
                source_filename=source_filename,
                zero_volume=(vol == 0),
            )
        )

    if not rows:
        raise DataValidationError(f"No supported EQ/SM rows in UDiFF compat Bhavcopy {source_filename}")
    return ImportResult(tuple(rows), excluded, expected_session, digest), invalid_rows


def ingest_udiff_compat_bhavcopy(
    source: str | Path,
    data_dir: str | Path,
    *,
    trade_date: str,
    universe_path: str | Path | None = None,
    source_url: str | None = None,
) -> dict[str, Any]:
    """Archive and ingest official UDiFF CM Bhavcopy when early-2024 Rsvd01..04 headers are present."""
    source, data_dir = Path(source), Path(data_dir)
    archive_dir = data_dir / "archives"
    archive_dir.mkdir(parents=True, exist_ok=True)
    digest = sha256_file(source)
    archived = archive_dir / f"{digest}_{source.name}"
    if not archived.exists():
        archived.write_bytes(source.read_bytes())

    parsed, invalid_rows = _load_udiff_compat_rows(
        archived,
        expected_session=trade_date,
        digest=digest,
        source_filename=archived.name,
    )

    registry = Registry(data_dir / "nse_pipeline.sqlite3")
    uni_by_isin: dict[str, str] = {}
    if universe_path and Path(universe_path).is_file():
        uni = pd.read_csv(universe_path, dtype=str)
        for _, r in uni.iterrows():
            isin = str(r.get("ISIN Code") or "").strip().upper()
            cname = str(r.get("Company Name") or "").strip()
            if isin:
                uni_by_isin[isin] = cname

    new_bars = duplicate_bars = 0
    try:
        registry.record_source({
            "sha256": digest,
            "source_type": "NSE_CM_UDIFF_BHAVCOPY_COMPAT",
            "source_url": source_url or bhavcopy_url(date.fromisoformat(trade_date)),
            "source_filename": source.name,
            "retrieval_time_utc": datetime.now(timezone.utc).isoformat(),
            "trade_date": trade_date,
            "parser_version": "nse-udiff-compat-v1",
            "file_status": "IMPORTED",
            "row_count": len(parsed.rows),
        })
        for bar in parsed.rows:
            segment = "SME" if bar.series == "SM" else "MAIN_BOARD"
            registry.upsert_security({
                "isin": bar.isin,
                "symbol": bar.symbol,
                "company_name": uni_by_isin.get(bar.isin, ""),
                "exchange_segment": "NSE",
                "series": bar.series,
                "security_type": "EQUITY",
                "listing_status": "LISTED",
                "suspended": 0,
                "mapping_status": "ISIN_VERIFIED",
                "segment": segment,
                "source": "NSE_CM_UDIFF_COMPAT",
                "effective_date": trade_date,
                "last_update_date": trade_date,
            })
            is_new = registry.upsert_bar({
                "isin": bar.isin,
                "trade_date": bar.session_date,
                "symbol": bar.symbol,
                "series": bar.series,
                "open": str(bar.open),
                "high": str(bar.high),
                "low": str(bar.low),
                "close": str(bar.close),
                "volume": bar.volume,
                "turnover": None,
                "source_sha256": digest,
                "source_filename": source.name,
                "adjusted": 0,
            })
            if is_new:
                new_bars += 1
            else:
                duplicate_bars += 1
        registry.commit()
    except Exception:
        registry.connection.rollback()
        raise
    finally:
        registry.close()

    return {
        "status": "SUCCESS",
        "trade_date": trade_date,
        "source_filename": source.name,
        "source_sha256": digest,
        "parser_version": "nse-udiff-compat-v1",
        "valid_bars": len(parsed.rows),
        "excluded_series_rows": parsed.excluded_series_rows,
        "new_bars": new_bars,
        "duplicate_bars": duplicate_bars,
        "invalid_rows": invalid_rows,
        "securities_updated": len(parsed.rows),
    }


def fetch_and_build_security_master(
    free_nse_dir: Path,
    *,
    universe_file: Path | None = None,
    http_session: requests.Session | None = None,
) -> dict[str, Any]:
    """Download official NSE EQUITY_L / SME_EQUITY_L masters and reconcile canonical ISIN mappings."""
    masters_dir = free_nse_dir / "archives" / "masters"
    masters_dir.mkdir(parents=True, exist_ok=True)
    report_dir = free_nse_dir / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    session = http_session or requests.Session()

    by_isin: dict[str, dict[str, Any]] = {}
    unmapped_rows: list[dict[str, str]] = []
    source_hashes: dict[str, str] = {}

    for label, url, segment in (
        ("EQUITY_L.csv", EQUITY_L_URL, "MAIN_BOARD"),
        ("SME_EQUITY_L.csv", SME_EQUITY_L_URL, "SME"),
    ):
        target = masters_dir / label
        try:
            resp = session.get(url, headers=_nse_headers(), timeout=30)
            if resp.ok and resp.content:
                target.write_bytes(resp.content)
        except requests.RequestException:
            pass

        if target.is_file():
            source_hashes[label] = sha256_file(target)
            text = target.read_text(encoding="utf-8-sig", errors="replace")
            reader = csv.DictReader(io.StringIO(text))
            for raw in reader:
                row = {str(k).strip(): str(v or "").strip() for k, v in raw.items() if k}
                sym = row.get("SYMBOL", "").upper()
                isin = row.get("ISIN NUMBER", "").upper()
                series = row.get("SERIES", "").upper() or ("SM" if segment == "SME" else "EQ")
                cname = row.get("NAME OF COMPANY", "")
                if not sym or sym.startswith("*"):
                    continue
                if len(isin) != 12 or not re.fullmatch(r"IN[A-Z0-9]{10}", isin):
                    unmapped_rows.append({
                        "symbol": sym,
                        "isin": isin,
                        "source": label,
                        "reason": "MISSING_OR_INVALID_ISIN",
                    })
                    continue
                if isin in by_isin and by_isin[isin]["symbol"] != sym:
                    unmapped_rows.append({
                        "symbol": sym,
                        "isin": isin,
                        "source": label,
                        "reason": f"DUPLICATE_ISIN_SYMBOL_CONFLICT:{by_isin[isin]['symbol']}!={sym}",
                    })
                    continue
                by_isin[isin] = {
                    "isin": isin,
                    "symbol": sym,
                    "company_name": cname,
                    "series": series,
                    "segment": "SME" if series == "SM" else segment,
                    "date_of_listing": row.get("DATE OF LISTING", ""),
                    "source": label,
                }

    # Supplement with local nifty500_universe.csv for any listed symbol metadata missing in CSVs.
    if universe_file and universe_file.is_file():
        uni = pd.read_csv(universe_file, dtype=str)
        for _, r in uni.iterrows():
            isin = str(r.get("ISIN Code") or "").strip().upper()
            sym = str(r.get("Symbol") or "").strip().upper()
            if not isin or not sym:
                continue
            if isin not in by_isin:
                by_isin[isin] = {
                    "isin": isin,
                    "symbol": sym,
                    "company_name": str(r.get("Company Name") or "").strip(),
                    "series": str(r.get("Series") or "EQ").strip().upper(),
                    "segment": "MAIN_BOARD",
                    "date_of_listing": "",
                    "source": universe_file.name,
                }
            elif not by_isin[isin].get("industry"):
                by_isin[isin]["industry"] = str(r.get("Industry") or "").strip()

    # Also detect symbol collisions across different ISINs.
    sym_to_isins: dict[str, set[str]] = {}
    for isin, meta in by_isin.items():
        sym_to_isins.setdefault(meta["symbol"], set()).add(isin)
    for sym, isins in sorted(sym_to_isins.items()):
        if len(isins) > 1:
            unmapped_rows.append({
                "symbol": sym,
                "isin": ";".join(sorted(isins)),
                "source": "MASTER_RECONCILIATION",
                "reason": "AMBIGUOUS_SYMBOL_MULTIPLE_ISINS",
            })

    master_df = pd.DataFrame(sorted(by_isin.values(), key=lambda x: (x["symbol"], x["isin"])))
    master_csv = report_dir / "official_security_master.csv"
    master_df.to_csv(master_csv, index=False)
    unmapped_csv = report_dir / "unmapped_securities.csv"
    pd.DataFrame(unmapped_rows, columns=["symbol", "isin", "source", "reason"]).to_csv(
        unmapped_csv, index=False
    )
    return {
        "master_by_isin": by_isin,
        "master_csv": str(master_csv),
        "unmapped_csv": str(unmapped_csv),
        "total_isins": len(by_isin),
        "unmapped_count": len(unmapped_rows),
        "source_hashes": source_hashes,
    }


def fetch_nse_corporate_actions(
    free_nse_dir: Path,
    *,
    from_date: str,
    to_date: str,
    http_session: requests.Session | None = None,
) -> dict[str, Any]:
    """Fetch and archive official NSE corporate actions for equities and SME."""
    archive_dir = free_nse_dir / "archives"
    archive_dir.mkdir(parents=True, exist_ok=True)
    ca_cache = archive_dir / f"nse_corporate_actions_{from_date}_to_{to_date}.json"

    from_nse = date.fromisoformat(from_date).strftime("%d-%m-%Y")
    to_nse = date.fromisoformat(to_date).strftime("%d-%m-%Y")
    records: list[dict[str, Any]] = []

    if ca_cache.is_file():
        records = json.loads(ca_cache.read_text(encoding="utf-8"))
        return {
            "records": records,
            "archive_path": str(ca_cache),
            "sha256": sha256_file(ca_cache),
            "source": "CACHED_OFFICIAL_NSE_CA_ARCHIVE",
        }

    session = http_session or requests.Session()
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "application/json,*/*",
        "Referer": "https://www.nseindia.com/companies-listing/corporate-filings-actions",
    }
    try:
        session.get("https://www.nseindia.com/", headers=headers, timeout=15)
    except requests.RequestException:
        pass

    for idx_type in ("equities", "sme"):
        try:
            resp = session.get(
                NSE_CA_API,
                params={"index": idx_type, "from_date": from_nse, "to_date": to_nse},
                headers=headers,
                timeout=30,
            )
            if resp.ok:
                payload = resp.json()
                if isinstance(payload, list):
                    for item in payload:
                        item["_index_bucket"] = idx_type
                        records.append(item)
        except Exception:
            continue

    if records:
        ca_cache.write_text(json.dumps(records, indent=2, sort_keys=True), encoding="utf-8")
        digest = sha256_file(ca_cache)
    else:
        digest = ""
    return {
        "records": records,
        "archive_path": str(ca_cache) if records else "",
        "sha256": digest,
        "source": NSE_CA_API,
    }


def parse_nse_corporate_action(record: dict[str, Any]) -> dict[str, Any]:
    """Classify one official NSE corporate action into verified SPLIT/BONUS, DIVIDEND, or UNRESOLVED."""
    subject = str(record.get("subject") or "").strip()
    low = subject.lower()
    isin = str(record.get("isin") or "").strip().upper()
    symbol = str(record.get("symbol") or "").strip().upper()
    series = str(record.get("series") or "").strip().upper()
    ex_raw = str(record.get("exDate") or "").strip()
    ex_iso = ""
    if ex_raw and ex_raw != "-":
        for fmt in ("%d-%b-%Y", "%Y-%m-%d", "%d-%m-%Y"):
            try:
                ex_iso = datetime.strptime(ex_raw, fmt).date().isoformat()
                break
            except ValueError:
                continue

    base = {
        "isin": isin,
        "symbol": symbol,
        "series": series,
        "ex_date": ex_iso,
        "subject": subject,
        "price_factor": Decimal("1"),
        "volume_factor": Decimal("1"),
        "action_class": "NON_PRICE_EVENT",
        "resolved": True,
    }

    if not ex_iso:
        return base

    # Complex / structural events must block rather than guess adjustment factors.
    if any(kw in low for kw in COMPLEX_CA_KEYWORDS):
        base["action_class"] = "COMPLEX_UNRESOLVED"
        base["resolved"] = False
        return base

    # Face Value Split: From Rs X To Re/Rs Y
    split_match = re.search(
        r"(?:face\s*value\s*split|sub[- ]division).*?from\s*(?:rs\.?|re\.?)\s*([0-9]+(?:\.[0-9]+)?)\s*(?:/-)?\s*(?:per\s*share\s*)?to\s*(?:rs\.?|re\.?)\s*([0-9]+(?:\.[0-9]+)?)",
        low,
    )
    if "split" in low or "sub-division" in low or "sub division" in low:
        if split_match:
            from_fv = Decimal(split_match.group(1))
            to_fv = Decimal(split_match.group(2))
            if from_fv > 0 and to_fv > 0 and from_fv != to_fv:
                base["action_class"] = "SPLIT"
                base["price_factor"] = to_fv / from_fv
                base["volume_factor"] = from_fv / to_fv
                return base
        base["action_class"] = "UNPARSEABLE_SPLIT"
        base["resolved"] = False
        return base

    # Bonus X:Y (X new shares for every Y held)
    bonus_match = re.search(r"\bbonus\b[^0-9]*([0-9]+(?:\.[0-9]+)?)\s*:\s*([0-9]+(?:\.[0-9]+)?)", low)
    if "bonus" in low:
        if bonus_match:
            new_s = Decimal(bonus_match.group(1))
            old_s = Decimal(bonus_match.group(2))
            if new_s > 0 and old_s > 0:
                base["action_class"] = "BONUS"
                base["price_factor"] = old_s / (new_s + old_s)
                base["volume_factor"] = (new_s + old_s) / old_s
                return base
        base["action_class"] = "UNPARSEABLE_BONUS"
        base["resolved"] = False
        return base

    if "dividend" in low:
        base["action_class"] = "DIVIDEND_UNADJUSTED_DOCUMENTED"
        base["resolved"] = True
        return base

    return base


def _existing_dates_in_index(index_path: Path) -> set[str]:
    if not index_path.is_file():
        return set()
    try:
        df = pd.read_csv(index_path, usecols=["Date"], dtype=str)
        return {str(d)[:10] for d in df["Date"].dropna()}
    except Exception:
        return set()


def _existing_imported_dates(db_path: Path) -> set[str]:
    if not db_path.is_file():
        return set()
    con = sqlite3.connect(db_path)
    try:
        has_tbl = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_inventory'"
        ).fetchone()
        if not has_tbl:
            return set()
        rows = con.execute(
            "SELECT DISTINCT trade_date FROM source_inventory WHERE file_status='IMPORTED' AND COALESCE(trade_date, '') != ''"
        ).fetchall()
        return {str(r[0])[:10] for r in rows}
    except sqlite3.Error:
        return set()
    finally:
        con.close()


def _download_and_ingest_one_bhavcopy(
    session_date: date,
    free_nse_dir: Path,
    universe_file: Path,
    http_session: requests.Session,
) -> dict[str, Any]:
    session_iso = session_date.isoformat()
    downloads_dir = free_nse_dir / "downloads"
    downloads_dir.mkdir(parents=True, exist_ok=True)

    if session_date >= UDIFF_START_DATE:
        dl = download_bhavcopy(session_date, downloads_dir, session_module=http_session)
        if dl.get("status") != "DOWNLOADED":
            return {"status": "UNAVAILABLE", "reason": dl.get("reason", "NOT_FOUND"), "url": dl.get("url", "")}
        try:
            rep = ingest_bhavcopy(
                dl["path"],
                free_nse_dir,
                trade_date=session_iso,
                universe_path=universe_file,
                source_url=dl.get("url"),
            )
            return {"status": "IMPORTED", "report": rep, "url": dl.get("url", "")}
        except DataValidationError as exc:
            msg = str(exc)
            compat_triggers = (
                "UDiFF headers do not exactly match verified schema",
                "ASCII",
                "Missing required CM value",
                "Invalid TckrSymb",
                "Unsupported SsnId",
                "Unexpected UDiFF scope fields",
                "Invalid OHLC relationship",
                "Invalid ",
                "Non-positive",
            )
            if not any(trigger in msg for trigger in compat_triggers):
                raise
            rep = ingest_udiff_compat_bhavcopy(
                dl["path"],
                free_nse_dir,
                trade_date=session_iso,
                universe_path=universe_file,
                source_url=dl.get("url"),
            )
            return {"status": "IMPORTED", "report": rep, "url": dl.get("url", "")}

    url = legacy_cm_bhavcopy_url(session_date)
    dest = downloads_dir / url.rsplit("/", 1)[-1]
    if not dest.is_file():
        try:
            resp = http_session.get(url, headers=_nse_headers(), timeout=45)
        except requests.RequestException as exc:
            return {"status": "UNAVAILABLE", "reason": f"DOWNLOAD_ERROR:{type(exc).__name__}", "url": url}
        if resp.status_code == 404:
            return {"status": "UNAVAILABLE", "reason": "NOT_PUBLISHED_OR_HOLIDAY", "url": url}
        if not resp.ok or not resp.content:
            return {"status": "UNAVAILABLE", "reason": f"HTTP_{resp.status_code}", "url": url}
        tmp = dest.with_suffix(".zip.tmp")
        tmp.write_bytes(resp.content)
        tmp.replace(dest)

    rep = ingest_legacy_cm_bhavcopy(
        dest,
        free_nse_dir,
        trade_date=session_iso,
        universe_path=universe_file,
        source_url=url,
    )
    return {"status": "IMPORTED", "report": rep, "url": url}


def export_official_unadjusted_and_build_strategy_series(
    *,
    free_nse_dir: Path,
    db_path: Path,
    master_by_isin: dict[str, dict[str, Any]],
    ca_records: list[dict[str, Any]],
    universe_file: Path,
    end_date: str,
) -> dict[str, Any]:
    """Export raw unadjusted NSE CSVs by ISIN and build documented strategy series + coverage report."""
    unadjusted_dir = free_nse_dir / "unadjusted_history"
    processed_nse_dir = free_nse_dir / "processed_nse"
    report_dir = free_nse_dir / "reports"
    unadjusted_dir.mkdir(parents=True, exist_ok=True)
    processed_nse_dir.mkdir(parents=True, exist_ok=True)
    report_dir.mkdir(parents=True, exist_ok=True)

    index_path = unadjusted_dir / "NIFTY50_NSE.csv"
    if not index_path.is_file():
        raise FileNotFoundError(f"Official NSE NIFTY50 index file missing: {index_path}")

    # Load all bars from SQLite in a single bulk query for speed & ISIN fidelity.
    con = sqlite3.connect(db_path)
    try:
        bars_df = pd.read_sql_query(
            """
            SELECT isin, trade_date, symbol, series, open, high, low, close, volume,
                   source_sha256, source_filename, adjusted
            FROM daily_bars
            WHERE trade_date <= ? AND adjusted = 0 AND series IN ('EQ', 'SM')
            ORDER BY isin, trade_date
            """,
            con,
            params=(end_date,),
        )
    finally:
        con.close()

    # Separate special/Muhurat sessions cleanly from regular strategy history.
    special_dates = {
        *(str(d) for d in NORMALIZE_SPECIAL_SESSIONS),
    }
    holiday_dates = {ts.strftime("%Y-%m-%d") for ts in HOLIDAY_EXCLUSIONS}

    special_mask = bars_df["trade_date"].isin(special_dates)
    special_df = bars_df.loc[special_mask].copy()
    if not special_df.empty:
        sp_out = special_df[["symbol", "isin", "series", "trade_date", "open", "high", "low", "close", "volume", "source_sha256", "source_filename"]].rename(
            columns={
                "symbol": "Symbol",
                "trade_date": "Date",
                "open": "Open",
                "high": "High",
                "low": "Low",
                "close": "Close",
                "volume": "Volume",
            }
        )
        sp_out.to_csv(free_nse_dir / "special_session_bars.csv", index=False)

    regular_bars_df = bars_df.loc[~special_mask & ~bars_df["trade_date"].isin(holiday_dates)].copy()

    # Build corporate action map by ISIN.
    parsed_ca = [parse_nse_corporate_action(rec) for rec in ca_records]
    ca_audit_df = pd.DataFrame(parsed_ca)
    if not ca_audit_df.empty:
        ca_audit_df.to_csv(report_dir / "corporate_actions_audit.csv", index=False)

    ca_by_isin: dict[str, list[dict[str, Any]]] = {}
    for item in parsed_ca:
        if item["isin"]:
            ca_by_isin.setdefault(item["isin"], []).append(item)

    # Calendar built strictly from official NIFTY50_NSE.csv.
    calendar = build_calendar(index_path)
    calendar.to_csv(processed_nse_dir / "nse_trading_calendar.csv", index=False)
    versioned = migrate_legacy_calendar(calendar)
    (processed_nse_dir / "nse_trading_calendar_v1.csv").write_text(
        serialize_calendar(versioned), encoding="utf-8"
    )
    cal_dates = set(pd.to_datetime(calendar.Date))
    special_dt_map = {pd.Timestamp(d): info[0] for d, info in NORMALIZE_SPECIAL_SESSIONS.items()}

    # Normalize NIFTY50 itself into processed_nse/NIFTY50.csv.
    nifty_norm, _ = normalize_file(index_path, cal_dates, special_dt_map)
    nifty_norm["price_adjustment_status"] = NSE_INDEX_BASIS
    nifty_norm.to_csv(processed_nse_dir / "NIFTY50.csv", index=False)

    # Determine canonical symbol per ISIN, guarding against ambiguous duplicate symbols.
    active_isins: dict[str, dict[str, Any]] = dict(master_by_isin)
    if universe_file.is_file():
        uni = pd.read_csv(universe_file, dtype=str)
        for _, r in uni.iterrows():
            isin = str(r.get("ISIN Code") or "").strip().upper()
            sym = str(r.get("Symbol") or "").strip().upper()
            if isin and sym and isin not in active_isins:
                active_isins[isin] = {
                    "isin": isin,
                    "symbol": sym,
                    "company_name": str(r.get("Company Name") or "").strip(),
                    "series": str(r.get("Series") or "EQ").strip().upper(),
                    "segment": "MAIN_BOARD",
                    "source": universe_file.name,
                }

    # Include any ISINs present in daily_bars that belong to active_isins; also detect symbol collisions.
    symbol_owner: dict[str, str] = {}
    coverage_rows: list[dict[str, Any]] = []
    grouped = {isin: grp.copy() for isin, grp in regular_bars_df.groupby("isin", sort=False)}

    # Ensure deterministic symbol mapping (prefer master symbols, avoid clobbering different ISINs).
    ordered_isins = sorted(
        set(active_isins.keys()) | set(grouped.keys()),
        key=lambda k: (0 if k in active_isins else 1, (active_isins.get(k) or {}).get("symbol", k), k),
    )

    for isin in ordered_isins:
        if not str(isin).startswith("INE"):
            continue
        grp = grouped.get(isin)
        meta = active_isins.get(isin)
        if meta is None and grp is not None and not grp.empty:
            # Listed historically or delisted security present in Bhavcopy but absent from current EQUITY_L/SME master.
            last_sym = str(grp["symbol"].iloc[-1]).strip().upper()
            last_ser = str(grp["series"].iloc[-1]).strip().upper()
            meta = {"isin": isin, "symbol": last_sym, "series": last_ser, "segment": "SME" if last_ser == "SM" else "MAIN_BOARD", "source": "HISTORICAL_BHAVCOPY_ONLY"}
        if meta is None:
            continue

        canon_sym = str(meta["symbol"]).strip().upper()
        series = str(meta.get("series") or "EQ").strip().upper()
        if canon_sym in symbol_owner and symbol_owner[canon_sym] != isin:
            # Disambiguate reused/delisted symbol with ISIN suffix so we never overwrite another company!
            file_sym = f"{canon_sym}__{isin}.NS"
            ambiguous_symbol = True
        else:
            symbol_owner[canon_sym] = isin
            file_sym = f"{canon_sym}.NS"
            ambiguous_symbol = False

        if grp is None or grp.empty:
            coverage_rows.append({
                "isin": isin,
                "symbol": canon_sym,
                "yahoo_symbol": file_sym,
                "exchange_series": series,
                "segment": meta.get("segment", "MAIN_BOARD"),
                "first_valid_date": "",
                "last_valid_date": "",
                "valid_observations": 0,
                "expected_regular_sessions": 0,
                "missing_regular_sessions": 0,
                "duplicate_records": 0,
                "invalid_ohlcv_observations": 0,
                "zero_volume_observations": 0,
                "corporate_action_status": "NO_PRICE_DATA",
                "price_basis": NSE_UNADJUSTED_BASIS,
                "data_source": "NSE_OFFICIAL_CM_BHAVCOPY",
                "scanner_eligible": False,
                "block_reason": "NO_OFFICIAL_NSE_BARS",
            })
            continue

        # 1) Save untouched raw unadjusted CSV under free_nse/unadjusted_history/.
        raw_out = pd.DataFrame({
            "Date": grp["trade_date"].astype(str),
            "Open": pd.to_numeric(grp["open"], errors="coerce"),
            "High": pd.to_numeric(grp["high"], errors="coerce"),
            "Low": pd.to_numeric(grp["low"], errors="coerce"),
            "Close": pd.to_numeric(grp["close"], errors="coerce"),
            "Volume": pd.to_numeric(grp["volume"], errors="coerce").fillna(0).astype("int64"),
            "isin": isin,
            "series": grp["series"].astype(str),
            "price_basis": NSE_UNADJUSTED_BASIS,
            "source_sha256": grp["source_sha256"].astype(str),
            "source_filename": grp["source_filename"].astype(str),
        })
        unadj_path = unadjusted_dir / f"{file_sym}.csv"
        raw_out.to_csv(unadj_path, index=False)

        # 2) Evaluate corporate actions within [first_date, last_date].
        first_dt = str(raw_out["Date"].min())
        last_dt = str(raw_out["Date"].max())
        actions_in_span = [
            a for a in ca_by_isin.get(isin, [])
            if a["ex_date"] and first_dt < a["ex_date"] <= last_dt
        ]
        unresolved = [a for a in actions_in_span if not a["resolved"]]
        splits_bonuses = [a for a in actions_in_span if a["action_class"] in {"SPLIT", "BONUS"}]

        adj_df = raw_out[["Date", "Open", "High", "Low", "Close", "Volume"]].copy()
        for col in ("Open", "High", "Low", "Close"):
            adj_df[col] = pd.to_numeric(adj_df[col], errors="coerce").astype("float64")
        adj_df["Volume"] = pd.to_numeric(adj_df["Volume"], errors="coerce").fillna(0).astype("int64")
        if unresolved:
            ca_status = "UNRESOLVED_COMPLEX_ACTION:" + ";".join(
                f"{a['action_class']}@{a['ex_date']}" for a in unresolved
            )
            basis_label = BASIS_BLOCKED_CA
        elif splits_bonuses:
            # Apply verified official Split/Bonus adjustments strictly to derived strategy series.
            for act in sorted(splits_bonuses, key=lambda x: x["ex_date"]):
                p_factor = float(act["price_factor"])
                v_factor = float(act["volume_factor"])
                prior_mask = adj_df["Date"] < act["ex_date"]
                for col in ("Open", "High", "Low", "Close"):
                    adj_df.loc[prior_mask, col] = adj_df.loc[prior_mask, col] * p_factor
                adj_df.loc[prior_mask, "Volume"] = (adj_df.loc[prior_mask, "Volume"] * v_factor).round().astype("int64")
            ca_status = "VERIFIED_SPLIT_BONUS_ADJUSTED:" + ";".join(
                f"{a['action_class']}@{a['ex_date']}" for a in splits_bonuses
            )
            basis_label = BASIS_SPLIT_BONUS
        else:
            has_div = any(a["action_class"] == "DIVIDEND_UNADJUSTED_DOCUMENTED" for a in actions_in_span)
            ca_status = "DIVIDENDS_ONLY_UNADJUSTED" if has_div else "NO_SPLIT_BONUS_COMPLEX_ACTION"
            basis_label = BASIS_NO_CA

        # Write derived strategy pre-normalized input to temporary frame and normalize via normalize_data.
        temp_norm_src = processed_nse_dir / f".__src_{file_sym}.csv"
        adj_df.to_csv(temp_norm_src, index=False)
        try:
            normalized, _ = normalize_file(temp_norm_src, cal_dates, special_dt_map)
        finally:
            temp_norm_src.unlink(missing_ok=True)

        normalized["price_adjustment_status"] = basis_label
        if unresolved:
            # Fail-closed: unresolved corporate action blocks all bars from scanner eligibility.
            normalized["valid_price_observation"] = False
            normalized["strategy_signal_eligible"] = False
            normalized["volume_signal_eligible"] = False
            normalized["data_quality_flags"] = normalized["data_quality_flags"].apply(
                lambda f: ";".join(x for x in (str(f), "UNRESOLVED_CORPORATE_ACTION") if x and x != "nan")
            )

        normalized.to_csv(processed_nse_dir / f"{file_sym}.csv", index=False)

        valid_mask = normalized["valid_price_observation"].astype(bool)
        valid_obs = int(valid_mask.sum())
        obs_dates = set(pd.to_datetime(normalized["Date"], errors="coerce").dropna())
        if obs_dates:
            expected_set = {d for d in cal_dates if min(obs_dates) <= d <= max(obs_dates)}
            missing_cnt = len(expected_set - obs_dates)
            expected_cnt = len(expected_set)
        else:
            missing_cnt = 0
            expected_cnt = 0
        dup_cnt = int(raw_out["Date"].duplicated().sum())
        invalid_cnt = int((~valid_mask).sum())
        zero_vol_cnt = int(normalized["zero_volume_review"].astype(bool).sum())

        stale_cutoff_iso = (date.fromisoformat(end_date) - timedelta(days=30)).isoformat()
        is_stale_delisted = bool(last_dt and last_dt < stale_cutoff_iso)

        block_reasons: list[str] = []
        if unresolved:
            block_reasons.append("UNRESOLVED_CORPORATE_ACTION")
        if ambiguous_symbol:
            block_reasons.append("AMBIGUOUS_REUSED_SYMBOL")
        if is_stale_delisted:
            block_reasons.append(f"INACTIVE_OR_DELISTED_LAST_DATE:{last_dt}")
        if valid_obs < MIN_HISTORY_SESSIONS:
            block_reasons.append(f"INSUFFICIENT_HISTORY:{valid_obs}<{MIN_HISTORY_SESSIONS}")
        if missing_cnt > 10:
            block_reasons.append(f"EXCESSIVE_MISSING_SESSIONS:{missing_cnt}")

        eligible = (
            (not unresolved)
            and (not ambiguous_symbol)
            and (not is_stale_delisted)
            and (valid_obs >= MIN_HISTORY_SESSIONS)
        )
        coverage_rows.append({
            "isin": isin,
            "symbol": canon_sym,
            "yahoo_symbol": file_sym,
            "exchange_series": series,
            "segment": meta.get("segment", "MAIN_BOARD"),
            "first_valid_date": first_dt,
            "last_valid_date": last_dt,
            "valid_observations": valid_obs,
            "expected_regular_sessions": expected_cnt,
            "missing_regular_sessions": missing_cnt,
            "duplicate_records": dup_cnt,
            "invalid_ohlcv_observations": invalid_cnt,
            "zero_volume_observations": zero_vol_cnt,
            "corporate_action_status": ca_status,
            "price_basis": basis_label,
            "data_source": "NSE_OFFICIAL_CM_BHAVCOPY",
            "scanner_eligible": bool(eligible),
            "block_reason": ";".join(block_reasons),
        })

    cov_df = pd.DataFrame(coverage_rows).sort_values(["scanner_eligible", "symbol"], ascending=[False, True])
    cov_csv = report_dir / "security_coverage_report.csv"
    cov_df.to_csv(cov_csv, index=False)

    # Also write standard normalized_data_validation.csv compatible with existing services.py.
    val_df = pd.DataFrame({
        "symbol": cov_df["yahoo_symbol"],
        "source_file": cov_df["yahoo_symbol"] + ".csv",
        "in_universe": True,
        "valid_price_observations": cov_df["valid_observations"],
        "zero_volume_rows": cov_df["zero_volume_observations"],
        "invalid_rows": cov_df["invalid_ohlcv_observations"],
        "missing_calendar_sessions_within_coverage": cov_df["missing_regular_sessions"],
        "significant_gap_review": cov_df["missing_regular_sessions"] > 10,
        "gap_review_reason": cov_df["block_reason"],
        "first_date": cov_df["first_valid_date"],
        "last_date": cov_df["last_valid_date"],
        "eligible_for_signals": cov_df["scanner_eligible"],
        "adjustment_status": cov_df["price_basis"],
    })
    val_df.to_csv(report_dir / "normalized_data_validation.csv", index=False)

    summary = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "total_securities": int(len(cov_df)),
        "main_board_count": int((cov_df["exchange_series"] == "EQ").sum()),
        "sme_count": int((cov_df["exchange_series"] == "SM").sum()),
        "securities_252_plus": int((cov_df["valid_observations"] >= 252).sum()),
        "securities_500_plus": int((cov_df["valid_observations"] >= 500).sum()),
        "scanner_eligible_count": int(cov_df["scanner_eligible"].sum()),
        "unresolved_corporate_actions_count": int(
            cov_df["corporate_action_status"].astype(str).str.startswith("UNRESOLVED").sum()
        ),
        "blocked_by_data_quality_count": int((~cov_df["scanner_eligible"]).sum()),
        "latest_available_date": str(cov_df["last_valid_date"].max() or ""),
        "coverage_csv": str(cov_csv),
    }
    (report_dir / "security_coverage_summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8"
    )
    return summary


def run_official_nse_backfill(
    paths: AppPaths | None = None,
    *,
    start_date: str = "2021-12-13",
    end_date: str = "2026-12-11",
    sleep_seconds: float = 0.05,
    http_session: requests.Session | None = None,
) -> dict[str, Any]:
    """Backfill official NSE Bhavcopy, NIFTY 50 index, security master, and CA adjustments."""
    active = paths or default_paths()
    free_nse_dir = active.data_dir / "free_nse"
    unadjusted_dir = free_nse_dir / "unadjusted_history"
    report_dir = free_nse_dir / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    db_path = active.journal_db

    session = http_session or requests.Session()
    start_dt = date.fromisoformat(start_date)
    end_dt = date.fromisoformat(end_date)
    if start_dt > end_dt:
        raise ValueError("start_date cannot exceed end_date")

    master_info = fetch_and_build_security_master(
        free_nse_dir,
        universe_file=active.universe_file,
        http_session=session,
    )
    already_imported = _existing_imported_dates(db_path)
    nse_index_path = unadjusted_dir / "NIFTY50_NSE.csv"
    index_dates = _existing_dates_in_index(nse_index_path)

    imported_count = 0
    skipped_existing = 0
    skipped_holiday = 0
    missing_dates: list[dict[str, str]] = []
    index_imported = 0
    days_checked = 0

    cursor = start_dt
    while cursor <= end_dt:
        days_checked += 1
        iso = cursor.isoformat()
        cat, is_open, reason = classify_nse_session(cursor)
        if not is_open:
            skipped_holiday += 1
            cursor += timedelta(days=1)
            continue

        if iso in already_imported:
            skipped_existing += 1
        else:
            res = _download_and_ingest_one_bhavcopy(
                cursor,
                free_nse_dir,
                active.universe_file,
                session,
            )
            if res["status"] == "IMPORTED":
                imported_count += 1
            else:
                missing_dates.append({
                    "date": iso,
                    "session_category": cat,
                    "reason": str(res.get("reason", "")),
                    "url": str(res.get("url", "")),
                })
            if sleep_seconds > 0:
                time.sleep(sleep_seconds)

        if cat == "REGULAR" and iso not in index_dates:
            idx_res = import_official_nifty_index(
                unadjusted_dir=unadjusted_dir,
                session_date=cursor,
                download_daily_nse_index=True,
                http_session=session,
            )
            if idx_res.get("status") == "IMPORTED":
                index_imported += 1
                index_dates.add(iso)

        if days_checked % 100 == 0:
            sys.stderr.write(
                f"[backfill] cursor={iso} imported={imported_count} idx={index_imported} missing={len(missing_dates)}\n"
            )
            sys.stderr.flush()

        cursor += timedelta(days=1)

    (report_dir / "backfill_missing_dates.json").write_text(
        json.dumps(missing_dates, indent=2, sort_keys=True), encoding="utf-8"
    )

    sys.stderr.write("[backfill] fetching NSE corporate actions...\n")
    sys.stderr.flush()
    ca_bundle = fetch_nse_corporate_actions(
        free_nse_dir,
        from_date=start_date,
        to_date=end_date,
        http_session=session,
    )
    sys.stderr.write(f"[backfill] exporting unadjusted + strategy series (CA={len(ca_bundle['records'])})...\n")
    sys.stderr.flush()
    coverage_summary = export_official_unadjusted_and_build_strategy_series(
        free_nse_dir=free_nse_dir,
        db_path=db_path,
        master_by_isin=master_info["master_by_isin"],
        ca_records=ca_bundle["records"],
        universe_file=active.universe_file,
        end_date=end_date,
    )

    sys.stderr.write("[backfill] running data_quality validation...\n")
    sys.stderr.flush()

    # Run data quality validation on unadjusted NSE CSVs.
    if nse_index_path.is_file():
        # Create a canonical symbol-named universe CSV matching our exported files for data_quality.
        dq_uni_path = report_dir / "_dq_universe.csv"
        cov_df = pd.read_csv(coverage_summary["coverage_csv"], dtype=str)
        pd.DataFrame({
            "Symbol": cov_df["symbol"],
            "Yahoo Symbol": cov_df["yahoo_symbol"],
        }).to_csv(dq_uni_path, index=False)
        dq_rows = dq_validate(
            universe_file=dq_uni_path,
            history_dir=unadjusted_dir,
            index_file=nse_index_path,
        )
        dq_write_report(
            report_dir / "data_quality_report.csv",
            report_dir / "data_quality_summary.txt",
            dq_rows,
        )

    pb_audit = audit_price_basis_consistency(
        yahoo_history_dir=active.history_dir,
        unadjusted_nse_dir=unadjusted_dir,
        universe_file=active.universe_file,
        free_nse_dir=free_nse_dir,
        corporate_actions_path=Path(ca_bundle["archive_path"]) if ca_bundle.get("archive_path") else None,
    )

    return {
        "status": "SUCCESS",
        "range": {"start_date": start_date, "end_date": end_date},
        "bhavcopy_imported": imported_count,
        "bhavcopy_already_present": skipped_existing,
        "weekends_and_holidays_skipped": skipped_holiday,
        "missing_or_exchange_holiday_dates": len(missing_dates),
        "index_sessions_added": index_imported,
        "security_master_isins": master_info["total_isins"],
        "unmapped_securities": master_info["unmapped_count"],
        "corporate_actions_loaded": len(ca_bundle["records"]),
        "coverage_summary": coverage_summary,
        "price_basis_audit": pb_audit["counts"],
    }
