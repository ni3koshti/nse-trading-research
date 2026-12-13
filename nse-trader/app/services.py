"""Thin application/service layer connecting existing Phase 1-4 NSE engines to the UI."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
import json
import math
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from typing import Any

import numpy as np
import pandas as pd

NSE_DIR = Path(__file__).resolve().parents[1]
if str(NSE_DIR) not in sys.path:
    sys.path.insert(0, str(NSE_DIR))

from automation.locks import is_job_locked
from automation.logging_utils import load_job_history, load_latest_job_status
from automation.scheduler import query_scheduled_task_status
from backtest.config import BacktestConfig, DEFAULT_CONFIG as BACKTEST_DEFAULT_CONFIG
from backtest.costs import transaction_costs
from backtest.engine import load_backtest_inputs
from backtest.portfolio import simulate_portfolio
from backtest.reporting import summarize_run
from backtest.walk_forward import EvaluationPeriod, sessions_in_period, signals_in_period
from data_quality import validate as run_data_quality_validate
from free_data_pipeline.registry import Registry
from fundamentals import (
    DISQUALIFIED,
    QUALIFIED,
    REVIEW,
    FundamentalImportError,
    generate_fundamental_snapshots,
    import_screener_csv,
    store_screener_import,
)
from strategies.breakout import signals_from_frame as breakout_signals_from_frame
from strategies.common import DEFAULT_CONFIG as STRATEGY_DEFAULTS
from strategies.common import (
    _prepare_normalized_history,
    evaluate_symbol,
    load_normalized_history,
)
from strategies.pullback import signals_from_frame as pullback_signals_from_frame
from swing_scanner import (
    DEFAULT_SWING_CONFIG,
    SwingConfig,
    market_regime,
    prepare_market_context,
    scan_stock,
)
from trade_planning import TradePlan, TradePlanConfig, calculate_position_size, calculate_trade_plan


FUNDAMENTAL_METRICS_ORDER = [
    "revenue",
    "net_profit",
    "operating_profit",
    "roe",
    "roce",
    "roa",
    "debt_equity",
    "interest_coverage",
    "operating_cash_flow",
    "investing_cash_flow",
    "financing_cash_flow",
    "capital_expenditure",
    "pe",
    "pb",
    "ev_ebitda",
    "market_cap",
    "promoter_holding",
    "promoter_pledge",
    "loan_growth",
    "deposit_growth",
    "net_interest_margin",
    "nim",
    "gnpa",
    "nnpa",
    "provision_coverage",
    "capital_adequacy",
    "cet1",
    "cost_to_income",
    "aum_growth",
    "solvency_ratio",
    "persistency",
    "expense_ratio",
    "vnb_margin",
    "embedded_value",
]


@dataclass(frozen=True)
class AppPaths:
    nse_dir: Path
    data_dir: Path
    processed_dir: Path
    history_dir: Path
    universe_file: Path
    reports_dir: Path
    fundamental_db: Path
    journal_db: Path
    scanner_cache_path: Path


def discover_fundamental_db(data_dir: Path) -> Path:
    """Prefer a populated local fundamental DB without modifying existing datasets."""
    pipeline_db = data_dir / "free_nse" / "nse_pipeline.sqlite3"
    phase21_db = data_dir / "fundamental_validation" / "phase21.sqlite3"
    for candidate in (pipeline_db, phase21_db):
        if candidate.is_file():
            try:
                con = sqlite3.connect(candidate)
                has_table = con.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='fundamental_snapshots'"
                ).fetchone()
                count = (
                    con.execute("SELECT COUNT(*) FROM fundamental_snapshots").fetchone()[0]
                    if has_table
                    else 0
                )
                con.close()
                if count > 0:
                    return candidate
            except sqlite3.Error:
                pass
    if phase21_db.is_file():
        return phase21_db
    return pipeline_db


def default_paths(
    *,
    nse_dir: str | Path | None = None,
    fundamental_db: str | Path | None = None,
    journal_db: str | Path | None = None,
    processed_dir: str | Path | None = None,
    history_dir: str | Path | None = None,
    universe_file: str | Path | None = None,
    reports_dir: str | Path | None = None,
    scanner_cache_path: str | Path | None = None,
) -> AppPaths:
    root = Path(nse_dir or os.environ.get("NSE_TRADER_DIR") or NSE_DIR)
    data = Path(os.environ.get("NSE_TRADER_DATA_DIR") or (root / "data"))
    env_fund = os.environ.get("NSE_TRADER_FUNDAMENTAL_DB")
    env_journal = os.environ.get("NSE_TRADER_JOURNAL_DB")
    env_proc = os.environ.get("NSE_TRADER_PROCESSED_DIR")
    env_hist = os.environ.get("NSE_TRADER_HISTORY_DIR")
    env_uni = os.environ.get("NSE_TRADER_UNIVERSE_FILE")
    env_rep = os.environ.get("NSE_TRADER_REPORTS_DIR")
    env_cache = os.environ.get("NSE_TRADER_SCANNER_CACHE")

    resolved_fundamental = (
        Path(fundamental_db)
        if fundamental_db
        else (Path(env_fund) if env_fund else discover_fundamental_db(data))
    )
    resolved_journal = (
        Path(journal_db)
        if journal_db
        else (Path(env_journal) if env_journal else (data / "free_nse" / "nse_pipeline.sqlite3"))
    )
    resolved_cache = (
        Path(scanner_cache_path)
        if scanner_cache_path
        else (Path(env_cache) if env_cache else (data / "free_nse" / "last_swing_scan.json"))
    )
    nse_proc = data / "free_nse" / "processed_nse"
    nse_hist = data / "free_nse" / "unadjusted_history"
    nse_cov = data / "free_nse" / "reports" / "security_coverage_report.csv"
    use_official_nse = (nse_proc / "NIFTY50.csv").is_file() and nse_cov.is_file()

    resolved_processed = (
        Path(processed_dir)
        if processed_dir
        else (Path(env_proc) if env_proc else (nse_proc if use_official_nse else (data / "processed")))
    )
    resolved_history = (
        Path(history_dir)
        if history_dir
        else (Path(env_hist) if env_hist else (nse_hist if use_official_nse else (data / "history")))
    )

    return AppPaths(
        nse_dir=root,
        data_dir=data,
        processed_dir=resolved_processed,
        history_dir=resolved_history,
        universe_file=Path(universe_file) if universe_file else (Path(env_uni) if env_uni else (data / "nifty500_universe.csv")),
        reports_dir=Path(reports_dir) if reports_dir else (Path(env_rep) if env_rep else (root / "reports")),
        fundamental_db=resolved_fundamental,
        journal_db=resolved_journal,
        scanner_cache_path=resolved_cache,
    )


def _is_free_nse_active(paths: AppPaths) -> bool:
    target = paths.data_dir / "free_nse" / "processed_nse"
    try:
        return paths.processed_dir.resolve() == target.resolve()
    except Exception:
        return paths.processed_dir == target


def _market_reports_dir(paths: AppPaths) -> Path:
    if _is_free_nse_active(paths):
        return paths.data_dir / "free_nse" / "reports"
    return paths.reports_dir


def list_available_sqlite_dbs(paths: AppPaths) -> list[Path]:
    candidates = [
        paths.data_dir / "free_nse" / "nse_pipeline.sqlite3",
        paths.data_dir / "fundamental_validation" / "phase21.sqlite3",
    ]
    found: list[Path] = []
    for item in [paths.fundamental_db, *candidates]:
        if item not in found and item.is_file():
            found.append(item)
    if not found:
        found.append(paths.fundamental_db)
    return found


def _safe_read_csv(path: Path, **kwargs: Any) -> pd.DataFrame:
    if not path.is_file():
        return pd.DataFrame()
    try:
        return pd.read_csv(path, **kwargs)
    except Exception:
        return pd.DataFrame()


def _normalize_symbol_key(symbol: str) -> str:
    text = str(symbol or "").strip().upper()
    return text[:-3] if text.endswith(".NS") else text


def load_security_master(paths: AppPaths) -> pd.DataFrame:
    """Combine nifty500_universe.csv and SQLite securities into a unified master table."""
    columns = [
        "symbol",
        "yahoo_symbol",
        "isin",
        "company_name",
        "sector",
        "series",
        "segment",
        "source",
    ]
    records: dict[str, dict[str, str]] = {}

    universe = _safe_read_csv(paths.universe_file, dtype=str)
    if not universe.empty:
        for _, row in universe.iterrows():
            raw_sym = str(row.get("Symbol", "") or "").strip().upper()
            yahoo_sym = str(row.get("Yahoo Symbol", "") or "").strip().upper()
            if not raw_sym and yahoo_sym:
                raw_sym = _normalize_symbol_key(yahoo_sym)
            if not yahoo_sym and raw_sym:
                yahoo_sym = f"{raw_sym}.NS"
            if not raw_sym:
                continue
            isin = str(row.get("ISIN Code", "") or "").strip().upper()
            key = isin or raw_sym
            records[key] = {
                "symbol": raw_sym,
                "yahoo_symbol": yahoo_sym,
                "isin": isin,
                "company_name": str(row.get("Company Name", "") or "").strip(),
                "sector": str(row.get("Industry", "") or "").strip(),
                "series": str(row.get("Series", "EQ") or "EQ").strip().upper(),
                "segment": "MAIN_BOARD",
                "source": paths.universe_file.name,
            }

    if paths.fundamental_db.is_file():
        con = sqlite3.connect(paths.fundamental_db)
        try:
            has_sec = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='securities'"
            ).fetchone()
            if has_sec:
                rows = con.execute(
                    """
                    SELECT isin, symbol, company_name, series, segment, source
                    FROM securities
                    WHERE suspended=0
                    """
                ).fetchall()
                for isin, symbol, company_name, series, segment, source in rows:
                    raw_sym = _normalize_symbol_key(symbol)
                    isin_clean = str(isin or "").strip().upper()
                    key = isin_clean or raw_sym
                    if not raw_sym:
                        continue
                    if key in records:
                        if not records[key]["company_name"] and company_name:
                            records[key]["company_name"] = str(company_name).strip()
                        if segment:
                            records[key]["segment"] = str(segment).strip()
                    else:
                        records[key] = {
                            "symbol": raw_sym,
                            "yahoo_symbol": f"{raw_sym}.NS",
                            "isin": isin_clean,
                            "company_name": str(company_name or "").strip(),
                            "sector": "",
                            "series": str(series or "EQ").strip().upper(),
                            "segment": str(segment or "").strip(),
                            "source": str(source or "SQLite securities"),
                        }
        except sqlite3.Error:
            pass
        finally:
            con.close()

    cov_path = paths.data_dir / "free_nse" / "reports" / "security_coverage_report.csv"
    if _is_free_nse_active(paths) and cov_path.is_file():
        cov_df = _safe_read_csv(cov_path, dtype=str)
        if not cov_df.empty:
            for _, row in cov_df.iterrows():
                isin_clean = str(row.get("isin") or "").strip().upper()
                raw_sym = _normalize_symbol_key(row.get("symbol", ""))
                y_sym = str(row.get("yahoo_symbol") or "").strip().upper()
                if not raw_sym:
                    continue
                if not y_sym:
                    y_sym = f"{raw_sym}.NS"
                key = isin_clean or raw_sym
                if key in records:
                    records[key]["symbol"] = raw_sym
                    records[key]["yahoo_symbol"] = y_sym
                    if row.get("exchange_series"):
                        records[key]["series"] = str(row.get("exchange_series")).strip().upper()
                    if row.get("segment"):
                        records[key]["segment"] = str(row.get("segment")).strip()
                else:
                    records[key] = {
                        "symbol": raw_sym,
                        "yahoo_symbol": y_sym,
                        "isin": isin_clean,
                        "company_name": "",
                        "sector": "",
                        "series": str(row.get("exchange_series") or "EQ").strip().upper(),
                        "segment": str(row.get("segment") or "MAIN_BOARD").strip(),
                        "source": str(row.get("data_source") or "NSE_OFFICIAL_CM_BHAVCOPY"),
                    }

    if not records:
        return pd.DataFrame(columns=columns)
    df = pd.DataFrame(list(records.values()), columns=columns)
    return df.sort_values("symbol").reset_index(drop=True)


def _latest_nse_date(paths: AppPaths) -> tuple[str, str]:
    cal_path = paths.processed_dir / "nse_trading_calendar.csv"
    if cal_path.is_file():
        cal = _safe_read_csv(cal_path)
        if not cal.empty and "Date" in cal.columns:
            dates = pd.to_datetime(cal["Date"], errors="coerce").dropna()
            if not dates.empty:
                return dates.max().strftime("%Y-%m-%d"), "nse_trading_calendar.csv"

    nifty_path = paths.processed_dir / "NIFTY50.csv"
    if nifty_path.is_file():
        try:
            nifty = load_normalized_history(nifty_path)
            if not nifty.empty:
                return pd.Timestamp(nifty["Date"].max()).strftime("%Y-%m-%d"), "NIFTY50.csv"
        except Exception:
            pass

    if paths.fundamental_db.is_file():
        con = sqlite3.connect(paths.fundamental_db)
        try:
            has_bars = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='daily_bars'"
            ).fetchone()
            if has_bars:
                latest = con.execute("SELECT MAX(trade_date) FROM daily_bars").fetchone()[0]
                if latest:
                    return str(latest), "SQLite daily_bars"
        except sqlite3.Error:
            pass
        finally:
            con.close()
    return "", "Unavailable"


def _load_last_scanner_run(paths: AppPaths) -> dict[str, Any] | None:
    if not paths.scanner_cache_path.is_file():
        return None
    try:
        payload = json.loads(paths.scanner_cache_path.read_text(encoding="utf-8"))
        if isinstance(payload, dict):
            return payload
    except Exception:
        return None
    return None


def _latest_snapshots_frame(db_path: Path) -> pd.DataFrame:
    if not db_path.is_file():
        return pd.DataFrame()
    con = sqlite3.connect(db_path)
    try:
        has_table = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='fundamental_snapshots'"
        ).fetchone()
        if not has_table:
            return pd.DataFrame()
        df = pd.read_sql_query(
            """
            SELECT snapshot_id, snapshot_timestamp, isin, symbol, company_name,
                   sector, financial_category, market_cap_classification,
                   fundamental_score, category_score, qualification_status,
                   data_coverage, latest_reporting_date, latest_publication_timestamp,
                   reason_codes, source_references
            FROM fundamental_snapshots
            ORDER BY snapshot_timestamp DESC
            """,
            con,
        )
        if df.empty:
            return df
        df["isin"] = df["isin"].fillna("").astype(str).str.strip().str.upper()
        df["symbol"] = df["symbol"].fillna("").astype(str).str.strip().str.upper()
        df["dedup_key"] = df["isin"].where(df["isin"] != "", df["symbol"])
        df = df.drop_duplicates("dedup_key", keep="first").drop(columns=["dedup_key"])
        return df.reset_index(drop=True)
    except sqlite3.Error:
        return pd.DataFrame()
    finally:
        con.close()


def _validation_summary_counts(paths: AppPaths) -> dict[str, Any]:
    val_path = _market_reports_dir(paths) / "normalized_data_validation.csv"
    val_df = _safe_read_csv(val_path)
    if not val_df.empty and "eligible_for_signals" in val_df.columns:
        eligible = (
            val_df["eligible_for_signals"]
            .astype(str)
            .str.strip()
            .str.lower()
            .isin({"true", "1", "yes"})
        )
        blocked_gaps = pd.Series(False, index=val_df.index)
        if "significant_gap_review" in val_df.columns:
            blocked_gaps = (
                val_df["significant_gap_review"]
                .astype(str)
                .str.strip()
                .str.lower()
                .isin({"true", "1", "yes"})
            )
        invalid_rows = pd.to_numeric(val_df.get("invalid_rows", 0), errors="coerce").fillna(0)
        blocked = (~eligible) | blocked_gaps | (invalid_rows > 0)
        return {
            "source": val_path.name,
            "total_validated_files": int(len(val_df)),
            "valid_history_count": int(eligible.sum()),
            "insufficient_history_count": int((~eligible).sum()),
            "blocked_count": int(blocked.sum()),
        }

    # Fallback: count processed CSVs directly when validation report is absent.
    valid_count = 0
    insufficient_count = 0
    blocked_count = 0
    if paths.processed_dir.is_dir():
        for csv_path in paths.processed_dir.glob("*.csv"):
            if csv_path.name in {
                "NIFTY50.csv",
                "nse_trading_calendar.csv",
                "excluded_observations.csv",
            }:
                continue
            try:
                hist = load_normalized_history(csv_path)
                if len(hist) >= STRATEGY_DEFAULTS.min_history_sessions:
                    valid_count += 1
                else:
                    insufficient_count += 1
                    blocked_count += 1
            except Exception:
                blocked_count += 1
    return {
        "source": "processed CSV scan",
        "total_validated_files": valid_count + insufficient_count,
        "valid_history_count": valid_count,
        "insufficient_history_count": insufficient_count,
        "blocked_count": blocked_count,
    }


def get_dashboard_overview(paths: AppPaths) -> dict[str, Any]:
    """Assemble factual overview metrics strictly from local stored datasets."""
    master = load_security_master(paths)
    val_stats = _validation_summary_counts(paths)
    snapshots = _latest_snapshots_frame(paths.fundamental_db)
    qualified_count = (
        int((snapshots["qualification_status"] == QUALIFIED).sum())
        if not snapshots.empty
        else 0
    )
    review_count = (
        int((snapshots["qualification_status"] == REVIEW).sum())
        if not snapshots.empty
        else 0
    )
    disqualified_count = (
        int((snapshots["qualification_status"] == DISQUALIFIED).sum())
        if not snapshots.empty
        else 0
    )
    latest_date, latest_date_source = _latest_nse_date(paths)
    last_scan = _load_last_scanner_run(paths)

    if last_scan:
        scan_summary = {
            "has_dashboard_scan": True,
            "run_timestamp_utc": last_scan.get("run_timestamp_utc", ""),
            "scan_mode": last_scan.get("scan_mode", ""),
            "cutoff": last_scan.get("cutoff", ""),
            "price_basis": last_scan.get("price_basis", "auto_adjust_requested_unverified"),
            "price_basis_note": last_scan.get("price_basis_note", ""),
            "breakout_matches": int(last_scan.get("breakout_matches", 0)),
            "pullback_matches": int(last_scan.get("pullback_matches", 0)),
            "symbols_blocked": int(last_scan.get("symbols_blocked", 0)),
            "symbols_evaluated": int(last_scan.get("symbols_evaluated", 0)),
        }
    else:
        scan_summary = {
            "has_dashboard_scan": False,
            "run_timestamp_utc": "Not run yet from dashboard",
            "scan_mode": "",
            "cutoff": "",
            "price_basis": "",
            "price_basis_note": "",
            "breakout_matches": 0,
            "pullback_matches": 0,
            "symbols_blocked": val_stats["blocked_count"],
            "symbols_evaluated": 0,
        }

    saved_breakout = _safe_read_csv(paths.reports_dir / "breakout_signals.csv")
    saved_pullback = _safe_read_csv(paths.reports_dir / "pullback_signals.csv")

    freshness_status = "UNAVAILABLE"
    days_lag: int | None = None
    if latest_date:
        try:
            latest_dt = date.fromisoformat(latest_date)
            days_lag = (date.today() - latest_dt).days
            freshness_status = (
                "UP_TO_DATE" if days_lag <= 3 else ("DELAYED" if days_lag <= 10 else "HISTORICAL_SNAPSHOT")
            )
        except ValueError:
            freshness_status = "UNKNOWN"

    snapshot_ts = (
        str(snapshots["snapshot_timestamp"].max())
        if not snapshots.empty and "snapshot_timestamp" in snapshots.columns
        else "None"
    )

    return {
        "total_securities": int(len(master)),
        "valid_historical_count": val_stats["valid_history_count"],
        "insufficient_history_count": val_stats["insufficient_history_count"],
        "fundamental_qualified_count": qualified_count,
        "fundamental_review_count": review_count,
        "fundamental_disqualified_count": disqualified_count,
        "fundamental_scored_total": int(len(snapshots)),
        "latest_nse_date": latest_date or "Unavailable",
        "latest_nse_date_source": latest_date_source,
        "days_since_latest_session": days_lag,
        "freshness_status": freshness_status,
        "fundamental_db_path": str(paths.fundamental_db),
        "latest_fundamental_snapshot": snapshot_ts,
        "last_scan": scan_summary,
        "data_quality_blocked_securities": (
            scan_summary["symbols_blocked"]
            if scan_summary["has_dashboard_scan"]
            else val_stats["blocked_count"]
        ),
        "saved_report_breakout_signals": int(len(saved_breakout)),
        "saved_report_pullback_signals": int(len(saved_pullback)),
    }


def load_fundamental_universe(paths: AppPaths) -> dict[str, Any]:
    """Load latest fundamental scores, financial category, and observed metrics."""
    master = load_security_master(paths)
    snapshots = _latest_snapshots_frame(paths.fundamental_db)

    if snapshots.empty:
        return {
            "records": pd.DataFrame(),
            "counts": {QUALIFIED: 0, REVIEW: 0, DISQUALIFIED: 0},
            "snapshot_timestamp": "",
            "db_path": str(paths.fundamental_db),
            "target_universe_size": 500,
            "database_supports_500": False,
        }

    master_by_isin = {
        str(r["isin"]): r for r in master.to_dict("records") if r.get("isin")
    }
    master_by_sym = {
        str(r["symbol"]): r for r in master.to_dict("records") if r.get("symbol")
    }

    obs_by_key: dict[str, dict[str, float | str | None]] = {}
    if paths.fundamental_db.is_file():
        con = sqlite3.connect(paths.fundamental_db)
        try:
            rows = con.execute(
                """
                SELECT COALESCE(NULLIF(f.isin, ''), f.symbol) AS key_id,
                       o.metric, o.value
                FROM fundamental_observations o
                JOIN fundamental_filings f ON f.filing_id = o.filing_id
                WHERE o.validation_status = 'VALID' AND o.value IS NOT NULL
                ORDER BY COALESCE(f.publication_timestamp, f.reporting_period_end, ''),
                         COALESCE(o.reporting_period_end, ''),
                         f.retrieved_at_utc
                """
            ).fetchall()
            for key_id, metric, value in rows:
                k = str(key_id or "").strip().upper()
                if not k:
                    continue
                bucket = obs_by_key.setdefault(k, {})
                try:
                    bucket[str(metric)] = float(value)
                except (TypeError, ValueError):
                    bucket[str(metric)] = None
        except sqlite3.Error:
            pass
        finally:
            con.close()

    enriched_rows = []
    for _, snap in snapshots.iterrows():
        isin = str(snap.get("isin", "") or "").strip().upper()
        symbol = _normalize_symbol_key(snap.get("symbol", ""))
        m_row = master_by_isin.get(isin) or master_by_sym.get(symbol) or {}
        sector_display = str(m_row.get("sector") or snap.get("sector") or "UNAVAILABLE").strip()
        mcap_cat = str(snap.get("market_cap_classification") or "").strip() or "UNAVAILABLE"
        try:
            score_val = float(snap["fundamental_score"])
        except (TypeError, ValueError):
            score_val = float("nan")
        try:
            coverage_pct = float(snap["data_coverage"]) * 100.0
        except (TypeError, ValueError):
            coverage_pct = float("nan")

        obs = obs_by_key.get(isin) or obs_by_key.get(symbol) or {}
        record: dict[str, Any] = {
            "symbol": symbol,
            "yahoo_symbol": m_row.get("yahoo_symbol") or (f"{symbol}.NS" if symbol else ""),
            "isin": isin,
            "company_name": str(snap.get("company_name") or m_row.get("company_name") or "").strip(),
            "sector": sector_display,
            "segment": str(m_row.get("segment") or snap.get("sector") or "").strip(),
            "financial_category": str(snap.get("financial_category") or "ORDINARY").strip(),
            "market_cap_category": mcap_cat,
            "qualification_status": str(snap.get("qualification_status") or REVIEW).strip(),
            "fundamental_score": score_val,
            "data_coverage_pct": coverage_pct,
            "latest_reporting_date": str(snap.get("latest_reporting_date") or "").strip(),
            "latest_publication_timestamp": str(snap.get("latest_publication_timestamp") or "").strip(),
            "snapshot_timestamp": str(snap.get("snapshot_timestamp") or "").strip(),
            "reason_codes": str(snap.get("reason_codes") or "").strip(),
            "source_references": str(snap.get("source_references") or "").strip(),
            "category_score": str(snap.get("category_score") or "").strip(),
        }
        for metric in FUNDAMENTAL_METRICS_ORDER:
            record[metric] = obs.get(metric, np.nan)
        enriched_rows.append(record)

    df = pd.DataFrame(enriched_rows)
    df = df.sort_values(
        ["fundamental_score", "symbol"], ascending=[False, True], na_position="last"
    ).reset_index(drop=True)
    counts = {
        status: int((df["qualification_status"] == status).sum())
        for status in (QUALIFIED, REVIEW, DISQUALIFIED)
    }
    return {
        "records": df,
        "counts": counts,
        "snapshot_timestamp": str(snapshots["snapshot_timestamp"].max()),
        "db_path": str(paths.fundamental_db),
        "target_universe_size": 500,
        "database_supports_500": counts.get(QUALIFIED, 0) >= 500,
    }


def import_screener_csv_to_db(
    csv_source: str | Path | bytes,
    *,
    filename: str,
    db_path: str | Path,
    universe_file: str | Path | None = None,
    source_url: str = "Manual Screener export",
) -> dict[str, Any]:
    """Import Screener CSV via fundamentals.py, detect unmapped companies, and refresh snapshots."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    temp_dir: tempfile.TemporaryDirectory[str] | None = None
    if isinstance(csv_source, bytes):
        temp_dir = tempfile.TemporaryDirectory()
        csv_path = Path(temp_dir.name) / Path(filename).name
        csv_path.write_bytes(csv_source)
    else:
        csv_path = Path(csv_source)

    try:
        parsed = import_screener_csv(csv_path, source_url=source_url)
        universe_by_sym: dict[str, dict[str, str]] = {}
        universe_by_isin: dict[str, dict[str, str]] = {}
        if universe_file and Path(universe_file).is_file():
            uni = _safe_read_csv(Path(universe_file), dtype=str)
            for _, row in uni.iterrows():
                sym = _normalize_symbol_key(row.get("Symbol", ""))
                isin = str(row.get("ISIN Code", "") or "").strip().upper()
                item = {
                    "isin": isin,
                    "symbol": sym,
                    "company_name": str(row.get("Company Name", "") or "").strip(),
                    "series": str(row.get("Series", "EQ") or "EQ").strip().upper(),
                }
                if sym:
                    universe_by_sym[sym] = item
                if isin:
                    universe_by_isin[isin] = item

        registry = Registry(db_path)
        try:
            sec_rows = registry.connection.execute(
                "SELECT isin, symbol, company_name FROM securities"
            ).fetchall()
            sec_by_sym = {_normalize_symbol_key(sym): (isin, cname) for isin, sym, cname in sec_rows}
            sec_by_isin = {str(isin).upper(): (sym, cname) for isin, sym, cname in sec_rows if isin}

            unmapped_companies: list[dict[str, str]] = []
            observation_errors: list[dict[str, str]] = []
            mapped_count = 0

            for row in parsed["rows"]:
                sym = _normalize_symbol_key(row["symbol"])
                isin = str(row.get("isin") or "").strip().upper()
                matched_sec = (
                    sec_by_isin.get(isin)
                    or sec_by_sym.get(sym)
                )
                uni_match = universe_by_isin.get(isin) or universe_by_sym.get(sym)

                if not isin and uni_match:
                    isin = uni_match["isin"]
                    row["isin"] = isin
                if not isin and matched_sec:
                    isin = sec_by_sym.get(sym, ("", ""))[0] or isin
                    row["isin"] = isin

                if uni_match and isin and isin not in sec_by_isin:
                    today_iso = date.today().isoformat()
                    registry.upsert_security({
                        "isin": isin,
                        "symbol": uni_match["symbol"],
                        "company_name": uni_match["company_name"],
                        "exchange_segment": "NSE",
                        "series": uni_match["series"] or "EQ",
                        "security_type": "EQUITY",
                        "listing_status": "LISTED",
                        "suspended": 0,
                        "mapping_status": "ISIN_VERIFIED",
                        "segment": "MAIN_BOARD",
                        "source": "nifty500_universe.csv",
                        "effective_date": today_iso,
                        "last_update_date": today_iso,
                    })
                    sec_by_isin[isin] = (uni_match["symbol"], uni_match["company_name"])
                    mapped_count += 1
                elif matched_sec or uni_match:
                    mapped_count += 1
                else:
                    unmapped_companies.append({
                        "symbol": sym,
                        "isin": isin or "MISSING",
                        "reason": "NOT_FOUND_IN_SECURITY_MASTER",
                    })

                for obs in row.get("observations", []):
                    if obs.get("validation_status") != "VALID":
                        observation_errors.append({
                            "symbol": sym,
                            "metric": str(obs.get("metric", "")),
                            "source_value": str(obs.get("source_value", "")),
                            "status": str(obs.get("validation_status", "INVALID")),
                        })
            registry.connection.commit()
        finally:
            registry.close()

        store_screener_import(db_path, parsed)
        snapshot_summary = generate_fundamental_snapshots(db_path)
        return {
            "source_filename": parsed["source_filename"],
            "imported_rows": parsed["imported_rows"],
            "mapped_count": mapped_count,
            "unmapped_companies": unmapped_companies,
            "unmapped_columns": parsed["unmapped_columns"],
            "duplicates": parsed["duplicates"],
            "observation_errors": observation_errors,
            "snapshot_counts": snapshot_summary["counts"],
            "snapshot_timestamp": snapshot_summary["snapshot_timestamp"],
        }
    finally:
        if temp_dir is not None:
            temp_dir.cleanup()


