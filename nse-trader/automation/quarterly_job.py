"""Phase 6 quarterly fundamental refresh workflow with staging and user-approval gate."""
from __future__ import annotations

from datetime import date, datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
import sys
from typing import Any

import pandas as pd
import requests

NSE_DIR = Path(__file__).resolve().parents[1]
if str(NSE_DIR) not in sys.path:
    sys.path.insert(0, str(NSE_DIR))

from app.services import (
    AppPaths,
    _latest_snapshots_frame,
    _normalize_symbol_key,
    default_paths,
    import_screener_csv_to_db,
    load_security_master,
)
from automation.locks import JobLock
from automation.logging_utils import JobRunRecord, write_job_run_log
from free_data_pipeline.registry import Registry
from fundamentals import (
    DISQUALIFIED,
    QUALIFIED,
    REVIEW,
    fetch_official_filing,
    generate_fundamental_snapshots,
    parse_xbrl_filing,
    sha256_file,
    store_filing,
)

NSE_RESULTS_API = "https://www.nseindia.com/api/corporates-financial-results"


def _staging_db_path(paths: AppPaths) -> Path:
    return paths.data_dir / "free_nse" / "staging_fundamentals.sqlite3"


def _proposal_path(paths: AppPaths) -> Path:
    return paths.data_dir / "free_nse" / "fundamental_proposal.json"


def _approved_watchlist_path(paths: AppPaths) -> Path:
    return paths.data_dir / "free_nse" / "approved_fundamental_watchlist.json"


def _is_stale_reporting_date(reporting_date: str, *, as_of: date, stale_days: int) -> tuple[bool, str]:
    text = str(reporting_date or "").strip()
    if not text:
        return True, "MISSING_REPORTING_DATE"
    try:
        rep_dt = date.fromisoformat(text[:10])
    except ValueError:
        return True, "INVALID_REPORTING_DATE"
    age = (as_of - rep_dt).days
    if age > stale_days:
        return True, f"STALE_REPORTING_PERIOD:{age}d>{stale_days}d"
    return False, ""


def identify_stale_or_missing_companies(
    paths: AppPaths,
    *,
    as_of: date | None = None,
    stale_days: int = 120,
) -> dict[str, Any]:
    """Identify companies in security master with missing or stale reporting periods."""
    ref_date = as_of or date.today()
    master = load_security_master(paths)
    snapshots = _latest_snapshots_frame(paths.fundamental_db)

    snap_by_isin: dict[str, dict[str, Any]] = {}
    snap_by_sym: dict[str, dict[str, Any]] = {}
    if not snapshots.empty:
        for row in snapshots.to_dict("records"):
            isin = str(row.get("isin") or "").strip().upper()
            sym = _normalize_symbol_key(row.get("symbol") or "")
            if isin:
                snap_by_isin[isin] = row
            if sym:
                snap_by_sym[sym] = row

    stale_list: list[dict[str, Any]] = []
    missing_list: list[dict[str, Any]] = []
    current_list: list[dict[str, Any]] = []

    for row in master.to_dict("records"):
        sym = _normalize_symbol_key(row.get("symbol") or "")
        isin = str(row.get("isin") or "").strip().upper()
        snap = snap_by_isin.get(isin) or snap_by_sym.get(sym)
        if not snap:
            missing_list.append({
                "symbol": sym,
                "isin": isin,
                "company_name": row.get("company_name", ""),
                "latest_reporting_date": "",
                "reason": "NO_FUNDAMENTAL_SNAPSHOT",
            })
            continue
        rep_date = str(snap.get("latest_reporting_date") or "").strip()
        is_stale, reason = _is_stale_reporting_date(rep_date, as_of=ref_date, stale_days=stale_days)
        entry = {
            "symbol": sym,
            "isin": isin,
            "company_name": row.get("company_name") or snap.get("company_name", ""),
            "latest_reporting_date": rep_date,
            "qualification_status": snap.get("qualification_status", REVIEW),
            "reason": reason,
        }
        if is_stale:
            stale_list.append(entry)
        else:
            current_list.append(entry)

    return {
        "as_of_date": ref_date.isoformat(),
        "stale_days_threshold": int(stale_days),
        "total_master": int(len(master)),
        "missing_count": len(missing_list),
        "stale_count": len(stale_list),
        "up_to_date_count": len(current_list),
        "missing_companies": missing_list,
        "stale_companies": stale_list,
        "up_to_date_companies": current_list,
    }


