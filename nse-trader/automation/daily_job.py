"""Phase 6/6.1 idempotent daily NSE Bhavcopy update, price-basis audit, validation, and scan."""
from __future__ import annotations

import csv
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import sys
import time
from typing import Any

import pandas as pd
import requests

NSE_DIR = Path(__file__).resolve().parents[1]
if str(NSE_DIR) not in sys.path:
    sys.path.insert(0, str(NSE_DIR))

from app.services import AppPaths, default_paths, execute_swing_scan, get_available_scan_dates
from automation.locks import JobLock
from automation.logging_utils import JobRunRecord, write_job_run_log
from backtest.config import DEFAULT_CONFIG as BACKTEST_DEFAULTS
from data_quality import validate as dq_validate, write_report as dq_write_report
from free_data_pipeline.pipeline import (
    CLOSED_DATES,
    SPECIAL_SESSIONS as PIPELINE_SPECIAL_SESSIONS,
    download_bhavcopy,
    ingest_bhavcopy,
    sha256_file,
)
from free_data_pipeline.registry import Registry
from normalize_data import (
    HOLIDAY_EXCLUSIONS,
    SPECIAL_SESSIONS as NORMALIZE_SPECIAL_SESSIONS,
    build_calendar,
    normalize_file,
    run_normalization,
)
from nse_calendar import migrate_legacy_calendar, serialize_calendar
from paper_trading.ingest import load_nifty50_history
from swing_scanner import DEFAULT_SWING_CONFIG
from trade_planning import TradePlanConfig, calculate_position_size, plan_from_swing_result

NSE_UNADJUSTED_BASIS = "NSE_UDIFF_UNADJUSTED"
NSE_INDEX_BASIS = "NSE_OFFICIAL_INDEX_UNADJUSTED"
YAHOO_INDEX_BASIS = "YAHOO_FINANCE_UNAUTHENTICATED"
YAHOO_LEGACY_BASIS = "auto_adjust_requested_unverified"


def classify_nse_session(
    session_date: date,
    *,
    processed_dir: Path | None = None,
) -> tuple[str, bool, str]:
    """Return (session_category, is_trading_day, reason) for a candidate date."""
    iso = session_date.isoformat()
    holiday_dates = set(CLOSED_DATES) | {ts.strftime("%Y-%m-%d") for ts in HOLIDAY_EXCLUSIONS}
    special_dates = set(PIPELINE_SPECIAL_SESSIONS) | set(NORMALIZE_SPECIAL_SESSIONS)

    if processed_dir is not None:
        v1_cal = Path(processed_dir) / "nse_trading_calendar_v1.csv"
        if v1_cal.is_file():
            try:
                cal = pd.read_csv(v1_cal, dtype=str)
                match = cal.loc[cal["trading_date"].astype(str).str.strip() == iso]
                if not match.empty:
                    row = match.iloc[0]
                    status = str(row.get("session_status") or "").strip().upper()
                    stype = str(row.get("session_type") or "REGULAR").strip().upper()
                    if status in {"CLOSED", "CANCELLED"}:
                        return "CLOSED_HOLIDAY", False, f"Calendar status {status}"
                    if stype in {"MUHURAT", "SPECIAL_LIVE", "BUDGET", "EXCEPTIONAL"}:
                        return "SPECIAL_SESSION", True, stype
                    return "REGULAR", True, "Calendar regular session"
            except Exception:
                pass

    if iso in holiday_dates:
        return "CLOSED_HOLIDAY", False, "Documented NSE holiday"
    if iso in special_dates:
        return "SPECIAL_SESSION", True, "Documented NSE special/Muhurat session"
    if session_date.weekday() >= 5:
        return "CLOSED_WEEKEND", False, "Weekend (non-trading day)"
    return "REGULAR", True, "Regular NSE weekday"


def _already_imported_for_date(db_path: Path, session_iso: str) -> dict[str, str] | None:
    if not db_path.is_file():
        return None
    con = sqlite3.connect(db_path)
    try:
        has_table = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_inventory'"
        ).fetchone()
        if not has_table:
            return None
        row = con.execute(
            """
            SELECT sha256, source_url, source_filename, retrieval_time_utc
            FROM source_inventory
            WHERE trade_date=? AND file_status='IMPORTED'
            ORDER BY retrieval_time_utc DESC
            LIMIT 1
            """,
            (session_iso,),
        ).fetchone()
        if not row:
            return None
        return {
            "sha256": str(row[0]),
            "source_url": str(row[1]),
            "source_filename": str(row[2]),
            "retrieval_time_utc": str(row[3]),
        }
    except sqlite3.Error:
        return None
    finally:
        con.close()