def get_available_scan_dates(paths: AppPaths) -> list[str]:
    """Return available completed NSE dates sorted descending."""
    nifty_path = paths.processed_dir / "NIFTY50.csv"
    if nifty_path.is_file():
        try:
            nifty = load_normalized_history(nifty_path)
            if not nifty.empty:
                dates = sorted(
                    {pd.Timestamp(d).strftime("%Y-%m-%d") for d in nifty["Date"]},
                    reverse=True,
                )
                return dates
        except Exception:
            pass
    cal = _safe_read_csv(paths.processed_dir / "nse_trading_calendar.csv")
    if not cal.empty and "Date" in cal.columns:
        parsed = pd.to_datetime(cal["Date"], errors="coerce").dropna()
        return sorted({d.strftime("%Y-%m-%d") for d in parsed}, reverse=True)
    return []


def _fundamental_lookup(db_path: Path) -> tuple[dict[str, str], dict[str, str]]:
    snapshots = _latest_snapshots_frame(db_path)
    by_isin: dict[str, str] = {}
    by_symbol: dict[str, str] = {}
    if snapshots.empty:
        return by_isin, by_symbol
    for _, row in snapshots.iterrows():
        status = str(row.get("qualification_status") or "UNAVAILABLE").strip()
        isin = str(row.get("isin") or "").strip().upper()
        sym = _normalize_symbol_key(row.get("symbol", ""))
        if isin:
            by_isin[isin] = status
        if sym:
            by_symbol[sym] = status
            by_symbol[f"{sym}.NS"] = status
    return by_isin, by_symbol


