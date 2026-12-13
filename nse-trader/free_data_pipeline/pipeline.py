"""Official and community-candidate free NSE data pipeline."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd
import requests

from paper_trading.ingest import DataValidationError, load_udiff_bhavcopy
from .registry import Registry


PARSER_VERSION = "nse-udiff-v1"
SPECIAL_SESSIONS = {
    "2022-10-24",
    "2023-11-12",
    "2024-01-20",
    "2024-03-02",
    "2024-11-01",
    "2025-02-01",
    "2025-10-21",
    "2026-11-08",
}
CLOSED_DATES = {"2026-01-15"}


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def bhavcopy_url(session: date) -> str:
    day = session.strftime("%Y%m%d")
    return f"https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{day}_F_0000.csv.zip"


def download_bhavcopy(session: date, destination: str | Path,
                      session_module: requests.Session | None = None) -> dict:
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    url = bhavcopy_url(session)
    path = destination / f"BhavCopy_NSE_CM_0_0_0_{session.strftime('%Y%m%d')}_F_0000.csv.zip"
    session_http = session_module or requests.Session()
    headers = {
        "User-Agent": "Mozilla/5.0 NSE swing-trading research pipeline",
        "Accept": "application/octet-stream,*/*",
        "Referer": "https://www.nseindia.com/",
    }
    try:
        response = session_http.get(url, headers=headers, timeout=60)
    except requests.RequestException as exc:
        return {"status": "PENDING", "reason": f"DOWNLOAD_ERROR:{type(exc).__name__}", "url": url}
    if response.status_code == 404:
        return {"status": "PENDING", "reason": "NOT_YET_PUBLISHED", "url": url}
    if not response.ok:
        return {"status": "PENDING", "reason": f"HTTP_{response.status_code}", "url": url}
    if not response.content:
        return {"status": "PENDING", "reason": "EMPTY_RESPONSE", "url": url}
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_bytes(response.content)
    if path.exists() and sha256_file(path) == sha256_file(temporary):
        temporary.unlink(missing_ok=True)
    else:
        temporary.replace(path)
    return {"status": "DOWNLOADED", "path": str(path), "sha256": sha256_file(path), "url": url}


def load_existing_universe(universe_path: str | Path) -> pd.DataFrame:
    universe = pd.read_csv(universe_path, dtype=str)
    required = {"ISIN Code", "Symbol", "Company Name", "Series"}
    missing = sorted(required - set(universe.columns))
    if missing:
        raise ValueError(f"Universe missing required columns: {', '.join(missing)}")
    frame = universe[["ISIN Code", "Symbol", "Company Name", "Series"]].copy()
    frame.columns = ["isin", "symbol", "company_name", "series"]
    frame["isin"] = frame["isin"].astype(str).str.strip().str.upper()
    frame["symbol"] = frame.symbol.astype(str).str.strip().str.upper()
    frame["series"] = frame.series.astype(str).str.strip().str.upper()
    frame = frame.loc[frame["isin"].str.len().eq(12) & frame["series"].eq("EQ")]
    return frame.drop_duplicates("isin")


def is_special_or_closed(session: str) -> bool:
    return session in SPECIAL_SESSIONS or session in CLOSED_DATES


def ingest_bhavcopy(source: str | Path, data_dir: str | Path,
                    *, trade_date: str | None = None,
                    universe_path: str | Path | None = None,
                    source_url: str | None = None) -> dict:
    source, data_dir = Path(source), Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    archive_dir = data_dir / "archives"
    archive_dir.mkdir(parents=True, exist_ok=True)
    digest = sha256_file(source)
    archived = archive_dir / f"{digest}_{source.name}"
    if archived.exists():
        if sha256_file(archived) != digest:
            raise ValueError("Archived source digest conflict")
    else:
        shutil.copyfile(source, archived)

    if trade_date is None:
        match = re.search(r"(?<!\d)(\d{8})(?!\d)", source.name)
        trade_date = (
            datetime.strptime(match.group(1), "%Y%m%d").date().isoformat()
            if match else None
        )
    if trade_date is None:
        raise ValueError("trade_date is required when filename has no YYYYMMDD")

    parsed = load_udiff_bhavcopy(
        archived,
        expected_session=trade_date,
        supported_series=frozenset({"EQ", "SM"}),
        source_sha256=digest,
        source_filename=archived.name,
    )

    registry = Registry(data_dir / "nse_pipeline.sqlite3")
    existing_universe = (
        load_existing_universe(universe_path)
        if universe_path and Path(universe_path).exists()
        else pd.DataFrame(columns=["isin", "symbol", "company_name", "series"])
    )
    universe_by_isin = {
        row.isin: row for row in existing_universe.itertuples(index=False)
    }
    new_bars = duplicate_bars = 0
    security_count = 0
    invalid_rows = 0
    try:
        registry.record_source({
            "sha256": digest,
            "source_type": "NSE_CM_UDIFF_BHAVCOPY",
            "source_url": source_url or bhavcopy_url(date.fromisoformat(trade_date)),
            "source_filename": source.name,
            "retrieval_time_utc": datetime.now(timezone.utc).isoformat(),
            "trade_date": trade_date,
            "parser_version": PARSER_VERSION,
            "file_status": "IMPORTED",
        })
        for bar in parsed.rows:
            known = universe_by_isin.get(bar.isin)
            segment = "SME" if bar.series == "SM" else "MAIN_BOARD"
            registry.upsert_security({
                "isin": bar.isin,
                "symbol": bar.symbol,
                "company_name": getattr(known, "company_name", "") if known else "",
                "exchange_segment": "NSE",
                "series": bar.series,
                "security_type": "EQUITY",
                "listing_status": "LISTED",
                "suspended": 0,
                "mapping_status": "ISIN_VERIFIED",
                "segment": segment,
                "source": "NSE_CM_UDIFF",
                "effective_date": trade_date,
                "last_update_date": trade_date,
            })
            security_count += 1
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

    report = {
        "status": "SUCCESS",
        "trade_date": trade_date,
        "source_filename": source.name,
        "source_sha256": digest,
        "parser_version": PARSER_VERSION,
        "valid_bars": len(parsed.rows),
        "excluded_series_rows": parsed.excluded_series_rows,
        "new_bars": new_bars,
        "duplicate_bars": duplicate_bars,
        "invalid_rows": invalid_rows,
        "securities_updated": security_count,
    }
    report_dir = data_dir / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path = report_dir / f"ingestion_{trade_date}_{digest[:12]}.json"
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n",
                           encoding="utf-8")
    return report