def _record_sqlite_ingestion_run(
    db_path: Path,
    *,
    source_sha256: str,
    trade_date: str,
    status: str,
    report: dict[str, Any],
) -> None:
    registry = Registry(db_path)
    try:
        registry.connection.execute(
            """
            INSERT INTO ingestion_runs (
                run_time_utc, source_sha256, trade_date, status,
                new_bars, duplicate_bars, invalid_rows, report_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                datetime.now(timezone.utc).isoformat(),
                source_sha256,
                trade_date,
                status,
                int(report.get("new_bars", 0)),
                int(report.get("duplicate_bars", 0)),
                int(report.get("invalid_rows", 0)),
                json.dumps(report, sort_keys=True, default=str),
            ),
        )
        registry.connection.commit()
    finally:
        registry.close()


def _export_sqlite_bars_to_unadjusted_nse(
    *,
    db_path: Path,
    trade_date: str,
    is_special_session: bool,
    universe_file: Path,
    unadjusted_dir: Path,
    special_bars_csv: Path,
) -> dict[str, int]:
    """Export unadjusted NSE SQLite bars to isolated unadjusted_history/ (never mutating data/history/)."""
    if not db_path.is_file():
        return {"files_updated": 0, "rows_appended": 0, "special_rows_saved": 0}

    allowed_symbols: set[str] = set()
    if universe_file.is_file():
        try:
            uni = pd.read_csv(universe_file, dtype=str)
            if "Symbol" in uni.columns:
                allowed_symbols = {
                    str(s).strip().upper()
                    for s in uni["Symbol"].dropna()
                    if str(s).strip()
                }
        except Exception:
            allowed_symbols = set()

    con = sqlite3.connect(db_path)
    try:
        rows = con.execute(
            """
            SELECT symbol, trade_date, open, high, low, close, volume, source_sha256, source_filename, adjusted
            FROM daily_bars
            WHERE trade_date = ?
            ORDER BY symbol
            """,
            (trade_date,),
        ).fetchall()
    finally:
        con.close()

    if not rows:
        return {"files_updated": 0, "rows_appended": 0, "special_rows_saved": 0}

    if is_special_session:
        special_bars_csv.parent.mkdir(parents=True, exist_ok=True)
        existing_keys: set[tuple[str, str]] = set()
        if special_bars_csv.is_file():
            existing_sp = pd.read_csv(special_bars_csv, dtype=str)
            existing_keys = set(
                zip(existing_sp["Symbol"].astype(str), existing_sp["Date"].astype(str))
            )
        new_sp = [
            {
                "Symbol": str(sym).upper(),
                "Date": str(dt),
                "Open": float(o),
                "High": float(h),
                "Low": float(l),
                "Close": float(c),
                "Volume": int(v),
                "price_basis": NSE_UNADJUSTED_BASIS,
                "source_sha256": str(sha),
                "source_filename": str(fname),
            }
            for sym, dt, o, h, l, c, v, sha, fname, adj in rows
            if int(adj) == 0 and (str(sym).upper(), str(dt)) not in existing_keys
        ]
        if new_sp:
            df_new = pd.DataFrame(new_sp)
            if special_bars_csv.is_file():
                df_old = pd.read_csv(special_bars_csv)
                df_all = pd.concat([df_old, df_new], ignore_index=True)
            else:
                df_all = df_new
            df_all.to_csv(special_bars_csv, index=False)
        return {"files_updated": 0, "rows_appended": 0, "special_rows_saved": len(new_sp)}

    unadjusted_dir.mkdir(parents=True, exist_ok=True)
    files_updated = 0
    rows_appended = 0
    for sym, dt, o, h, l, c, v, sha, fname, adj in rows:
        if int(adj) != 0:
            # Never silently mix adjusted rows into the unadjusted NSE store.
            continue
        sym_up = str(sym).strip().upper()
        if allowed_symbols and sym_up not in allowed_symbols:
            continue
        csv_path = unadjusted_dir / f"{sym_up}.NS.csv"
        new_row = {
            "Date": str(dt),
            "Open": float(o),
            "High": float(h),
            "Low": float(l),
            "Close": float(c),
            "Volume": int(v),
            "price_basis": NSE_UNADJUSTED_BASIS,
            "source_sha256": str(sha),
            "source_filename": str(fname),
        }
        if csv_path.is_file():
            existing = pd.read_csv(csv_path)
            if "Date" in existing.columns and str(dt) in set(existing["Date"].astype(str).str[:10]):
                continue
            updated = pd.concat([existing, pd.DataFrame([new_row])], ignore_index=True)
            updated["__sort"] = pd.to_datetime(updated["Date"], errors="coerce")
            updated = updated.sort_values("__sort").drop(columns=["__sort"])
            tmp = csv_path.with_suffix(".csv.tmp")
            updated.to_csv(tmp, index=False)
            tmp.replace(csv_path)
        else:
            tmp = csv_path.with_suffix(".csv.tmp")
            pd.DataFrame([new_row]).to_csv(tmp, index=False)
            tmp.replace(csv_path)
        files_updated += 1
        rows_appended += 1

    return {
        "files_updated": files_updated,
        "rows_appended": rows_appended,
        "special_rows_saved": 0,
    }


def _nse_daily_index_url(session_date: date) -> str:
    return (
        "https://nsearchives.nseindia.com/content/indices/"
        f"ind_close_all_{session_date.strftime('%d%m%Y')}.csv"
    )


def import_official_nifty_index(
    *,
    unadjusted_dir: Path,
    official_index_csv: str | Path | None = None,
    session_date: date | None = None,
    download_daily_nse_index: bool = False,
    http_session: requests.Session | None = None,
) -> dict[str, Any]:
    """Import official NSE NIFTY 50 history or daily index close without Yahoo fallback."""
    target_path = unadjusted_dir / "NIFTY50_NSE.csv"
    unadjusted_dir.mkdir(parents=True, exist_ok=True)
    new_rows: list[dict[str, Any]] = []
    source_desc = ""
    source_sha = ""

    if official_index_csv is not None:
        src = Path(official_index_csv)
        bars = load_nifty50_history(src)
        source_sha = sha256_file(src)
        source_desc = f"NSE_HISTORICAL_INDEX_CSV:{src.name}"
        for bar in bars:
            new_rows.append({
                "Date": bar.session_date,
                "Open": float(bar.open),
                "High": float(bar.high),
                "Low": float(bar.low),
                "Close": float(bar.close),
                "Volume": int(bar.shares_traded),
                "price_basis": NSE_INDEX_BASIS,
                "source_type": "NSE_OFFICIAL_HISTORICAL_INDEX",
                "source_sha256": source_sha,
            })
    elif download_daily_nse_index and session_date is not None:
        url = _nse_daily_index_url(session_date)
        session = http_session or requests.Session()
        headers = {
            "User-Agent": "Mozilla/5.0 NSE index research pipeline",
            "Accept": "text/csv,*/*",
            "Referer": "https://www.nseindia.com/",
        }
        try:
            resp = session.get(url, headers=headers, timeout=30)
        except requests.RequestException as exc:
            return {"status": "UNAVAILABLE", "reason": f"INDEX_DOWNLOAD_ERROR:{type(exc).__name__}", "path": str(target_path)}
        if not resp.ok or not resp.content:
            return {"status": "UNAVAILABLE", "reason": f"HTTP_{resp.status_code}", "path": str(target_path)}
        source_sha = hashlib.sha256(resp.content).hexdigest()
        source_desc = url
        text = resp.content.decode("utf-8-sig", errors="replace")
        reader = csv.DictReader(io.StringIO(text))
        for row in reader:
            name = str(row.get("Index Name") or "").strip().upper()
            if name != "NIFTY 50":
                continue
            raw_dt = str(row.get("Index Date") or "").strip()
            parsed_dt = None
            for fmt in ("%d-%m-%Y", "%d-%b-%Y", "%Y-%m-%d"):
                try:
                    parsed_dt = datetime.strptime(raw_dt, fmt).date().isoformat()
                    break
                except ValueError:
                    continue
            if parsed_dt != session_date.isoformat():
                continue
            def _num(val: Any, default: float | None = None) -> float | None:
                raw = str(val or "").replace(",", "").strip()
                if not raw or raw in {"-", "NA", "N/A", "null"}:
                    return default
                try:
                    return float(raw)
                except ValueError:
                    return default

            o_val = _num(row.get("Open Index Value"))
            h_val = _num(row.get("High Index Value"))
            l_val = _num(row.get("Low Index Value"))
            c_val = _num(row.get("Closing Index Value"))
            if None in (o_val, h_val, l_val, c_val):
                continue
            v_val = _num(row.get("Volume"), 0.0) or 0.0
            new_rows.append({
                "Date": parsed_dt,
                "Open": o_val,
                "High": h_val,
                "Low": l_val,
                "Close": c_val,
                "Volume": int(v_val),
                "price_basis": NSE_INDEX_BASIS,
                "source_type": "NSE_OFFICIAL_DAILY_INDEX_CLOSE",
                "source_sha256": source_sha,
            })
        if not new_rows:
            return {"status": "UNAVAILABLE", "reason": "NIFTY_50_ROW_NOT_FOUND_IN_INDEX_CSV", "path": str(target_path)}
    else:
        return {
            "status": "SKIPPED" if target_path.is_file() else "UNAVAILABLE",
            "reason": "Using existing NIFTY50_NSE.csv" if target_path.is_file() else "No official NSE index input supplied",
            "path": str(target_path),
        }

    existing = pd.read_csv(target_path) if target_path.is_file() else pd.DataFrame()
    incoming = pd.DataFrame(new_rows)
    if existing.empty:
        merged = incoming
    else:
        existing_dates = set(existing["Date"].astype(str).str[:10])
        to_add = incoming.loc[~incoming["Date"].astype(str).str[:10].isin(existing_dates)]
        merged = pd.concat([existing, to_add], ignore_index=True) if not to_add.empty else existing
    merged["__sort"] = pd.to_datetime(merged["Date"], errors="coerce")
    merged = merged.sort_values("__sort").drop(columns=["__sort"]).reset_index(drop=True)
    tmp = target_path.with_suffix(".csv.tmp")
    merged.to_csv(tmp, index=False)
    tmp.replace(target_path)
    return {
        "status": "IMPORTED",
        "path": str(target_path),
        "rows_total": int(len(merged)),
        "source": source_desc,
        "source_sha256": source_sha,
        "price_basis": NSE_INDEX_BASIS,
    }


def _fetch_yahoo_index_fallback(fallback_dir: Path, trade_date: str) -> tuple[bool, str, Path]:
    """Optional unauthenticated Yahoo ^NSEI fetch stored isolated from official NSE index data."""
    fallback_path = fallback_dir / "NIFTY50_YAHOO.csv"
    try:
        import yfinance as yf
    except Exception:
        return False, "yfinance unavailable", fallback_path

    fallback_dir.mkdir(parents=True, exist_ok=True)
    existing = pd.read_csv(fallback_path) if fallback_path.is_file() else pd.DataFrame()
    try:
        start_dt = (date.fromisoformat(trade_date) - timedelta(days=14)).isoformat()
        end_dt = (date.fromisoformat(trade_date) + timedelta(days=1)).isoformat()
        df = yf.download("^NSEI", start=start_dt, end=end_dt, interval="1d", auto_adjust=True, progress=False)
        if df is None or df.empty:
            return False, "Yahoo ^NSEI download returned empty", fallback_path
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        df = df.reset_index()
        df["Date"] = pd.to_datetime(df["Date"]).dt.strftime("%Y-%m-%d")
        df = df.loc[df["Date"] <= trade_date, ["Date", "Open", "High", "Low", "Close", "Volume"]].copy()
        df["price_basis"] = YAHOO_INDEX_BASIS
        df["source_type"] = "YAHOO_FINANCE_UNAUTHENTICATED"
        existing_dates = set(existing["Date"].astype(str).str[:10]) if not existing.empty else set()
        new_rows = df.loc[~df["Date"].isin(existing_dates)]
        if new_rows.empty:
            return False, "No new Yahoo ^NSEI row returned", fallback_path
        merged = pd.concat([existing, new_rows], ignore_index=True)
        merged["__sort"] = pd.to_datetime(merged["Date"], errors="coerce")
        merged = merged.sort_values("__sort").drop(columns=["__sort"])
        tmp = fallback_path.with_suffix(".csv.tmp")
        merged.to_csv(tmp, index=False)
        tmp.replace(fallback_path)
        return True, f"Saved {len(new_rows)} Yahoo ^NSEI row(s) to isolated fallback", fallback_path
    except Exception as exc:
        return False, f"Yahoo index fallback failed: {exc}", fallback_path


def _normalize_nse_unadjusted_series(
    *,
    unadjusted_dir: Path,
    universe_file: Path,
    index_path: Path,
    processed_nse_dir: Path,
    nse_report_dir: Path,
) -> tuple[pd.DataFrame, list[str]]:
    """Normalize pure unadjusted NSE CSVs with explicit NSE_UDIFF_UNADJUSTED basis tag."""
    processed_nse_dir.mkdir(parents=True, exist_ok=True)
    nse_report_dir.mkdir(parents=True, exist_ok=True)

    if not index_path.is_file():
        return pd.DataFrame(), [f"Official NSE index file unavailable: {index_path.name}"]

    calendar = build_calendar(index_path)
    calendar.to_csv(processed_nse_dir / "nse_trading_calendar.csv", index=False)
    versioned = migrate_legacy_calendar(calendar)
    (processed_nse_dir / "nse_trading_calendar_v1.csv").write_text(
        serialize_calendar(versioned), encoding="utf-8"
    )
    cal_dates = set(pd.to_datetime(calendar.Date))
    special_dates = {pd.Timestamp(d): info[0] for d, info in NORMALIZE_SPECIAL_SESSIONS.items()}

    universe = pd.read_csv(universe_file) if universe_file.is_file() else pd.DataFrame(columns=["Yahoo Symbol"])
    symbols = set(universe["Yahoo Symbol"].dropna().astype(str)) if "Yahoo Symbol" in universe.columns else set()
    files = {
        p.stem: p
        for p in unadjusted_dir.glob("*.csv")
        if p.name.upper() not in {"NIFTY50_NSE.CSV", "NIFTY50.CSV"}
    }
    files["NIFTY50"] = index_path

    reports: list[dict[str, Any]] = []
    errors: list[str] = []
    for symbol, path in sorted(files.items()):
        try:
            raw_check = pd.read_csv(path, dtype=str)
            if "price_basis" in raw_check.columns:
                bases = {str(v).strip() for v in raw_check["price_basis"].dropna() if str(v).strip()}
                if len(bases) > 1 or (bases and not bases.issubset({NSE_UNADJUSTED_BASIS, NSE_INDEX_BASIS})):
                    raise ValueError(f"MIXED_OR_INVALID_PRICE_BASIS:{','.join(sorted(bases))}")
            normalized, _ = normalize_file(path, cal_dates, special_dates)
            basis_label = NSE_INDEX_BASIS if symbol == "NIFTY50" else NSE_UNADJUSTED_BASIS
            normalized["price_adjustment_status"] = basis_label
            normalized.to_csv(processed_nse_dir / f"{symbol}.csv", index=False)
            valid_mask = normalized.valid_price_observation.astype(bool)
            reports.append({
                "symbol": symbol,
                "source_file": path.name,
                "in_universe": symbol == "NIFTY50" or symbol in symbols,
                "normalized_rows": len(normalized),
                "valid_price_observations": int(valid_mask.sum()),
                "invalid_rows": int((~valid_mask).sum()),
                "eligible_for_signals": bool(valid_mask.sum() >= 252),
                "adjustment_status": basis_label,
            })
        except Exception as exc:
            errors.append(f"{path.name}: {exc}")
            reports.append({
                "symbol": symbol,
                "source_file": path.name,
                "in_universe": symbol in symbols,
                "normalized_rows": 0,
                "valid_price_observations": 0,
                "invalid_rows": 1,
                "eligible_for_signals": False,
                "adjustment_status": "BLOCKED_BASIS_OR_FORMAT_ERROR",
            })

    rep_df = pd.DataFrame(reports)
    rep_df.to_csv(nse_report_dir / "normalized_data_validation.csv", index=False)
    return rep_df, errors


def audit_price_basis_consistency(
    *,
    yahoo_history_dir: Path,
    unadjusted_nse_dir: Path,
    universe_file: Path,
    free_nse_dir: Path,
    corporate_actions_path: Path | None = None,
) -> dict[str, Any]:
    """Identify securities where corporate-action continuity cannot be verified between Yahoo and NSE."""
    report_dir = free_nse_dir / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    has_verified_ca = bool(corporate_actions_path and corporate_actions_path.is_file())

    symbols: list[str] = []
    if universe_file.is_file():
        uni = pd.read_csv(universe_file, dtype=str)
        if "Yahoo Symbol" in uni.columns:
            symbols = sorted({str(s).strip().upper() for s in uni["Yahoo Symbol"].dropna() if str(s).strip()})
    if not symbols and unadjusted_nse_dir.is_dir():
        symbols = sorted(
            p.stem
            for p in unadjusted_nse_dir.glob("*.csv")
            if p.name.upper() not in {"NIFTY50_NSE.CSV", "NIFTY50.CSV"}
        )

    audit_rows: list[dict[str, Any]] = []
    counts = {
        "PURE_NSE_UNADJUSTED_ELIGIBLE": 0,
        "INSUFFICIENT_OFFICIAL_NSE_HISTORY": 0,
        "OVERLAP_PRICE_MISMATCH": 0,
        "NO_OFFICIAL_NSE_DATA": 0,
    }

    for sym in symbols:
        nse_path = unadjusted_nse_dir / f"{sym}.csv"
        yahoo_path = yahoo_history_dir / f"{sym}.csv"
        if not nse_path.is_file():
            counts["NO_OFFICIAL_NSE_DATA"] += 1
            audit_rows.append({
                "symbol": sym,
                "yahoo_last_date": "",
                "nse_sessions": 0,
                "nse_first_date": "",
                "nse_last_date": "",
                "overlap_dates_checked": 0,
                "overlap_max_abs_diff": None,
                "corporate_action_coverage": "UNVERIFIED" if not has_verified_ca else "LOGGED",
                "price_basis_status": "NO_OFFICIAL_NSE_DATA",
                "details": "No official unadjusted NSE Bhavcopy rows imported yet.",
            })
            continue

        nse_df = pd.read_csv(nse_path)
        nse_df["__dt"] = nse_df["Date"].astype(str).str[:10]
        nse_sessions = int(len(nse_df))
        nse_first = str(nse_df["__dt"].min()) if nse_sessions else ""
        nse_last = str(nse_df["__dt"].max()) if nse_sessions else ""

        overlap_checked = 0
        max_diff: float | None = None
        yahoo_last = ""
        if yahoo_path.is_file():
            try:
                y_df = pd.read_csv(yahoo_path)
                if not y_df.empty and "Date" in y_df.columns and "Close" in y_df.columns:
                    y_df["__dt"] = y_df["Date"].astype(str).str[:10]
                    yahoo_last = str(y_df["__dt"].max())
                    merged = nse_df.merge(y_df[["__dt", "Close"]], on="__dt", suffixes=("_nse", "_yahoo"))
                    overlap_checked = int(len(merged))
                    if overlap_checked > 0:
                        diffs = (
                            pd.to_numeric(merged["Close_nse"], errors="coerce")
                            - pd.to_numeric(merged["Close_yahoo"], errors="coerce")
                        ).abs()
                        if diffs.notna().any():
                            max_diff = float(diffs.max())
            except Exception:
                pass

        if nse_sessions >= 252:
            status = "PURE_NSE_UNADJUSTED_ELIGIBLE"
            detail = (
                "Pure official NSE unadjusted series has >=252 sessions"
                + (f"; Yahoo auto_adjust comparison max diff {max_diff:.4f} (kept separate)." if max_diff is not None else ".")
                if has_verified_ca
                else "Pure official NSE series >=252 sessions; corporate-action ledger unverified."
            )
        elif max_diff is not None and max_diff > 0.05:
            status = "OVERLAP_PRICE_MISMATCH"
            detail = (
                f"Official unadjusted NSE Close differs from Yahoo auto_adjust=True Close by up to "
                f"{max_diff:.4f} on {overlap_checked} overlap session(s); mixing prohibited."
            )
        else:
            status = "INSUFFICIENT_OFFICIAL_NSE_HISTORY"
            detail = (
                f"Only {nse_sessions} official unadjusted NSE session(s); Yahoo history ({yahoo_last or 'none'}) "
                "cannot be stitched because historical Yahoo auto_adjust factors are unverified."
            )
        counts[status] = counts.get(status, 0) + 1
        audit_rows.append({
            "symbol": sym,
            "yahoo_last_date": yahoo_last,
            "nse_sessions": nse_sessions,
            "nse_first_date": nse_first,
            "nse_last_date": nse_last,
            "overlap_dates_checked": overlap_checked,
            "overlap_max_abs_diff": max_diff,
            "corporate_action_coverage": "VERIFIED_REGISTRY_PRESENT" if has_verified_ca else "UNVERIFIED",
            "price_basis_status": status,
            "details": detail,
        })

    audit_csv = report_dir / "price_basis_audit.csv"
    pd.DataFrame(audit_rows).to_csv(audit_csv, index=False)
    summary = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "policy": "SEPARATE_YAHOO_AND_NSE_UNADJUSTED_SERIES_NO_SILENT_MIXING",
        "total_symbols": len(audit_rows),
        "counts": counts,
        "audit_csv": str(audit_csv),
    }
    (report_dir / "price_basis_summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8"
    )
    return summary


def _write_pending_update(free_nse_dir: Path, payload: dict[str, Any]) -> None:
    path = free_nse_dir / "pending_updates.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True, default=str), encoding="utf-8")
    tmp.replace(path)


def _clear_pending_update(free_nse_dir: Path, session_iso: str) -> None:
    path = free_nse_dir / "pending_updates.json"
    if not path.is_file():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("trading_date") == session_iso:
            path.unlink(missing_ok=True)
    except Exception:
        pass


def _attach_trade_plan_previews(scan_report: dict[str, Any]) -> list[dict[str, Any]]:
    """Use trade_planning.py to build read-only research previews for matched stocks."""
    previews: list[dict[str, Any]] = []
    plan_cfg = TradePlanConfig()
    for bucket_key in ("breakout_results", "pullback_results"):
        for item in scan_report.get(bucket_key, []):
            if item.get("atr") is None or item.get("current_close") is None:
                continue
            try:
                base = plan_from_swing_result(item, config=plan_cfg)
                sized = calculate_position_size(
                    base,
                    capital=BACKTEST_DEFAULTS.starting_capital,
                    risk_per_trade=BACKTEST_DEFAULTS.risk_per_trade,
                    cash=BACKTEST_DEFAULTS.starting_capital,
                    backtest_config=BACKTEST_DEFAULTS,
                )
                previews.append({
                    "symbol": sized.symbol,
                    "strategy": sized.strategy,
                    "entry_reference": sized.entry_reference,
                    "stop_price": sized.stop_price,
                    "target_price": sized.target_price,
                    "quantity": sized.quantity,
                    "estimated_risk": sized.estimated_risk,
                    "reason": sized.reason,
                })
            except Exception:
                continue
    return previews


def _latest_regular_session_from_dir(processed_dir: Path, max_date: str | None = None) -> str:
    nifty_path = processed_dir / "NIFTY50.csv"
    if nifty_path.is_file():
        try:
            df = pd.read_csv(nifty_path)
            dates = sorted(
                {str(d)[:10] for d in df["Date"].dropna()},
                reverse=True,
            )
            for dt_str in dates:
                if max_date and dt_str > max_date:
                    continue
                cat, is_open, _ = classify_nse_session(
                    date.fromisoformat(dt_str), processed_dir=processed_dir
                )
                if is_open and cat == "REGULAR":
                    return dt_str
        except Exception:
            pass
    return ""


def _resolve_scan_target(
    paths: AppPaths,
    *,
    requested_date: str,
    scan_basis: str = "auto",
) -> tuple[AppPaths, str, str, str]:
    """Select homogeneous scan directory without ever mixing Yahoo and NSE price bases."""
    free_nse_dir = paths.data_dir / "free_nse"
    processed_nse_dir = free_nse_dir / "processed_nse"
    nse_report_dir = free_nse_dir / "reports"
    nse_val_csv = nse_report_dir / "normalized_data_validation.csv"
    nse_cov_csv = nse_report_dir / "security_coverage_report.csv"

    nse_eligible = 0
    if nse_val_csv.is_file():
        try:
            val = pd.read_csv(nse_val_csv)
            if not val.empty and "eligible_for_signals" in val.columns:
                mask = (val["symbol"].astype(str) != "NIFTY50") & (
                    val["eligible_for_signals"].astype(str).str.lower().isin({"true", "1"})
                )
                nse_eligible = int(mask.sum())
        except Exception:
            nse_eligible = 0

    nse_cutoff = _latest_regular_session_from_dir(processed_nse_dir, max_date=requested_date)
    yahoo_cutoff = _latest_regular_session_from_dir(paths.processed_dir, max_date=requested_date)
    nse_is_newer = bool(nse_cutoff and (not yahoo_cutoff or nse_cutoff > yahoo_cutoff))

    if scan_basis == "nse-unadjusted" or (
        scan_basis == "auto" and (nse_eligible > 0 or nse_cov_csv.is_file() or nse_is_newer)
    ):
        scan_paths = default_paths(
            nse_dir=paths.nse_dir,
            fundamental_db=paths.fundamental_db,
            journal_db=paths.journal_db,
            processed_dir=processed_nse_dir,
            history_dir=free_nse_dir / "unadjusted_history",
            universe_file=paths.universe_file,
            reports_dir=paths.reports_dir,
            scanner_cache_path=paths.scanner_cache_path,
        )
        note = (
            ""
            if nse_eligible > 0
            else "Official NSE data active; stocks with <252 valid sessions remain blocked (no stale Yahoo fallback)."
        )
        return scan_paths, nse_cutoff, NSE_UNADJUSTED_BASIS, note

    # Only reachable when no official NSE backfill/eligible store is active (or yahoo-legacy explicitly chosen).
    if scan_basis == "auto" and processed_nse_dir.is_dir() and (processed_nse_dir / "NIFTY50.csv").is_file():
        note = (
            "Pure NSE unadjusted series currently has 0 symbols with >=252 sessions; "
            "scanned immutable legacy Yahoo baseline separately (no mixed rows)."
        )
    else:
        note = "Scanned immutable legacy Yahoo baseline (auto_adjust_requested_unverified)."
    return paths, yahoo_cutoff, YAHOO_LEGACY_BASIS, note


def run_daily_workflow(
    paths: AppPaths | None = None,
    *,
    session_date: str | None = None,
    bhavcopy_path: str | Path | None = None,
    official_index_csv: str | Path | None = None,
    download_nse_index: bool = False,
    allow_stale_scan: bool = False,
    allow_yfinance_index: bool = False,
    scan_basis: str = "auto",
    max_retries: int = 1,
    retry_delay_seconds: float = 0.0,
    http_session: requests.Session | None = None,
    force_redownload: bool = False,
    run_scan: bool = True,
) -> dict[str, Any]:
    """Execute daily NSE Bhavcopy update, price-basis audit, validation, and scan."""
    active = paths or default_paths()
    free_nse_dir = active.data_dir / "free_nse"
    unadjusted_dir = free_nse_dir / "unadjusted_history"
    processed_nse_dir = free_nse_dir / "processed_nse"
    nse_report_dir = free_nse_dir / "reports"
    log_dir = free_nse_dir / "logs"
    lock_dir = free_nse_dir / "locks"
    pipeline_db = active.journal_db

    target_date = date.fromisoformat(session_date) if session_date else date.today()
    session_iso = target_date.isoformat()

    with JobLock(lock_dir, "daily_pipeline"):
        data_run = JobRunRecord(
            job_name="daily_pipeline",
            data_source="NSE_CM_UDIFF_BHAVCOPY",
            trading_date=session_iso,
        )
        session_cat, is_open, cat_reason = classify_nse_session(
            target_date, processed_dir=active.processed_dir
        )
        if not is_open:
            logged = data_run.finish(
                "SKIPPED_HOLIDAY",
                details={"session_category": session_cat, "reason": cat_reason},
            )
            write_job_run_log(log_dir, logged)
            return {
                "status": "SKIPPED_HOLIDAY",
                "trading_date": session_iso,
                "session_category": session_cat,
                "reason": cat_reason,
                "scan_executed": False,
                "job_record": logged,
            }

        try:
            existing_import = (
                None
                if (force_redownload or bhavcopy_path)
                else _already_imported_for_date(pipeline_db, session_iso)
            )
            source_url = ""
            ingest_report: dict[str, Any]
            files_processed = 0

            if existing_import is not None:
                ingest_report = {
                    "status": "ALREADY_IMPORTED",
                    "trade_date": session_iso,
                    "source_filename": existing_import["source_filename"],
                    "source_sha256": existing_import["sha256"],
                    "new_bars": 0,
                    "duplicate_bars": 0,
                    "invalid_rows": 0,
                    "securities_updated": 0,
                }
                source_url = existing_import["source_url"]
            else:
                local_file: Path | None = Path(bhavcopy_path) if bhavcopy_path else None
                if local_file is None:
                    dl_result: dict[str, Any] = {"status": "PENDING", "reason": "NOT_ATTEMPTED"}
                    attempts = max(1, int(max_retries))
                    for attempt in range(attempts):
                        dl_result = download_bhavcopy(
                            target_date,
                            free_nse_dir / "downloads",
                            session_module=http_session,
                        )
                        if dl_result.get("status") == "DOWNLOADED":
                            break
                        if attempt + 1 < attempts and retry_delay_seconds > 0:
                            time.sleep(retry_delay_seconds)

                    if dl_result.get("status") != "DOWNLOADED":
                        pending_payload = {
                            "status": "PENDING",
                            "trading_date": session_iso,
                            "reason": dl_result.get("reason", "UNAVAILABLE"),
                            "source_url": dl_result.get("url", ""),
                            "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
                        }
                        _write_pending_update(free_nse_dir, pending_payload)
                        logged = data_run.finish(
                            "PENDING",
                            error_details=str(dl_result.get("reason", "NOT_YET_PUBLISHED")),
                            details=pending_payload,
                        )
                        write_job_run_log(log_dir, logged)

                        stale_scan_result = None
                        if run_scan and allow_stale_scan:
                            stale_scan_result = _execute_daily_scan_with_log(
                                active,
                                log_dir=log_dir,
                                requested_date=session_iso,
                                scan_basis=scan_basis,
                                stale_warning=(
                                    f"STALE_DATA_WARNING: Bhavcopy for {session_iso} unavailable "
                                    f"({dl_result.get('reason')}); scanned latest completed regular session."
                                ),
                            )
                        return {
                            "status": "PENDING",
                            "trading_date": session_iso,
                            "reason": dl_result.get("reason", "NOT_YET_PUBLISHED"),
                            "scan_executed": stale_scan_result is not None,
                            "scan_result": stale_scan_result,
                            "job_record": logged,
                        }

                    local_file = Path(dl_result["path"])
                    source_url = str(dl_result.get("url", ""))

                ingest_report = ingest_bhavcopy(
                    local_file,
                    free_nse_dir,
                    trade_date=session_iso,
                    universe_path=active.universe_file,
                    source_url=source_url or None,
                )
                files_processed = 1
                _record_sqlite_ingestion_run(
                    pipeline_db,
                    source_sha256=ingest_report["source_sha256"],
                    trade_date=session_iso,
                    status="SUCCESS",
                    report=ingest_report,
                )
                _clear_pending_update(free_nse_dir, session_iso)

            export_stats = _export_sqlite_bars_to_unadjusted_nse(
                db_path=pipeline_db,
                trade_date=session_iso,
                is_special_session=(session_cat == "SPECIAL_SESSION"),
                universe_file=active.universe_file,
                unadjusted_dir=unadjusted_dir,
                special_bars_csv=free_nse_dir / "special_session_bars.csv",
            )

            index_result = import_official_nifty_index(
                unadjusted_dir=unadjusted_dir,
                official_index_csv=official_index_csv,
                session_date=target_date if session_cat == "REGULAR" else None,
                download_daily_nse_index=(download_nse_index and session_cat == "REGULAR"),
                http_session=http_session,
            )

            yahoo_fallback_note = ""
            if allow_yfinance_index and session_cat == "REGULAR":
                _, yahoo_fallback_note, _ = _fetch_yahoo_index_fallback(
                    free_nse_dir / "yahoo_index_fallback",
                    session_iso,
                )

            nse_index_path = unadjusted_dir / "NIFTY50_NSE.csv"
            norm_df, norm_errors = _normalize_nse_unadjusted_series(
                unadjusted_dir=unadjusted_dir,
                universe_file=active.universe_file,
                index_path=nse_index_path,
                processed_nse_dir=processed_nse_dir,
                nse_report_dir=nse_report_dir,
            )

            dq_rows: list[dict[str, Any]] = []
            if nse_index_path.is_file() and active.universe_file.is_file():
                dq_rows = dq_validate(
                    universe_file=active.universe_file,
                    history_dir=unadjusted_dir,
                    index_file=nse_index_path,
                )
                dq_write_report(
                    nse_report_dir / "data_quality_report.csv",
                    nse_report_dir / "data_quality_summary.txt",
                    dq_rows,
                )

            basis_audit = audit_price_basis_consistency(
                yahoo_history_dir=active.history_dir,
                unadjusted_nse_dir=unadjusted_dir,
                universe_file=active.universe_file,
                free_nse_dir=free_nse_dir,
                corporate_actions_path=free_nse_dir / "corporate_actions.jsonl",
            )

            source_hashes = {
                str(ingest_report.get("source_filename", "bhavcopy")): str(
                    ingest_report.get("source_sha256", "")
                )
            }
            if index_result.get("source_sha256"):
                source_hashes["official_nifty_index"] = str(index_result["source_sha256"])

            data_logged = data_run.finish(
                "SUCCESS",
                files_processed=files_processed,
                securities_processed=int(ingest_report.get("valid_bars", 0)),
                success_count=int(ingest_report.get("valid_bars", 0)),
                failure_count=int(ingest_report.get("invalid_rows", 0)) + len(norm_errors),
                source_hashes=source_hashes,
                details={
                    "session_category": session_cat,
                    "price_basis": NSE_UNADJUSTED_BASIS,
                    "source_url": source_url,
                    "ingest_status": ingest_report.get("status"),
                    "new_bars": ingest_report.get("new_bars", 0),
                    "duplicate_bars": ingest_report.get("duplicate_bars", 0),
                    "unadjusted_export": export_stats,
                    "official_index_status": index_result,
                    "yahoo_fallback_note": yahoo_fallback_note,
                    "normalized_nse_symbols": int(len(norm_df)),
                    "normalization_errors": norm_errors,
                    "data_quality_issue_rows": int(len(dq_rows)),
                    "price_basis_audit_counts": basis_audit["counts"],
                },
            )
            write_job_run_log(log_dir, data_logged)

            scan_result = None
            if run_scan:
                scan_result = _execute_daily_scan_with_log(
                    active,
                    log_dir=log_dir,
                    requested_date=session_iso,
                    scan_basis=scan_basis,
                    source_hashes=source_hashes,
                )

            return {
                "status": "SUCCESS",
                "trading_date": session_iso,
                "session_category": session_cat,
                "price_basis": NSE_UNADJUSTED_BASIS,
                "ingest_report": ingest_report,
                "unadjusted_export": export_stats,
                "official_index_result": index_result,
                "price_basis_audit": basis_audit,
                "scan_executed": scan_result is not None,
                "scan_result": scan_result,
                "job_record": data_logged,
            }
        except Exception as exc:
            failed = data_run.finish(
                "FAILED",
                error_details=f"{type(exc).__name__}: {exc}",
            )
            write_job_run_log(log_dir, failed)
            return {
                "status": "FAILED",
                "trading_date": session_iso,
                "error": str(exc),
                "scan_executed": False,
                "job_record": failed,
            }


def _execute_daily_scan_with_log(
    paths: AppPaths,
    *,
    log_dir: Path,
    requested_date: str,
    scan_basis: str = "auto",
    source_hashes: dict[str, str] | None = None,
    stale_warning: str = "",
) -> dict[str, Any]:
    scan_paths, cutoff, selected_basis, basis_note = _resolve_scan_target(
        paths,
        requested_date=requested_date,
        scan_basis=scan_basis,
    )
    scan_run = JobRunRecord(
        job_name="daily_scan",
        data_source=f"{scan_paths.processed_dir} ({selected_basis})",
        trading_date=cutoff or requested_date,
    )
    if not cutoff:
        failed = scan_run.finish(
            "FAILED",
            error_details="No completed regular NSE session available in selected processed history",
        )
        write_job_run_log(log_dir, failed)
        return {"status": "FAILED", "error": failed["error_details"], "job_record": failed}

    try:
        tech_report = execute_swing_scan(
            scan_paths,
            scan_mode="technical-development",
            cutoff=cutoff,
            config=DEFAULT_SWING_CONFIG,
            save_cache=False,
        )
        qual_report = None
        if scan_paths.fundamental_db.is_file():
            qual_results = []
            for item in tech_report.get("all_results", []):
                copied = dict(item)
                copied["scan_mode"] = "fundamental-qualified"
                if copied.get("fundamental_status") != "QUALIFIED":
                    copied["breakout_match"] = False
                    copied["pullback_match"] = False
                qual_results.append(copied)
            qual_report = {
                "breakout_matches": sum(bool(r.get("breakout_match")) for r in qual_results),
                "pullback_matches": sum(bool(r.get("pullback_match")) for r in qual_results),
                "symbols_evaluated": tech_report["symbols_evaluated"],
                "symbols_blocked": tech_report["symbols_blocked"],
            }

        manifest_hash = hashlib.sha256(
            json.dumps(
                {
                    "cutoff": cutoff,
                    "price_basis": selected_basis,
                    "source_hashes": source_hashes or {},
                    "config": asdict(DEFAULT_SWING_CONFIG),
                },
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()

        tech_report["price_basis"] = selected_basis
        tech_report["price_basis_note"] = basis_note
        tech_report["source_data_manifest_hash"] = manifest_hash
        tech_report["config_profile"] = asdict(DEFAULT_SWING_CONFIG)
        tech_report["stale_data_warning"] = stale_warning
        tech_report["trade_plan_previews"] = _attach_trade_plan_previews(tech_report)
        if qual_report is not None:
            tech_report["fundamental_qualified_summary"] = {
                "breakout_matches": qual_report["breakout_matches"],
                "pullback_matches": qual_report["pullback_matches"],
                "symbols_evaluated": qual_report["symbols_evaluated"],
                "symbols_blocked": qual_report["symbols_blocked"],
            }

        paths.scanner_cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_cache = paths.scanner_cache_path.with_suffix(".json.tmp")
        tmp_cache.write_text(json.dumps(tech_report, indent=2, default=str), encoding="utf-8")
        tmp_cache.replace(paths.scanner_cache_path)

        logged = scan_run.finish(
            "SUCCESS",
            securities_processed=int(tech_report["symbols_evaluated"]),
            success_count=int(tech_report["symbols_eligible"]),
            failure_count=int(tech_report["symbols_blocked"]),
            source_hashes={"scan_manifest": manifest_hash, **(source_hashes or {})},
            details={
                "cutoff": cutoff,
                "price_basis": selected_basis,
                "price_basis_note": basis_note,
                "stale_data_warning": stale_warning,
                "technical_breakout_matches": tech_report["breakout_matches"],
                "technical_pullback_matches": tech_report["pullback_matches"],
                "qualified_breakout_matches": (
                    qual_report["breakout_matches"] if qual_report else 0
                ),
                "qualified_pullback_matches": (
                    qual_report["pullback_matches"] if qual_report else 0
                ),
                "symbols_blocked": tech_report["symbols_blocked"],
            },
        )
        write_job_run_log(log_dir, logged)
        return {
            "status": "SUCCESS",
            "cutoff": cutoff,
            "price_basis": selected_basis,
            "price_basis_note": basis_note,
            "stale_data_warning": stale_warning,
            "technical_report": tech_report,
            "fundamental_report": qual_report,
            "job_record": logged,
        }
    except Exception as exc:
        failed = scan_run.finish("FAILED", error_details=f"{type(exc).__name__}: {exc}")
        write_job_run_log(log_dir, failed)
        return {"status": "FAILED", "error": str(exc), "job_record": failed}