def _blocked_scan_result(
    *,
    isin: str,
    symbol: str,
    company_name: str,
    fundamental_status: str,
    scan_mode: str,
    scan_date: str,
    result_status: str,
    reason: str,
) -> dict[str, Any]:
    """Build a fail-closed blocked scan result payload without positive signals."""
    return {
        "isin": isin,
        "symbol": symbol,
        "company_name": company_name,
        "fundamental_status": fundamental_status,
        "scan_mode": scan_mode,
        "scan_date": scan_date,
        "result_status": result_status,
        "reason": reason,
        "current_close": None,
        "ema20": None,
        "ema50": None,
        "sma200": None,
        "rsi": None,
        "relative_volume": None,
        "atr": None,
        "swing_low": None,
        "breakout_level": None,
        "market_regime": "UNAVAILABLE",
        "market_details": {},
        "data_quality_status": "BLOCKED",
        "momentum_score": None,
        "relative_strength_score": None,
        "weekly_confirmation": "UNAVAILABLE",
        "matched_conditions": {},
        "failed_conditions": {},
        "strategy": "NONE",
        "breakout_match": False,
        "pullback_match": False,
        "breakout_rank": 0.0,
        "pullback_rank": 0.0,
    }


def _expected_no_bars_lookup(paths: AppPaths) -> tuple[set[str], set[str]]:
    """Identify securities verified to have zero official NSE EQ/SM observations."""
    no_bars_isins: set[str] = set()
    no_bars_symbols: set[str] = set()
    if not _is_free_nse_active(paths):
        return no_bars_isins, no_bars_symbols

    cov_path = paths.data_dir / "free_nse" / "reports" / "security_coverage_report.csv"
    if cov_path.is_file():
        cov_df = _safe_read_csv(cov_path, dtype=str)
        if not cov_df.empty:
            for _, row in cov_df.iterrows():
                reason = str(row.get("block_reason") or "").strip()
                ca_stat = str(row.get("corporate_action_status") or "").strip()
                valid_obs = pd.to_numeric(row.get("valid_observations"), errors="coerce")
                has_zero_obs = pd.notna(valid_obs) and int(valid_obs) == 0
                if has_zero_obs and (reason == "NO_OFFICIAL_NSE_BARS" or ca_stat == "NO_PRICE_DATA"):
                    isin_val = str(row.get("isin") or "").strip().upper()
                    sym_val = str(row.get("yahoo_symbol") or "").strip().upper()
                    if isin_val:
                        no_bars_isins.add(isin_val)
                    if sym_val:
                        no_bars_symbols.add(sym_val)
    return no_bars_isins, no_bars_symbols