def _existing_filing_hashes(db_path: Path) -> set[str]:
    if not db_path.is_file():
        return set()
    con = sqlite3.connect(db_path)
    try:
        has_table = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='fundamental_filings'"
        ).fetchone()
        if not has_table:
            return set()
        rows = con.execute(
            "SELECT source_sha256 FROM fundamental_filings WHERE COALESCE(source_sha256, '') != ''"
        ).fetchall()
        return {str(r[0]).lower() for r in rows}
    except sqlite3.Error:
        return set()
    finally:
        con.close()


def _prepare_staging_db(
    source_db: Path,
    staging_db: Path,
    master: pd.DataFrame,
    *,
    universe_file: Path | None = None,
) -> None:
    staging_db.parent.mkdir(parents=True, exist_ok=True)
    staging_db.unlink(missing_ok=True)

    target_records: dict[str, dict[str, Any]] = {}
    if universe_file and universe_file.is_file():
        try:
            uni = pd.read_csv(universe_file, dtype=str)
            for row in uni.to_dict("records"):
                isin = str(row.get("ISIN Code") or "").strip().upper()
                sym = _normalize_symbol_key(row.get("Symbol") or row.get("Yahoo Symbol") or "")
                if isin and sym:
                    target_records[isin] = {
                        "isin": isin,
                        "symbol": sym,
                        "company_name": str(row.get("Company Name") or "").strip(),
                        "series": str(row.get("Series") or "EQ").strip().upper(),
                        "segment": "MAIN_BOARD",
                        "source": universe_file.name,
                    }
        except Exception:
            pass
    if not target_records:
        for row in master.to_dict("records"):
            isin = str(row.get("isin") or "").strip().upper()
            sym = _normalize_symbol_key(row.get("symbol") or "")
            if isin and sym:
                target_records[isin] = row

    registry = Registry(staging_db)
    try:
        today_iso = date.today().isoformat()
        if source_db.is_file():
            src = sqlite3.connect(source_db)
            try:
                fund_isins: set[str] = set()
                for tbl in ("fundamental_filings", "fundamental_snapshots"):
                    has_tbl = src.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                        (tbl,),
                    ).fetchone()
                    if has_tbl:
                        for (val,) in src.execute(
                            f"SELECT DISTINCT isin FROM {tbl} WHERE COALESCE(isin, '') != ''"
                        ).fetchall():
                            fund_isins.add(str(val).strip().upper())

                allowed_isins = set(target_records.keys()) | fund_isins
                has_sec = src.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='securities'"
                ).fetchone()
                if has_sec:
                    for row in src.execute(
                        """
                        SELECT isin, symbol, company_name, exchange_segment, series,
                               security_type, listing_status, suspended, mapping_status,
                               segment, source, effective_date, last_update_date
                        FROM securities
                        """
                    ).fetchall():
                        isin_val = str(row[0] or "").strip().upper()
                        if allowed_isins and isin_val not in allowed_isins:
                            continue
                        registry.upsert_security({
                            "isin": isin_val,
                            "symbol": row[1],
                            "company_name": row[2],
                            "exchange_segment": row[3],
                            "series": row[4],
                            "security_type": row[5],
                            "listing_status": row[6],
                            "suspended": row[7],
                            "mapping_status": row[8],
                            "segment": row[9],
                            "source": row[10],
                            "effective_date": row[11],
                            "last_update_date": row[12],
                        })

                has_bars = src.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='daily_bars'"
                ).fetchone()
                if has_bars:
                    for row in src.execute(
                        """
                        SELECT isin, trade_date, symbol, series, open, high, low, close,
                               volume, turnover, source_sha256, source_filename, adjusted
                        FROM daily_bars
                        """
                    ).fetchall():
                        isin_val = str(row[0] or "").strip().upper()
                        if allowed_isins and isin_val not in allowed_isins:
                            continue
                        registry.connection.execute(
                            """
                            INSERT OR REPLACE INTO daily_bars (
                                isin, trade_date, symbol, series, open, high, low, close,
                                volume, turnover, source_sha256, source_filename, adjusted
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            row,
                        )

                for tbl, cols in (
                    (
                        "fundamental_filings",
                        15,
                    ),
                    (
                        "fundamental_observations",
                        9,
                    ),
                    (
                        "fundamental_snapshots",
                        16,
                    ),
                ):
                    has_tbl = src.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                        (tbl,),
                    ).fetchone()
                    if has_tbl:
                        placeholders = ", ".join(["?"] * cols)
                        for row in src.execute(f"SELECT * FROM {tbl}").fetchall():
                            registry.connection.execute(
                                f"INSERT OR REPLACE INTO {tbl} VALUES ({placeholders})",
                                row,
                            )
            finally:
                src.close()

        existing_isins = {
            str(r[0]).upper()
            for r in registry.connection.execute("SELECT isin FROM securities").fetchall()
        }
        for isin, row in target_records.items():
            sym = _normalize_symbol_key(row.get("symbol") or "")
            if not isin or not sym or isin in existing_isins:
                continue
            registry.upsert_security({
                "isin": isin,
                "symbol": sym,
                "company_name": str(row.get("company_name") or "").strip(),
                "exchange_segment": "NSE",
                "series": str(row.get("series") or "EQ").strip().upper(),
                "security_type": "EQUITY",
                "listing_status": "LISTED",
                "suspended": 0,
                "mapping_status": "ISIN_VERIFIED",
                "segment": str(row.get("segment") or "MAIN_BOARD").strip(),
                "source": str(row.get("source") or "master"),
                "effective_date": today_iso,
                "last_update_date": today_iso,
            })
            existing_isins.add(isin)
        registry.connection.commit()
    finally:
        registry.close()


def _detect_local_xbrl_filings(
    filings_dir: Path,
    master: pd.DataFrame,
    known_hashes: set[str],
) -> list[dict[str, Any]]:
    if not filings_dir.is_dir():
        return []
    by_sym = {_normalize_symbol_key(r["symbol"]): r for r in master.to_dict("records") if r.get("symbol")}
    candidates: list[dict[str, Any]] = []
    for path in sorted(filings_dir.iterdir()):
        if not path.is_file() or path.suffix.lower() not in {".xml", ".xbrl", ".zip"}:
            continue
        digest = sha256_file(path)
        if digest.lower() in known_hashes:
            continue
        stem_tokens = re.split(r"[_\-\s.]+", path.stem.upper())
        matched_meta = None
        for token in stem_tokens:
            if token in by_sym:
                matched_meta = by_sym[token]
                break
        candidates.append({
            "path": path,
            "sha256": digest,
            "symbol": matched_meta["symbol"] if matched_meta else (stem_tokens[0] if stem_tokens else ""),
            "isin": matched_meta["isin"] if matched_meta else "",
            "company_name": matched_meta["company_name"] if matched_meta else "",
            "mapped": matched_meta is not None,
            "consolidated": "CONSOLIDATED" in path.stem.upper(),
            "filing_type": "ANNUAL" if "ANNUAL" in path.stem.upper() else "QUARTERLY",
            "publication_timestamp": datetime.fromtimestamp(
                path.stat().st_mtime, tz=timezone.utc
            ).isoformat(),
            "source_url": f"local://{path.name}",
        })
    return candidates


def _fetch_nse_api_filings(
    symbols: list[str],
    archive_dir: Path,
    master: pd.DataFrame,
    known_hashes: set[str],
    *,
    http_session: requests.Session | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    session = http_session or requests.Session()
    headers = {
        "User-Agent": "Mozilla/5.0 NSE fundamental research pipeline",
        "Accept": "application/json,*/*",
        "Referer": "https://www.nseindia.com/",
    }
    by_sym = {_normalize_symbol_key(r["symbol"]): r for r in master.to_dict("records") if r.get("symbol")}
    imported_candidates: list[dict[str, Any]] = []
    fetch_errors: list[dict[str, str]] = []

    for sym in symbols:
        clean_sym = _normalize_symbol_key(sym)
        meta = by_sym.get(clean_sym, {})
        try:
            resp = session.get(
                NSE_RESULTS_API,
                params={"index": "equities", "symbol": clean_sym},
                headers=headers,
                timeout=30,
            )
            if not resp.ok:
                fetch_errors.append({"symbol": clean_sym, "reason": f"HTTP_{resp.status_code}"})
                continue
            items = resp.json()
            if not isinstance(items, list) or not items:
                continue
            for item in items[:2]:
                xbrl_url = str(item.get("xbrl") or "").strip()
                if not xbrl_url.startswith("https://") or xbrl_url.endswith("/-"):
                    continue
                archived = fetch_official_filing(xbrl_url, archive_dir, session=session)
                if archived["sha256"].lower() in known_hashes:
                    continue
                known_hashes.add(archived["sha256"].lower())
                imported_candidates.append({
                    "path": Path(archived["archived_path"]),
                    "sha256": archived["sha256"],
                    "symbol": clean_sym,
                    "isin": meta.get("isin") or str(item.get("isin") or "").upper(),
                    "company_name": meta.get("company_name") or str(item.get("companyName") or ""),
                    "mapped": bool(meta),
                    "consolidated": str(item.get("consolidated") or "").lower() == "consolidated",
                    "filing_type": "ANNUAL" if "annual" in str(item.get("period") or "").lower() else "QUARTERLY",
                    "publication_timestamp": str(item.get("broadCastDate") or item.get("filingDate") or ""),
                    "source_url": xbrl_url,
                })
        except Exception as exc:
            fetch_errors.append({"symbol": clean_sym, "reason": f"{type(exc).__name__}: {exc}"})
    return imported_candidates, fetch_errors


def _compare_snapshots(
    previous_df: pd.DataFrame,
    proposed_df: pd.DataFrame,
    *,
    as_of: date,
    stale_days: int,
) -> dict[str, Any]:
    prev_map: dict[str, dict[str, Any]] = {}
    if not previous_df.empty:
        for row in previous_df.to_dict("records"):
            key = str(row.get("isin") or _normalize_symbol_key(row.get("symbol") or "")).upper()
            if key:
                prev_map[key] = row

    prop_map: dict[str, dict[str, Any]] = {}
    if not proposed_df.empty:
        for row in proposed_df.to_dict("records"):
            key = str(row.get("isin") or _normalize_symbol_key(row.get("symbol") or "")).upper()
            if key:
                prop_map[key] = row

    prev_qualified = {
        k for k, v in prev_map.items() if v.get("qualification_status") == QUALIFIED
    }
    prop_qualified = {
        k for k, v in prop_map.items() if v.get("qualification_status") == QUALIFIED
    }

    additions = sorted(
        (
            {
                "isin": k,
                "symbol": _normalize_symbol_key(prop_map[k].get("symbol") or ""),
                "company_name": prop_map[k].get("company_name", ""),
                "fundamental_score": prop_map[k].get("fundamental_score", ""),
                "financial_category": prop_map[k].get("financial_category", ""),
            }
            for k in (prop_qualified - prev_qualified)
        ),
        key=lambda x: x["symbol"],
    )
    removals = sorted(
        (
            {
                "isin": k,
                "symbol": _normalize_symbol_key(
                    (prop_map.get(k) or prev_map[k]).get("symbol") or ""
                ),
                "company_name": (prop_map.get(k) or prev_map[k]).get("company_name", ""),
                "previous_status": QUALIFIED,
                "new_status": (prop_map.get(k) or {}).get("qualification_status", "REMOVED"),
                "reason_codes": (prop_map.get(k) or {}).get("reason_codes", ""),
            }
            for k in (prev_qualified - prop_qualified)
        ),
        key=lambda x: x["symbol"],
    )

    review_companies = []
    stale_companies = []
    for k, row in sorted(prop_map.items()):
        sym = _normalize_symbol_key(row.get("symbol") or "")
        status = row.get("qualification_status", REVIEW)
        if status == REVIEW:
            review_companies.append({
                "isin": k,
                "symbol": sym,
                "company_name": row.get("company_name", ""),
                "reason_codes": row.get("reason_codes", ""),
            })
        is_stale, reason = _is_stale_reporting_date(
            str(row.get("latest_reporting_date") or ""),
            as_of=as_of,
            stale_days=stale_days,
        )
        if is_stale:
            stale_companies.append({
                "isin": k,
                "symbol": sym,
                "company_name": row.get("company_name", ""),
                "latest_reporting_date": row.get("latest_reporting_date", ""),
                "stale_reason": reason,
            })

    proposed_qualified_list = sorted(
        (
            {
                "isin": k,
                "symbol": _normalize_symbol_key(prop_map[k].get("symbol") or ""),
                "company_name": prop_map[k].get("company_name", ""),
                "financial_category": prop_map[k].get("financial_category", ""),
                "fundamental_score": prop_map[k].get("fundamental_score", ""),
                "latest_reporting_date": prop_map[k].get("latest_reporting_date", ""),
            }
            for k in prop_qualified
        ),
        key=lambda x: x["symbol"],
    )

    return {
        "previous_counts": {
            s: int(sum(1 for v in prev_map.values() if v.get("qualification_status") == s))
            for s in (QUALIFIED, REVIEW, DISQUALIFIED)
        },
        "proposed_counts": {
            s: int(sum(1 for v in prop_map.values() if v.get("qualification_status") == s))
            for s in (QUALIFIED, REVIEW, DISQUALIFIED)
        },
        "additions": additions,
        "removals": removals,
        "review_companies": review_companies,
        "stale_companies": stale_companies,
        "proposed_qualified_universe": proposed_qualified_list,
    }


def _preserve_previous_valid_snapshots(
    staging_db: Path,
    previous_df: pd.DataFrame,
    newly_updated_keys: set[str],
    *,
    as_of: date,
    stale_days: int,
) -> int:
    """Keep previous valid snapshot metrics if a company had no new filing during refresh."""
    if previous_df.empty:
        return 0
    preserved_count = 0
    con = sqlite3.connect(staging_db)
    try:
        for row in previous_df.to_dict("records"):
            isin = str(row.get("isin") or "").strip().upper()
            sym = _normalize_symbol_key(row.get("symbol") or "")
            if isin in newly_updated_keys or sym in newly_updated_keys:
                continue
            current = con.execute(
                """
                SELECT snapshot_id, fundamental_score, qualification_status, latest_reporting_date, reason_codes
                FROM fundamental_snapshots
                WHERE isin=?
                ORDER BY snapshot_timestamp DESC
                LIMIT 1
                """,
                (isin,),
            ).fetchone()
            if not current:
                continue
            prev_rep = str(row.get("latest_reporting_date") or "").strip()
            is_stale, stale_reason = _is_stale_reporting_date(
                prev_rep, as_of=as_of, stale_days=stale_days
            )
            reasons = [r for r in str(current[4] or "").split(";") if r]
            if is_stale and "STALE_FINANCIAL_DATA" not in reasons:
                reasons.append("STALE_FINANCIAL_DATA")
            # Preserve prior valid fundamental_score, status, and reporting date.
            con.execute(
                """
                UPDATE fundamental_snapshots
                SET fundamental_score=?,
                    category_score=?,
                    qualification_status=?,
                    data_coverage=?,
                    latest_reporting_date=?,
                    latest_publication_timestamp=?,
                    reason_codes=?
                WHERE snapshot_id=?
                """,
                (
                    str(row.get("fundamental_score") or current[1]),
                    str(row.get("category_score") or ""),
                    str(row.get("qualification_status") or current[2]),
                    str(row.get("data_coverage") or "0"),
                    prev_rep or str(current[3] or ""),
                    str(row.get("latest_publication_timestamp") or ""),
                    ";".join(reasons),
                    current[0],
                ),
            )
            preserved_count += 1
        con.commit()
    finally:
        con.close()
    return preserved_count


def run_quarterly_refresh(
    paths: AppPaths | None = None,
    *,
    filings_dir: str | Path | None = None,
    screener_csv: str | Path | None = None,
    fetch_nse: bool = False,
    target_symbols: list[str] | None = None,
    stale_days: int = 120,
    as_of_date: str | None = None,
    http_session: requests.Session | None = None,
) -> dict[str, Any]:
    """Run quarterly fundamental refresh into staging and prepare approval proposal."""
    active = paths or default_paths()
    free_nse_dir = active.data_dir / "free_nse"
    log_dir = free_nse_dir / "logs"
    lock_dir = free_nse_dir / "locks"
    staging_db = _staging_db_path(active)
    proposal_file = _proposal_path(active)
    ref_date = date.fromisoformat(as_of_date) if as_of_date else date.today()

    with JobLock(lock_dir, "quarterly_fundamentals"):
        run = JobRunRecord(
            job_name="quarterly_fundamentals",
            data_source="NSE_XBRL_AND_SCREENER_CSV",
            trading_date=ref_date.isoformat(),
        )
        try:
            master = load_security_master(active)
            previous_df = _latest_snapshots_frame(active.fundamental_db)
            stale_audit = identify_stale_or_missing_companies(
                active, as_of=ref_date, stale_days=stale_days
            )

            _prepare_staging_db(
                active.fundamental_db,
                staging_db,
                master,
                universe_file=active.universe_file,
            )
            known_hashes = _existing_filing_hashes(staging_db)

            candidates: list[dict[str, Any]] = []
            fetch_errors: list[dict[str, str]] = []
            if filings_dir:
                candidates.extend(
                    _detect_local_xbrl_filings(Path(filings_dir), master, known_hashes)
                )
            if fetch_nse:
                syms = target_symbols or [
                    item["symbol"]
                    for item in (stale_audit["missing_companies"] + stale_audit["stale_companies"])
                ]
                fetched, f_errors = _fetch_nse_api_filings(
                    syms,
                    free_nse_dir / "xbrl_archive",
                    master,
                    known_hashes,
                    http_session=http_session,
                )
                candidates.extend(fetched)
                fetch_errors.extend(f_errors)

            imported_filings = 0
            unmapped_filings: list[dict[str, str]] = []
            filing_errors: list[dict[str, str]] = list(fetch_errors)
            newly_updated_keys: set[str] = set()
            source_hashes: dict[str, str] = {}

            for item in candidates:
                if not item.get("mapped"):
                    unmapped_filings.append({
                        "symbol": str(item.get("symbol") or ""),
                        "file": Path(item["path"]).name,
                        "reason": "COMPANY_NOT_IN_SECURITY_MASTER",
                    })
                    continue
                try:
                    parsed = parse_xbrl_filing(
                        item["path"],
                        isin=str(item.get("isin") or ""),
                        symbol=str(item.get("symbol") or ""),
                        company_name=str(item.get("company_name") or ""),
                        filing_type=str(item.get("filing_type") or "QUARTERLY"),
                        consolidated=bool(item.get("consolidated")),
                        publication_timestamp=str(item.get("publication_timestamp") or ""),
                        source_url=str(item.get("source_url") or ""),
                    )
                    store_filing(staging_db, parsed)
                    imported_filings += 1
                    newly_updated_keys.add(str(item.get("isin") or "").upper())
                    newly_updated_keys.add(_normalize_symbol_key(item.get("symbol") or ""))
                    source_hashes[Path(item["path"]).name] = str(item["sha256"])
                except Exception as exc:
                    filing_errors.append({
                        "symbol": str(item.get("symbol") or ""),
                        "reason": f"{type(exc).__name__}: {exc}",
                    })

            screener_report = None
            if screener_csv:
                screener_path = Path(screener_csv)
                screener_report = import_screener_csv_to_db(
                    screener_path,
                    filename=screener_path.name,
                    db_path=staging_db,
                    universe_file=active.universe_file,
                    source_url="Manual Screener CSV quarterly upload",
                )
                source_hashes[screener_path.name] = sha256_file(screener_path)
                # Mark symbols from screener CSV as updated so their new metrics trigger rescoring.
                parsed_scr = pd.read_csv(screener_path, dtype=str)
                for col in parsed_scr.columns:
                    if "nse code" in col.lower() or col.strip().lower() in {"symbol", "ticker"}:
                        for sym in parsed_scr[col].dropna():
                            newly_updated_keys.add(_normalize_symbol_key(sym))
                        break

            snapshot_summary = generate_fundamental_snapshots(
                staging_db,
                snapshot_timestamp=datetime.now(timezone.utc).isoformat(),
            )
            preserved_count = _preserve_previous_valid_snapshots(
                staging_db,
                previous_df,
                newly_updated_keys,
                as_of=ref_date,
                stale_days=stale_days,
            )

            proposed_df = _latest_snapshots_frame(staging_db)
            comparison = _compare_snapshots(
                previous_df,
                proposed_df,
                as_of=ref_date,
                stale_days=stale_days,
            )

            proposal_payload = {
                "proposal_id": run.run_id,
                "approval_status": "PENDING_APPROVAL",
                "created_at_utc": datetime.now(timezone.utc).isoformat(),
                "as_of_date": ref_date.isoformat(),
                "stale_days_threshold": int(stale_days),
                "staging_db_path": str(staging_db),
                "target_db_path": str(active.journal_db),
                "snapshot_timestamp": snapshot_summary["snapshot_timestamp"],
                "imported_xbrl_filings": imported_filings,
                "screener_import": screener_report,
                "unmapped_filings": unmapped_filings,
                "filing_errors": filing_errors,
                "preserved_stale_snapshots": preserved_count,
                "stale_audit_summary": {
                    "missing_count": stale_audit["missing_count"],
                    "stale_count": stale_audit["stale_count"],
                    "up_to_date_count": stale_audit["up_to_date_count"],
                },
                "comparison": comparison,
            }
            proposal_file.parent.mkdir(parents=True, exist_ok=True)
            tmp_prop = proposal_file.with_suffix(".json.tmp")
            tmp_prop.write_text(
                json.dumps(proposal_payload, indent=2, sort_keys=True, default=str),
                encoding="utf-8",
            )
            tmp_prop.replace(proposal_file)

            logged = run.finish(
                "PROPOSED_AWAITING_APPROVAL",
                files_processed=imported_filings + (1 if screener_report else 0),
                securities_processed=int(len(proposed_df)),
                success_count=imported_filings + (screener_report["mapped_count"] if screener_report else 0),
                failure_count=len(filing_errors) + len(unmapped_filings),
                source_hashes=source_hashes,
                details={
                    "proposal_id": run.run_id,
                    "additions": len(comparison["additions"]),
                    "removals": len(comparison["removals"]),
                    "review_count": len(comparison["review_companies"]),
                    "stale_count": len(comparison["stale_companies"]),
                    "preserved_stale_snapshots": preserved_count,
                },
            )
            write_job_run_log(log_dir, logged)
            return {
                "status": "PROPOSED_AWAITING_APPROVAL",
                "proposal": proposal_payload,
                "job_record": logged,
            }
        except Exception as exc:
            failed = run.finish("FAILED", error_details=f"{type(exc).__name__}: {exc}")
            write_job_run_log(log_dir, failed)
            return {
                "status": "FAILED",
                "error": str(exc),
                "job_record": failed,
            }


def load_fundamental_proposal(paths: AppPaths | None = None) -> dict[str, Any] | None:
    active = paths or default_paths()
    prop_file = _proposal_path(active)
    if not prop_file.is_file():
        return None
    try:
        data = json.loads(prop_file.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def load_approved_fundamental_watchlist(paths: AppPaths | None = None) -> dict[str, Any] | None:
    active = paths or default_paths()
    wl_file = _approved_watchlist_path(active)
    if not wl_file.is_file():
        return None
    try:
        data = json.loads(wl_file.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def approve_proposed_universe(
    paths: AppPaths | None = None,
    *,
    target_db: str | Path | None = None,
    approver_note: str = "Approved via local Phase 6 workflow",
) -> dict[str, Any]:
    """Promote the staged quarterly fundamental proposal after explicit user approval."""
    active = paths or default_paths()
    prop_file = _proposal_path(active)
    proposal = load_fundamental_proposal(active)
    if not proposal:
        raise ValueError("No pending fundamental proposal found")
    if proposal.get("approval_status") == "REJECTED":
        raise ValueError("Proposal was rejected; run a new quarterly refresh before approving")

    staging_db = Path(proposal["staging_db_path"])
    if not staging_db.is_file():
        raise FileNotFoundError(f"Staging fundamental DB missing: {staging_db}")

    dest_db = Path(target_db) if target_db else active.journal_db
    dest_db.parent.mkdir(parents=True, exist_ok=True)
    dest_reg = Registry(dest_db)
    src_con = sqlite3.connect(staging_db)
    try:
        for row in src_con.execute(
            """
            SELECT isin, symbol, company_name, exchange_segment, series, security_type,
                   listing_status, suspended, mapping_status, segment, source,
                   effective_date, last_update_date
            FROM securities
            """
        ).fetchall():
            dest_reg.upsert_security({
                "isin": row[0],
                "symbol": row[1],
                "company_name": row[2],
                "exchange_segment": row[3],
                "series": row[4],
                "security_type": row[5],
                "listing_status": row[6],
                "suspended": row[7],
                "mapping_status": row[8],
                "segment": row[9],
                "source": row[10],
                "effective_date": row[11],
                "last_update_date": row[12],
            })

        for row in src_con.execute(
            """
            SELECT filing_id, isin, symbol, company_name, filing_type,
                   reporting_period_start, reporting_period_end, publication_timestamp,
                   filing_revised, consolidated, source_url, retrieved_at_utc,
                   source_sha256, source_filename, validation_status
            FROM fundamental_filings
            """
        ).fetchall():
            dest_reg.connection.execute(
                """
                INSERT INTO fundamental_filings VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(filing_id) DO UPDATE SET
                    publication_timestamp=excluded.publication_timestamp,
                    validation_status=excluded.validation_status
                """,
                row,
            )

        for row in src_con.execute(
            """
            SELECT filing_id, metric, value, unit, reporting_period_start,
                   reporting_period_end, publication_timestamp, source_value, validation_status
            FROM fundamental_observations
            """
        ).fetchall():
            dest_reg.connection.execute(
                """
                INSERT INTO fundamental_observations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(filing_id, metric) DO UPDATE SET
                    value=excluded.value,
                    unit=excluded.unit,
                    validation_status=excluded.validation_status
                """,
                row,
            )

        for row in src_con.execute(
            """
            SELECT snapshot_id, snapshot_timestamp, isin, symbol, company_name, sector,
                   financial_category, market_cap_classification, fundamental_score,
                   category_score, qualification_status, data_coverage,
                   latest_reporting_date, latest_publication_timestamp,
                   reason_codes, source_references
            FROM fundamental_snapshots
            """
        ).fetchall():
            dest_reg.connection.execute(
                """
                INSERT INTO fundamental_snapshots VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(snapshot_id) DO UPDATE SET
                    fundamental_score=excluded.fundamental_score,
                    category_score=excluded.category_score,
                    qualification_status=excluded.qualification_status,
                    latest_reporting_date=excluded.latest_reporting_date,
                    reason_codes=excluded.reason_codes
                """,
                row,
            )
        dest_reg.connection.commit()
    finally:
        src_con.close()
        dest_reg.close()

    approved_at = datetime.now(timezone.utc).isoformat()
    approved_watchlist = {
        "proposal_id": proposal["proposal_id"],
        "approved_at_utc": approved_at,
        "approver_note": approver_note,
        "snapshot_timestamp": proposal["snapshot_timestamp"],
        "db_path": str(dest_db),
        "counts": proposal["comparison"]["proposed_counts"],
        "qualified_universe": proposal["comparison"]["proposed_qualified_universe"],
    }
    wl_file = _approved_watchlist_path(active)
    wl_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_wl = wl_file.with_suffix(".json.tmp")
    tmp_wl.write_text(json.dumps(approved_watchlist, indent=2, sort_keys=True), encoding="utf-8")
    tmp_wl.replace(wl_file)

    proposal["approval_status"] = "APPROVED"
    proposal["approved_at_utc"] = approved_at
    proposal["approver_note"] = approver_note
    tmp_prop = prop_file.with_suffix(".json.tmp")
    tmp_prop.write_text(json.dumps(proposal, indent=2, sort_keys=True, default=str), encoding="utf-8")
    tmp_prop.replace(prop_file)
    return approved_watchlist


def reject_proposed_universe(
    paths: AppPaths | None = None,
    *,
    reason: str = "Rejected by user",
) -> dict[str, Any]:
    active = paths or default_paths()
    prop_file = _proposal_path(active)
    proposal = load_fundamental_proposal(active)
    if not proposal:
        raise ValueError("No pending fundamental proposal found")
    proposal["approval_status"] = "REJECTED"
    proposal["rejected_at_utc"] = datetime.now(timezone.utc).isoformat()
    proposal["rejection_reason"] = reason
    tmp_prop = prop_file.with_suffix(".json.tmp")
    tmp_prop.write_text(json.dumps(proposal, indent=2, sort_keys=True, default=str), encoding="utf-8")
    tmp_prop.replace(prop_file)
    return proposal