def execute_swing_scan(
    paths: AppPaths,
    *,
    scan_mode: str = "technical-development",
    cutoff: str | None = None,
    config: SwingConfig = DEFAULT_SWING_CONFIG,
    symbols: list[str] | None = None,
    save_cache: bool = True,
) -> dict[str, Any]:
    """Run swing_scanner.scan_stock across the security master without duplicating scan logic."""
    if scan_mode not in {"technical-development", "fundamental-qualified"}:
        raise ValueError("scan_mode must be 'technical-development' or 'fundamental-qualified'")

    available_dates = get_available_scan_dates(paths)
    if cutoff:
        try:
            cutoff = date.fromisoformat(cutoff).isoformat()
        except ValueError:
            raise ValueError("cutoff must be YYYY-MM-DD") from None
        if available_dates and cutoff > available_dates[0]:
            raise ValueError(
                f"cutoff {cutoff} exceeds latest available completed NSE date {available_dates[0]}"
            )
    elif available_dates:
        cutoff = available_dates[0]

    nifty_path = paths.processed_dir / "NIFTY50.csv"
    try:
        nifty_frame = load_normalized_history(nifty_path, completed_through=cutoff)
    except Exception:
        nifty_frame = pd.DataFrame()

    master = load_security_master(paths)
    master_map = {
        str(r["yahoo_symbol"]): r for r in master.to_dict("records")
    }
    if symbols is not None:
        target_symbols = list(dict.fromkeys(str(s).strip().upper() for s in symbols if str(s).strip()))
    else:
        target_symbols = list(master_map.keys())
        if not target_symbols and paths.processed_dir.is_dir():
            target_symbols = sorted(
                p.stem
                for p in paths.processed_dir.glob("*.csv")
                if p.name
                not in {
                    "NIFTY50.csv",
                    "nse_trading_calendar.csv",
                    "excluded_observations.csv",
                }
            )

    by_isin, by_symbol = (
        _fundamental_lookup(paths.fundamental_db)
        if scan_mode == "fundamental-qualified" or paths.fundamental_db.is_file()
        else ({}, {})
    )

    market_ctx = prepare_market_context(nifty_frame, scan_date=cutoff, config=config)
    is_free_nse = _is_free_nse_active(paths)
    no_bars_isins, no_bars_symbols = _expected_no_bars_lookup(paths)
    results: list[dict[str, Any]] = []
    for yahoo_sym in target_symbols:
        meta = master_map.get(yahoo_sym) or master_map.get(f"{_normalize_symbol_key(yahoo_sym)}.NS") or {}
        isin = str(meta.get("isin") or "").strip().upper()
        company_name = str(meta.get("company_name") or "").strip()
        raw_sym = _normalize_symbol_key(yahoo_sym)
        f_status = by_isin.get(isin) or by_symbol.get(yahoo_sym) or by_symbol.get(raw_sym) or "UNAVAILABLE"

        csv_path = paths.processed_dir / f"{yahoo_sym}.csv"
        if not os.path.lexists(csv_path) and not yahoo_sym.endswith(".NS"):
            alt = paths.processed_dir / f"{yahoo_sym}.NS.csv"
            if os.path.lexists(alt):
                csv_path = alt

        # Only missing CSVs explicitly verified as zero-bar master securities map to NO_OFFICIAL_NSE_BARS.
        # Genuine unexpected missing CSVs or read/permission/parse errors still surface as UNKNOWN_DATA.
        if not os.path.lexists(csv_path) and (
            (isin and isin in no_bars_isins) or (yahoo_sym in no_bars_symbols)
        ):
            results.append(
                _blocked_scan_result(
                    isin=isin,
                    symbol=yahoo_sym,
                    company_name=company_name,
                    fundamental_status=f_status,
                    scan_mode=scan_mode,
                    scan_date=cutoff or "",
                    result_status="INELIGIBLE",
                    reason="NO_OFFICIAL_NSE_BARS",
                )
            )
            continue

        try:
            raw_frame = pd.read_csv(csv_path)
            if "price_adjustment_status" in raw_frame.columns:
                bases = {
                    str(v).strip()
                    for v in raw_frame["price_adjustment_status"].dropna()
                    if str(v).strip()
                }
                if len(bases) > 1:
                    raise ValueError(f"MIXED_PRICE_BASIS:{','.join(sorted(bases))}")

            frame = _prepare_normalized_history(
                raw_frame, source_name=str(csv_path), completed_through=cutoff
            )
            last_bar_ts = pd.Timestamp(frame["Date"].iloc[-1]) if not frame.empty else None
            last_bar_iso = last_bar_ts.strftime("%Y-%m-%d") if last_bar_ts is not None else ""
            stale_at_cutoff = bool(
                cutoff
                and last_bar_ts is not None
                and (
                    (is_free_nse and last_bar_iso != cutoff)
                    or (pd.Timestamp(cutoff) - last_bar_ts).days > 5
                )
            )
            if frame.empty or stale_at_cutoff:
                results.append(
                    _blocked_scan_result(
                        isin=isin,
                        symbol=yahoo_sym,
                        company_name=company_name,
                        fundamental_status=f_status,
                        scan_mode=scan_mode,
                        scan_date=cutoff or "",
                        result_status="INELIGIBLE",
                        reason=(
                            f"NO_OBSERVATION_ON_CUTOFF:{cutoff} (last={last_bar_iso})"
                            if stale_at_cutoff
                            else "NO_VALID_PRICE_OBSERVATIONS"
                        ),
                    )
                )
                continue

            item = scan_stock(
                frame,
                nifty_frame,
                symbol=yahoo_sym,
                isin=isin,
                company_name=company_name,
                fundamental_status=f_status,
                scan_mode=scan_mode,
                scan_date=cutoff,
                config=config,
                market_context=market_ctx,
            )
            if item.get("data_quality_status") != "VALID":
                item["breakout_match"] = False
                item["pullback_match"] = False
            results.append(item)
        except Exception as exc:
            results.append(
                _blocked_scan_result(
                    isin=isin,
                    symbol=yahoo_sym,
                    company_name=company_name,
                    fundamental_status=f_status,
                    scan_mode=scan_mode,
                    scan_date=cutoff or "",
                    result_status="UNKNOWN_DATA",
                    reason=f"INPUT_ERROR:{type(exc).__name__}",
                )
            )

    breakout = sorted(
        (r for r in results if r.get("breakout_match")),
        key=lambda r: (-float(r.get("breakout_rank") or 0.0), r["symbol"]),
    )
    pullback = sorted(
        (r for r in results if r.get("pullback_match")),
        key=lambda r: (-float(r.get("pullback_rank") or 0.0), r["symbol"]),
    )
    regime, regime_details, _ = market_ctx
    payload = {
        "run_timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "scan_mode": scan_mode,
        "cutoff": cutoff or "",
        "market_data_dir": str(paths.processed_dir),
        "price_basis": (
            "NSE_OFFICIAL_STRATEGY_SERIES"
            if _is_free_nse_active(paths)
            else "PROCESSED_STRATEGY_SERIES"
        ),
        "market_regime": regime,
        "market_details": regime_details,
        "market_confirmation_toggle_supported": False,
        "symbols_evaluated": len(results),
        "symbols_eligible": sum(r["result_status"] in {"MATCHED", "NOT_MATCHED"} for r in results),
        "symbols_blocked": sum(r["result_status"] in {"INELIGIBLE", "UNKNOWN_DATA"} for r in results),
        "breakout_matches": len(breakout),
        "pullback_matches": len(pullback),
        "breakout_results": breakout,
        "pullback_results": pullback,
        "all_results": results,
    }
    if save_cache:
        paths.scanner_cache_path.parent.mkdir(parents=True, exist_ok=True)
        paths.scanner_cache_path.write_text(
            json.dumps(payload, indent=2, default=str),
            encoding="utf-8",
        )
    return payload


def scan_results_to_dataframe(results: list[dict[str, Any]]) -> pd.DataFrame:
    """Flatten swing scan result dictionaries for sorting, filtering, and CSV export."""
    if not results:
        return pd.DataFrame()
    rows = []
    for item in results:
        matched = item.get("matched_conditions") or {}
        failed = item.get("failed_conditions") or {}
        strategy_rank = max(
            float(item.get("breakout_rank") or 0.0),
            float(item.get("pullback_rank") or 0.0),
        )
        rows.append({
            "company_name": item.get("company_name") or "",
            "symbol": item.get("symbol") or "",
            "isin": item.get("isin") or "",
            "scan_date": item.get("scan_date") or "",
            "scan_mode": item.get("scan_mode") or "",
            "fundamental_status": item.get("fundamental_status") or "UNAVAILABLE",
            "strategy": item.get("strategy") or "NONE",
            "breakout_match": bool(item.get("breakout_match")),
            "pullback_match": bool(item.get("pullback_match")),
            "strategy_ranking": strategy_rank,
            "breakout_rank": float(item.get("breakout_rank") or 0.0),
            "pullback_rank": float(item.get("pullback_rank") or 0.0),
            "latest_close": item.get("current_close"),
            "relative_strength": item.get("relative_strength_score"),
            "momentum_score": item.get("momentum_score"),
            "relative_volume": item.get("relative_volume"),
            "ema20": item.get("ema20"),
            "ema50": item.get("ema50"),
            "sma200": item.get("sma200"),
            "rsi": item.get("rsi"),
            "atr": item.get("atr"),
            "swing_low": item.get("swing_low"),
            "breakout_level": item.get("breakout_level"),
            "weekly_confirmation": item.get("weekly_confirmation") or "UNAVAILABLE",
            "market_regime": item.get("market_regime") or "UNAVAILABLE",
            "data_quality_status": item.get("data_quality_status") or "BLOCKED",
            "result_status": item.get("result_status") or "",
            "reason": item.get("reason") or "",
            "matched_breakout": "; ".join(matched.get("BREAKOUT", [])),
            "failed_breakout": "; ".join(failed.get("BREAKOUT", [])),
            "matched_pullback": "; ".join(matched.get("PULLBACK", [])),
            "failed_pullback": "; ".join(failed.get("PULLBACK", [])),
        })
    return pd.DataFrame(rows)


def load_stock_analysis(
    paths: AppPaths,
    symbol: str,
    *,
    cutoff: str | None = None,
) -> dict[str, Any]:
    """Load indicators, historical signals, fundamental summary, and quality warnings for one stock."""
    yahoo_sym = str(symbol or "").strip().upper()
    if not yahoo_sym:
        raise ValueError("Symbol is required")
    master = load_security_master(paths)
    match = master.loc[
        (master["yahoo_symbol"] == yahoo_sym)
        | (master["symbol"] == _normalize_symbol_key(yahoo_sym))
    ]
    meta = match.iloc[0].to_dict() if not match.empty else {
        "symbol": _normalize_symbol_key(yahoo_sym),
        "yahoo_symbol": yahoo_sym if yahoo_sym.endswith(".NS") else f"{yahoo_sym}.NS",
        "isin": "",
        "company_name": "",
        "sector": "",
    }
    csv_path = paths.processed_dir / f"{meta['yahoo_symbol']}.csv"
    if not csv_path.is_file():
        csv_path = paths.processed_dir / f"{yahoo_sym}.csv"

    market_rep = _market_reports_dir(paths)
    warnings: list[dict[str, Any]] = []
    dq_df = _safe_read_csv(market_rep / "data_quality_report.csv")
    if not dq_df.empty and "symbol" in dq_df.columns:
        sub = dq_df.loc[dq_df["symbol"].astype(str).str.upper().isin({meta["yahoo_symbol"], meta["symbol"]})]
        warnings.extend(sub.to_dict("records"))

    val_df = _safe_read_csv(market_rep / "normalized_data_validation.csv")
    validation_row: dict[str, Any] = {}
    if not val_df.empty and "symbol" in val_df.columns:
        sub_v = val_df.loc[val_df["symbol"].astype(str).str.upper().isin({meta["yahoo_symbol"], meta["symbol"]})]
        if not sub_v.empty:
            validation_row = sub_v.iloc[0].to_dict()
            if str(validation_row.get("significant_gap_review", "")).lower() in {"true", "1"}:
                warnings.append({
                    "scope": "normalized",
                    "symbol": meta["yahoo_symbol"],
                    "issue": "SIGNIFICANT_GAP_REVIEW",
                    "severity": "WARNING",
                    "count": validation_row.get("missing_calendar_sessions_within_coverage", 0),
                    "details": validation_row.get("gap_review_reason", ""),
                })

    nifty_path = paths.processed_dir / "NIFTY50.csv"
    nifty = pd.DataFrame()
    if nifty_path.is_file():
        try:
            nifty = load_normalized_history(nifty_path, completed_through=cutoff)
        except Exception:
            nifty = pd.DataFrame()

    indicators_df = pd.DataFrame()
    breakout_sigs = pd.DataFrame()
    pullback_sigs = pd.DataFrame()
    price_error = ""
    latest_date = ""

    if not csv_path.is_file():
        price_error = f"Normalized OHLCV file not found for {meta['yahoo_symbol']}"
    else:
        try:
            if nifty.empty:
                raw_hist = load_normalized_history(csv_path, completed_through=cutoff)
                from indicators import calculate_indicators
                indicators_df = calculate_indicators(raw_hist, sort_by_date=True)
                price_error = "NIFTY50.csv unavailable; market regime and strategy signal history skipped."
            else:
                indicators_df = evaluate_symbol(
                    csv_path, nifty, STRATEGY_DEFAULTS, completed_through=cutoff
                )
                breakout_sigs = breakout_signals_from_frame(
                    indicators_df, meta["yahoo_symbol"], STRATEGY_DEFAULTS
                )
                pullback_sigs = pullback_signals_from_frame(
                    indicators_df, meta["yahoo_symbol"], STRATEGY_DEFAULTS
                )
            if not indicators_df.empty:
                latest_date = pd.Timestamp(indicators_df["Date"].max()).strftime("%Y-%m-%d")
        except Exception as exc:
            price_error = f"Failed to load history for {meta['yahoo_symbol']}: {exc}"

    fund_data = load_fundamental_universe(paths)
    fund_row: dict[str, Any] = {}
    if not fund_data["records"].empty:
        f_df = fund_data["records"]
        matched_f = f_df.loc[
            (f_df["symbol"] == meta["symbol"])
            | ((meta.get("isin") != "") & (f_df["isin"] == meta.get("isin")))
        ]
        if not matched_f.empty:
            fund_row = matched_f.iloc[0].to_dict()

    return {
        "meta": meta,
        "latest_trading_date": latest_date,
        "indicators": indicators_df,
        "breakout_signals": breakout_sigs,
        "pullback_signals": pullback_sigs,
        "fundamental": fund_row,
        "validation_row": validation_row,
        "warnings": warnings,
        "price_error": price_error,
    }


def build_manual_trade_plan(
    *,
    symbol: str,
    strategy: str,
    entry_reference: float,
    atr: float,
    stop_method: str,
    atr_multiplier: float,
    reward_risk_multiple: float,
    capital: float,
    cash: float,
    risk_per_trade: float,
    swing_low: float | None = None,
    ema20: float | None = None,
    breakout_level: float | None = None,
    sector: str = "",
    max_single_stock_allocation_pct: float = 100.0,
    max_sector_exposure_pct: float = 100.0,
    max_total_open_risk_pct: float = 100.0,
    cash_reserve_fraction: float = BACKTEST_DEFAULT_CONFIG.cash_reserve_fraction,
    existing_positions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compute a proposed trade plan and sizing strictly via trade_planning.py and backtest.costs."""
    plan_cfg = TradePlanConfig(
        stop_method=stop_method,
        atr_multiplier=float(atr_multiplier),
        reward_risk_multiple=float(reward_risk_multiple),
    )
    backtest_cfg = BacktestConfig(
        starting_capital=float(capital),
        risk_per_trade=float(risk_per_trade),
        cash_reserve_fraction=float(cash_reserve_fraction),
        reward_risk_multiple=float(reward_risk_multiple),
        stop_method=stop_method,
        max_single_stock_allocation_pct=float(max_single_stock_allocation_pct),
        max_sector_exposure_pct=float(max_sector_exposure_pct),
        max_total_open_risk_pct=float(max_total_open_risk_pct),
    )
    base_plan: TradePlan = calculate_trade_plan(
        symbol=symbol,
        strategy=strategy,
        entry_reference=entry_reference,
        atr=atr,
        config=plan_cfg,
        swing_low=swing_low,
        ema20=ema20,
        breakout_level=breakout_level,
    )
    sized: TradePlan = calculate_position_size(
        base_plan,
        capital=float(capital),
        risk_per_trade=float(risk_per_trade),
        cash=float(cash),
        backtest_config=backtest_cfg,
        existing_positions=existing_positions,
        sector=sector,
    )
    buy_costs = (
        transaction_costs("buy", sized.quantity, sized.entry_reference, backtest_cfg.cost)
        if sized.quantity > 0
        else {"total": 0.0, "brokerage": 0.0, "stt": 0.0, "stamp_duty": 0.0, "gst": 0.0, "dp_charge": 0.0}
    )
    sell_costs_at_target = (
        transaction_costs("sell", sized.quantity, sized.target_price, backtest_cfg.cost)
        if sized.quantity > 0 and math.isfinite(sized.target_price)
        else {"total": 0.0, "brokerage": 0.0, "stt": 0.0, "stamp_duty": 0.0, "gst": 0.0, "dp_charge": 0.0}
    )
    capital_required = sized.position_value + float(buy_costs["total"])
    exposure_pct = (sized.position_value / float(capital) * 100.0) if capital > 0 else 0.0
    risk_pct = (sized.estimated_risk / float(capital) * 100.0) if capital > 0 else 0.0

    rejection_reasons = []
    if not base_plan.is_valid() and base_plan.reason:
        rejection_reasons.append(base_plan.reason)
    if sized.reason:
        rejection_reasons.append(sized.reason)

    return {
        "plan": sized,
        "is_valid": sized.is_valid() and sized.quantity > 0 and not sized.reason,
        "proposed_entry": sized.entry_reference,
        "stop_loss": sized.stop_price,
        "target_price": sized.target_price,
        "risk_per_share": sized.initial_r,
        "recommended_quantity": sized.quantity,
        "capital_required": capital_required,
        "position_value": sized.position_value,
        "estimated_buy_costs": float(buy_costs["total"]),
        "estimated_round_trip_costs": float(buy_costs["total"] + sell_costs_at_target["total"]),
        "buy_cost_breakdown": buy_costs,
        "sell_cost_breakdown": sell_costs_at_target,
        "reward_risk_ratio": sized.reward_risk_multiple,
        "estimated_risk": sized.estimated_risk,
        "portfolio_exposure_pct": exposure_pct,
        "portfolio_risk_pct": risk_pct,
        "rejection_reasons": rejection_reasons,
    }


def load_simulated_historical_fills(
    paths: AppPaths,
    *,
    strategy: str | None = None,
    symbol: str | None = None,
) -> pd.DataFrame:
    """Load saved historical backtest fills from reports/*_trades.csv separately from live plans."""
    if not paths.reports_dir.is_dir():
        return pd.DataFrame()
    frames = []
    for csv_path in sorted(paths.reports_dir.glob("*_trades.csv")):
        df = _safe_read_csv(csv_path)
        if df.empty or "status" not in df.columns:
            continue
        fills = df.loc[df["status"].isin(["CLOSED", "OPEN_AT_END"])].copy()
        if fills.empty:
            continue
        fills["source_report"] = csv_path.name
        frames.append(fills)
    if not frames:
        return pd.DataFrame()
    combined = pd.concat(frames, ignore_index=True)
    if strategy and strategy != "ALL":
        combined = combined.loc[combined["strategy"] == strategy]
    if symbol and symbol != "ALL":
        combined = combined.loc[
            combined["symbol"].astype(str).str.upper().isin({symbol.upper(), f"{_normalize_symbol_key(symbol)}.NS"})
        ]
    if "entry_date" in combined.columns:
        combined = combined.sort_values(["entry_date", "symbol"], ascending=[False, True])
    return combined.reset_index(drop=True)


def _compute_backtest_extra_metrics(trades: pd.DataFrame) -> dict[str, float | None]:
    if trades.empty or "status" not in trades.columns:
        return {"average_r_multiple": None, "expectancy": None}
    closed = trades.loc[trades["status"] == "CLOSED"].copy()
    if closed.empty:
        return {"average_r_multiple": None, "expectancy": None}
    pnl = pd.to_numeric(closed["realized_net_pnl"], errors="coerce")
    expectancy = float(pnl.mean()) if pnl.notna().any() else None

    r_values = pd.Series(dtype=float)
    if "estimated_round_trip_risk" in closed.columns:
        risk = pd.to_numeric(closed["estimated_round_trip_risk"], errors="coerce")
        valid = pnl.notna() & risk.notna() & (risk > 0)
        if valid.any():
            r_values = pnl.loc[valid] / risk.loc[valid]
    if r_values.empty and {"entry_fill_price", "stop_price", "shares"}.issubset(closed.columns):
        entry = pd.to_numeric(closed["entry_fill_price"], errors="coerce")
        stop = pd.to_numeric(closed["stop_price"], errors="coerce")
        shares = pd.to_numeric(closed["shares"], errors="coerce")
        init_risk = (entry - stop) * shares
        valid = pnl.notna() & init_risk.notna() & (init_risk > 0)
        if valid.any():
            r_values = pnl.loc[valid] / init_risk.loc[valid]

    avg_r = float(r_values.mean()) if not r_values.empty else None
    return {"average_r_multiple": avg_r, "expectancy": expectancy}


def load_saved_baseline_backtests(paths: AppPaths) -> dict[str, Any]:
    """Load saved Phase 3/4 technical-development backtest reports if available."""
    comparison_path = paths.reports_dir / "strategy_comparison.csv"
    comparison = _safe_read_csv(comparison_path)
    return {
        "comparison": comparison,
        "available": not comparison.empty,
        "reports_dir": str(paths.reports_dir),
    }


def load_saved_run_detail(paths: AppPaths, strategy: str, atr_multiplier: float) -> dict[str, Any]:
    tag = f"{atr_multiplier:g}".replace(".", "_")
    stem = f"{strategy.lower()}_atr_{tag}"
    trades = _safe_read_csv(paths.reports_dir / f"{stem}_trades.csv")
    equity = _safe_read_csv(paths.reports_dir / f"{stem}_equity.csv")
    extra = _compute_backtest_extra_metrics(trades)
    return {
        "stem": stem,
        "trades": trades,
        "equity": equity,
        **extra,
    }


def run_on_demand_backtest(
    paths: AppPaths,
    *,
    strategy: str,
    mode: str,
    start_date: str,
    end_date: str,
    stop_method: str = "ATR",
    atr_multiplier: float = 2.0,
    reward_risk_multiple: float = 2.0,
    starting_capital: float = 1_000_000.0,
    risk_per_trade: float = 0.01,
    max_simultaneous_positions: int = 10,
    cash_reserve_fraction: float = 0.10,
    max_single_stock_allocation_pct: float = 100.0,
    max_sector_exposure_pct: float = 100.0,
    max_total_open_risk_pct: float = 100.0,
    symbols_subset: list[str] | None = None,
) -> dict[str, Any]:
    """Run an in-memory simulation via backtest.engine and backtest.portfolio without overwriting reports."""
    if strategy not in {"BREAKOUT", "PULLBACK"}:
        raise ValueError("strategy must be BREAKOUT or PULLBACK")
    if mode not in {"technical-development", "fundamental-qualified"}:
        raise ValueError("mode must be 'technical-development' or 'fundamental-qualified'")

    start_ts = pd.Timestamp(date.fromisoformat(start_date))
    end_ts = pd.Timestamp(date.fromisoformat(end_date))
    if start_ts > end_ts:
        raise ValueError("Start date cannot be after end date")

    config = BacktestConfig(
        starting_capital=float(starting_capital),
        risk_per_trade=float(risk_per_trade),
        max_simultaneous_positions=int(max_simultaneous_positions),
        cash_reserve_fraction=float(cash_reserve_fraction),
        atr_multipliers=(float(atr_multiplier),),
        reward_risk_multiple=float(reward_risk_multiple),
        stop_method=stop_method,
        max_single_stock_allocation_pct=float(max_single_stock_allocation_pct),
        max_sector_exposure_pct=float(max_sector_exposure_pct),
        max_total_open_risk_pct=float(max_total_open_risk_pct),
    )

    calendar_full, prepared_by_symbol, raw_rows, signal_frames, exclusions, data_warnings, cutoff = (
        load_backtest_inputs(
            processed_dir=paths.processed_dir,
            universe_file=paths.universe_file,
            end_date=end_ts.strftime("%Y-%m-%d"),
            min_history_sessions=STRATEGY_DEFAULTS.min_history_sessions,
        )
    )
    period = EvaluationPeriod("custom", start_ts, end_ts, "Dashboard Backtest")
    period_calendar = sessions_in_period(calendar_full, period)
    if not period_calendar:
        raise ValueError("No NSE trading sessions exist in the selected date range")

    parts = [p for p in signal_frames[strategy] if not p.empty]
    signals = (
        pd.concat(parts, ignore_index=True)
        if parts
        else pd.DataFrame(
            columns=[
                "date",
                "symbol",
                "entry_reference_price",
                "ATR14",
                "RSI14",
                "EMA20",
                "EMA50",
                "MACD",
                "relative_volume",
                "strategy",
            ]
        )
    )
    signals = signals_in_period(signals, period)

    if symbols_subset:
        allowed = {str(s).strip().upper() for s in symbols_subset}
        signals = signals.loc[signals["symbol"].astype(str).str.upper().isin(allowed)].copy()

    master = load_security_master(paths)
    sector_map = {
        str(r["yahoo_symbol"]): str(r.get("sector") or "")
        for r in master.to_dict("records")
    }
    isin_map = {
        str(r["yahoo_symbol"]): str(r.get("isin") or "")
        for r in master.to_dict("records")
    }

    limitations = [
        "Survivorship bias: current universe constituents do not reconstruct historical delistings.",
        "Corporate actions: local yfinance CSVs use auto_adjust=True without independent adjustment provenance.",
        "Execution: next-session Open only, conservative STOP_TARGET_AMBIGUOUS exit at stop, zero-volume bars non-executable.",
    ]

    qualified_symbols_count = None
    if mode == "fundamental-qualified":
        by_isin, by_symbol = _fundamental_lookup(paths.fundamental_db)
        qualified_syms = set()
        for sym in set(signals["symbol"].astype(str).unique()) | set(master["yahoo_symbol"].astype(str)):
            raw_sym = _normalize_symbol_key(sym)
            isin = isin_map.get(sym, "")
            status = by_isin.get(isin) or by_symbol.get(sym) or by_symbol.get(raw_sym) or "UNAVAILABLE"
            if status == QUALIFIED:
                qualified_syms.add(sym)
        qualified_symbols_count = len(qualified_syms)
        signals = signals.loc[signals["symbol"].isin(qualified_syms)].copy()
        limitations.insert(
            0,
            "Fundamental-qualified mode filters signals using latest fundamental_snapshots in SQLite; Screener/sample snapshots are not historical point-in-time series.",
        )

    if not signals.empty:
        # Enrich signal rows with stop-level fields from already-prepared frames so SWING_LOW / BREAKOUT_LEVEL work.
        swing_low_lookup: dict[tuple[str, pd.Timestamp], float] = {}
        breakout_lvl_lookup: dict[tuple[str, pd.Timestamp], float] = {}
        for sym, frame in prepared_by_symbol.items():
            if frame.empty:
                continue
            lows = pd.to_numeric(frame["Low"], errors="coerce").rolling(5, min_periods=1).min()
            dates = pd.to_datetime(frame["Date"], errors="coerce").dt.normalize()
            b_lvl = (
                pd.to_numeric(frame["PRIOR_20_SESSION_HIGH"], errors="coerce")
                if "PRIOR_20_SESSION_HIGH" in frame.columns
                else pd.Series(np.nan, index=frame.index)
            )
            for d_val, sl_val, bl_val in zip(dates, lows, b_lvl):
                if pd.notna(d_val):
                    swing_low_lookup[(sym, d_val)] = float(sl_val) if pd.notna(sl_val) else float("nan")
                    breakout_lvl_lookup[(sym, d_val)] = float(bl_val) if pd.notna(bl_val) else float("nan")

        sig_dates = pd.to_datetime(signals["date"], errors="coerce").dt.normalize()
        signals["stop_method"] = stop_method
        signals["reward_risk_multiple"] = float(reward_risk_multiple)
        signals["sector"] = [sector_map.get(str(s), "") for s in signals["symbol"]]
        signals["swing_low"] = [
            swing_low_lookup.get((str(s), d), float("nan"))
            for s, d in zip(signals["symbol"], sig_dates)
        ]
        signals["breakout_level"] = [
            breakout_lvl_lookup.get((str(s), d), float("nan"))
            for s, d in zip(signals["symbol"], sig_dates)
        ]

    trades, equity = simulate_portfolio(
        strategy,
        signals,
        prepared_by_symbol,
        raw_rows,
        period_calendar,
        float(atr_multiplier),
        config,
        exclusions[strategy],
        data_warnings,
    )
    summary = summarize_run(
        trades,
        equity,
        config.starting_capital,
        strategy,
        float(atr_multiplier),
    )
    extra = _compute_backtest_extra_metrics(trades)
    summary.update(extra)
    summary["mode"] = mode
    summary["stop_method"] = stop_method
    summary["reward_risk_multiple"] = float(reward_risk_multiple)
    summary["data_start_date"] = period_calendar[0].strftime("%Y-%m-%d")
    summary["data_end_date"] = period_calendar[-1].strftime("%Y-%m-%d")
    summary["candidate_signals"] = int(len(signals))
    summary["qualified_universe_count"] = qualified_symbols_count

    return {
        "summary": summary,
        "trades": trades,
        "equity": equity,
        "limitations": limitations,
        "data_source": str(paths.processed_dir),
    }


def get_data_status_report(paths: AppPaths, *, run_live_validation: bool = False) -> dict[str, Any]:
    """Aggregate OHLCV and fundamental data health, gaps, and ingestion timestamps."""
    market_rep = _market_reports_dir(paths)
    val_df = _safe_read_csv(market_rep / "normalized_data_validation.csv")
    dq_df = _safe_read_csv(market_rep / "data_quality_report.csv")
    if run_live_validation:
        idx_file = (
            paths.history_dir / "NIFTY50_NSE.csv"
            if (paths.history_dir / "NIFTY50_NSE.csv").is_file()
            else (paths.history_dir / "NIFTY50.csv")
        )
        uni_file = (
            market_rep / "_dq_universe.csv"
            if (market_rep / "_dq_universe.csv").is_file()
            else paths.universe_file
        )
        live_rows = run_data_quality_validate(
            universe_file=uni_file,
            history_dir=paths.history_dir,
            index_file=idx_file,
        )
        dq_df = pd.DataFrame(live_rows)

    latest_session, latest_source = _latest_nse_date(paths)
    val_stats = _validation_summary_counts(paths)

    missing_obs_total = 0
    invalid_ohlcv_total = 0
    duplicate_records_total = 0
    per_company_warnings = pd.DataFrame()

    if not val_df.empty:
        if "missing_calendar_sessions_within_coverage" in val_df.columns:
            missing_obs_total = int(
                pd.to_numeric(val_df["missing_calendar_sessions_within_coverage"], errors="coerce")
                .fillna(0)
                .sum()
            )
        if "invalid_rows" in val_df.columns:
            invalid_ohlcv_total += int(
                pd.to_numeric(val_df["invalid_rows"], errors="coerce").fillna(0).sum()
            )

    if not dq_df.empty and {"issue", "count"}.issubset(dq_df.columns):
        dq_counts = pd.to_numeric(dq_df["count"], errors="coerce").fillna(0)
        dup_mask = dq_df["issue"].isin({"DUPLICATE_DATE", "DUPLICATE_SYMBOL"})
        duplicate_records_total = int(dq_counts.loc[dup_mask].sum())
        invalid_mask = dq_df["issue"].isin({
            "MISSING_OHLCV",
            "NONFINITE_OHLCV",
            "NONPOSITIVE_PRICE",
            "NEGATIVE_VOLUME",
            "INVALID_OHLC_RELATIONSHIP",
            "INVALID_DATE",
        })
        invalid_ohlcv_total = max(invalid_ohlcv_total, int(dq_counts.loc[invalid_mask].sum()))
        per_company_warnings = dq_df.copy()

    last_ohlcv_validation_time = "Unavailable"
    val_file = market_rep / "normalized_data_validation.csv"
    if val_file.is_file():
        last_ohlcv_validation_time = datetime.fromtimestamp(
            val_file.stat().st_mtime, tz=timezone.utc
        ).strftime("%Y-%m-%d %H:%M:%S UTC")

    fund_source = "Unavailable"
    fund_snapshot_date = "Unavailable"
    fund_missing_fields_total = 0
    last_ingestion_time = "Unavailable"
    ingestion_runs = pd.DataFrame()

    if paths.fundamental_db.is_file():
        con = sqlite3.connect(paths.fundamental_db)
        try:
            has_snap = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='fundamental_snapshots'"
            ).fetchone()
            if has_snap:
                snaps = _latest_snapshots_frame(paths.fundamental_db)
                if not snaps.empty:
                    fund_snapshot_date = str(snaps["snapshot_timestamp"].max())
                    # Compare observed metrics per snapshot against core metric expectations.
                    cov = pd.to_numeric(snaps["data_coverage"], errors="coerce").fillna(0.0)
                    fund_missing_fields_total = int(((1.0 - cov) * 25.0).round().sum())
            has_filings = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='fundamental_filings'"
            ).fetchone()
            if has_filings:
                f_types = con.execute(
                    "SELECT DISTINCT filing_type FROM fundamental_filings WHERE COALESCE(filing_type, '') != ''"
                ).fetchall()
                if f_types:
                    fund_source = ", ".join(sorted(str(r[0]) for r in f_types))
                latest_ret = con.execute(
                    "SELECT MAX(retrieved_at_utc) FROM fundamental_filings"
                ).fetchone()[0]
                if latest_ret:
                    last_ingestion_time = str(latest_ret)
            has_ing = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ingestion_runs'"
            ).fetchone()
            if has_ing:
                ingestion_runs = pd.read_sql_query(
                    "SELECT run_id, run_time_utc, trade_date, status, new_bars, duplicate_bars, invalid_rows FROM ingestion_runs ORDER BY run_id DESC LIMIT 20",
                    con,
                )
                if not ingestion_runs.empty:
                    last_ingestion_time = str(ingestion_runs["run_time_utc"].iloc[0])
        except sqlite3.Error:
            pass
        finally:
            con.close()

    free_nse_reports = paths.data_dir / "free_nse" / "reports"
    price_basis_summary: dict[str, Any] = {}
    pb_sum_path = free_nse_reports / "price_basis_summary.json"
    if pb_sum_path.is_file():
        try:
            loaded_pb = json.loads(pb_sum_path.read_text(encoding="utf-8"))
            if isinstance(loaded_pb, dict):
                price_basis_summary = loaded_pb
        except Exception:
            price_basis_summary = {}
    price_basis_audit = _safe_read_csv(free_nse_reports / "price_basis_audit.csv")

    nse_index_path = paths.data_dir / "free_nse" / "unadjusted_history" / "NIFTY50_NSE.csv"
    yahoo_index_path = paths.data_dir / "free_nse" / "yahoo_index_fallback" / "NIFTY50_YAHOO.csv"
    nse_index_info = "Unavailable"
    if nse_index_path.is_file():
        idx_df = _safe_read_csv(nse_index_path)
        if not idx_df.empty and "Date" in idx_df.columns:
            nse_index_info = (
                f"Official NSE Index ({len(idx_df)} sessions through {idx_df['Date'].astype(str).max()})"
            )

    coverage_summary: dict[str, Any] = {}
    cov_sum_path = free_nse_reports / "security_coverage_summary.json"
    if cov_sum_path.is_file():
        try:
            loaded_cov = json.loads(cov_sum_path.read_text(encoding="utf-8"))
            if isinstance(loaded_cov, dict):
                coverage_summary = loaded_cov
        except Exception:
            coverage_summary = {}
    coverage_table = _safe_read_csv(free_nse_reports / "security_coverage_report.csv")

    if _is_free_nse_active(paths):
        ohlcv_source_label = (
            f"Official NSE CM-UDiFF / Legacy CM Bhavcopy ({paths.processed_dir}; "
            f"unadjusted store: {paths.history_dir}; legacy Yahoo kept separate)"
        )
    elif paths.processed_dir.is_dir():
        ohlcv_source_label = (
            f"Legacy Yahoo auto_adjust=True CSVs ({paths.processed_dir}, unverified provenance) | "
            f"Official NSE unadjusted store: {paths.data_dir / 'free_nse' / 'unadjusted_history'}"
        )
    else:
        ohlcv_source_label = "Unavailable"

    return {
        "ohlcv_source": ohlcv_source_label,
        "latest_trading_session": latest_session or "Unavailable",
        "latest_session_source": latest_source,
        "nse_official_index_status": nse_index_info,
        "yahoo_fallback_index_present": yahoo_index_path.is_file(),
        "valid_history_securities": val_stats["valid_history_count"],
        "insufficient_history_securities": val_stats["insufficient_history_count"],
        "missing_data_observations": missing_obs_total,
        "invalid_ohlcv_records": invalid_ohlcv_total,
        "duplicate_records": duplicate_records_total,
        "fundamental_source": fund_source,
        "fundamental_snapshot_date": fund_snapshot_date,
        "fundamental_fields_missing_estimate": fund_missing_fields_total,
        "last_ingestion_time": last_ingestion_time,
        "last_validation_time": last_ohlcv_validation_time,
        "validation_table": val_df,
        "per_company_warnings": per_company_warnings,
        "ingestion_runs": ingestion_runs,
        "price_basis_summary": price_basis_summary,
        "price_basis_audit": price_basis_audit,
        "coverage_summary": coverage_summary,
        "coverage_table": coverage_table,
    }


def get_automation_status(
    paths: AppPaths,
    *,
    check_windows_tasks: bool = True,
    stale_days: int = 120,
) -> dict[str, Any]:
    """Summarize Phase 6 job logs, locks, pending updates, stale snapshots, and Windows tasks."""
    free_nse_dir = paths.data_dir / "free_nse"
    log_dir = free_nse_dir / "logs"
    lock_dir = free_nse_dir / "locks"

    latest_jobs = load_latest_job_status(log_dir)
    history = load_job_history(log_dir, limit=25)

    pending_path = free_nse_dir / "pending_updates.json"
    pending_update: dict[str, Any] | None = None
    if pending_path.is_file():
        try:
            loaded = json.loads(pending_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                pending_update = loaded
        except Exception:
            pending_update = None

    proposal_path = free_nse_dir / "fundamental_proposal.json"
    proposal: dict[str, Any] | None = None
    if proposal_path.is_file():
        try:
            loaded = json.loads(proposal_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                proposal = loaded
        except Exception:
            proposal = None

    approved_path = free_nse_dir / "approved_fundamental_watchlist.json"
    approved_watchlist: dict[str, Any] | None = None
    if approved_path.is_file():
        try:
            loaded = json.loads(approved_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                approved_watchlist = loaded
        except Exception:
            approved_watchlist = None

    # Identify stale/missing fundamental snapshots without circularly importing quarterly_job at top level.
    from automation.quarterly_job import identify_stale_or_missing_companies

    stale_audit = identify_stale_or_missing_companies(paths, stale_days=stale_days)

    last_failed: dict[str, Any] | None = None
    for job_bucket in latest_jobs.values():
        if not isinstance(job_bucket, dict):
            continue
        candidate = job_bucket.get("last_failed")
        if isinstance(candidate, dict):
            if last_failed is None or str(candidate.get("completion_time_utc", "")) > str(
                last_failed.get("completion_time_utc", "")
            ):
                last_failed = candidate

    daily_success = (latest_jobs.get("daily_pipeline") or {}).get("last_successful") or {}
    scan_success = (latest_jobs.get("daily_scan") or {}).get("last_successful") or {}
    quarterly_success = (latest_jobs.get("quarterly_fundamentals") or {}).get("last_successful") or {}

    tasks = query_scheduled_task_status() if check_windows_tasks else []

    return {
        "last_market_data_update_time": daily_success.get("completion_time_utc") or "Not run yet",
        "last_successful_scan_time": scan_success.get("completion_time_utc") or "Not run yet",
        "last_fundamental_refresh_time": quarterly_success.get("completion_time_utc") or "Not run yet",
        "last_failed": last_failed,
        "pending_update": pending_update,
        "stale_snapshots_count": stale_audit["stale_count"],
        "missing_snapshots_count": stale_audit["missing_count"],
        "stale_audit": stale_audit,
        "proposal": proposal,
        "approved_watchlist": approved_watchlist,
        "scheduled_tasks": tasks,
        "recent_history": history,
        "locks": {
            "daily_pipeline": is_job_locked(lock_dir, "daily_pipeline"),
            "quarterly_fundamentals": is_job_locked(lock_dir, "quarterly_fundamentals"),
        },
    }

