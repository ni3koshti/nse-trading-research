"""Phase 6 tests for daily/quarterly NSE automation, scheduling, locks, and logging."""
from __future__ import annotations

import csv
from datetime import date, datetime
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

import numpy as np
import pandas as pd
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
NSE_DIR = ROOT / "nse-trader"
if str(NSE_DIR) not in sys.path:
    sys.path.insert(0, str(NSE_DIR))

from app.services import AppPaths, default_paths, execute_swing_scan, get_automation_status, get_data_status_report
from automation.daily_job import (
    NSE_INDEX_BASIS,
    NSE_UNADJUSTED_BASIS,
    import_official_nifty_index,
    run_daily_workflow,
)
from automation.locks import JobLock, JobLockError
from automation.logging_utils import load_job_history, redact_secrets, write_job_run_log
from automation.quarterly_job import (
    approve_proposed_universe,
    load_approved_fundamental_watchlist,
    load_fundamental_proposal,
    reject_proposed_universe,
    run_quarterly_refresh,
)
from automation.scheduler import (
    TaskScheduleConfig,
    build_quarterly_task_xml,
    build_task_definitions,
    next_quarterly_run_dates,
)
from free_data_pipeline.pipeline import sha256_file
from free_data_pipeline.registry import Registry
from fundamentals import generate_fundamental_snapshots, parse_xbrl_filing, store_filing
from normalize_data import run_normalization


BHAVCOPY_FIXTURE = (
    NSE_DIR / "paper_trading" / "tests" / "fixtures" / "BhavCopy_NSE_CM_0_0_0_20261204_F_0000.csv.zip"
)
OFFICIAL_NIFTY_FIXTURE = (
    NSE_DIR / "paper_trading" / "tests" / "fixtures" / "official_nse_nifty50_2025-12-07_to_2026-12-07.csv"
)
PHASE21_DB_FIXTURE = NSE_DIR / "data" / "fundamental_validation" / "phase21.sqlite3"

XBRL_GOOD = """<?xml version="1.0" encoding="UTF-8"?>
<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance"
 xmlns:test="http://example.test/2026">
 <xbrli:context id="annual">
  <xbrli:period><xbrli:startDate>2025-04-01</xbrli:startDate><xbrli:endDate>2026-03-31</xbrli:endDate></xbrli:period>
 </xbrli:context>
 <test:RevenueFromOperations contextRef="annual" unitRef="INR">2500</test:RevenueFromOperations>
 <test:ProfitLossFromOperatingActivities contextRef="annual" unitRef="INR">500</test:ProfitLossFromOperatingActivities>
 <test:NetProfitLossForThePeriod contextRef="annual" unitRef="INR">350</test:NetProfitLossForThePeriod>
 <test:EarningsPerShare contextRef="annual" unitRef="INR">25</test:EarningsPerShare>
 <test:Assets contextRef="annual" unitRef="INR">5000</test:Assets>
 <test:Equity contextRef="annual" unitRef="INR">3000</test:Equity>
 <test:ReturnOnEquity contextRef="annual" unitRef="percent">18.0</test:ReturnOnEquity>
 <test:ReturnOnCapitalEmployed contextRef="annual" unitRef="percent">21.0</test:ReturnOnCapitalEmployed>
 <test:DebtEquityRatio contextRef="annual" unitRef="ratio">0.3</test:DebtEquityRatio>
 <test:InterestCoverageRatio contextRef="annual" unitRef="ratio">12.0</test:InterestCoverageRatio>
 <test:NetCashFromOperatingActivities contextRef="annual" unitRef="INR">400</test:NetCashFromOperatingActivities>
 <test:PriceToEarningsRatio contextRef="annual" unitRef="ratio">18.0</test:PriceToEarningsRatio>
 <test:PriceToBookRatio contextRef="annual" unitRef="ratio">3.0</test:PriceToBookRatio>
 <test:PromoterAndPromoterGroupShareholding contextRef="annual" unitRef="percent">55.0</test:PromoterAndPromoterGroupShareholding>
 <test:PromotersPledgedShareholding contextRef="annual" unitRef="percent">1.0</test:PromotersPledgedShareholding>
</xbrli:xbrl>
"""


class _FakeResponse:
    def __init__(self, status_code: int, content: bytes = b"", json_data=None):
        self.status_code = status_code
        self.ok = 200 <= status_code < 300
        self.content = content
        self._json = json_data

    def json(self):
        return self._json


class _FakeSession:
    def __init__(self, handler):
        self.handler = handler
        self.calls: list[str] = []

    def get(self, url, **kwargs):
        self.calls.append(url)
        return self.handler(url, **kwargs)


def _history_through(end_date: str, n: int = 265, *, breakout: bool = False) -> pd.DataFrame:
    dates = pd.bdate_range(end=end_date, periods=n)
    close = np.linspace(100.0, 180.0, n)
    if breakout:
        close[-2] = close[-3] * 1.01
        close[-1] = close[-2] * 1.08
    volume = np.full(n, 200_000.0)
    if breakout:
        volume[-1] = 500_000.0
    return pd.DataFrame({
        "Date": dates.strftime("%Y-%m-%d"),
        "Open": close - 0.3,
        "High": close + 1.5,
        "Low": close - 1.5,
        "Close": close,
        "Volume": volume,
    })


def _build_temp_env(base: Path) -> AppPaths:
    data_dir = base / "data"
    history_dir = data_dir / "history"
    processed_dir = data_dir / "processed"
    reports_dir = base / "reports"
    history_dir.mkdir(parents=True, exist_ok=True)
    processed_dir.mkdir(parents=True, exist_ok=True)
    reports_dir.mkdir(parents=True, exist_ok=True)

    universe = data_dir / "nifty500_universe.csv"
    with universe.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=["Company Name", "Industry", "Symbol", "Series", "ISIN Code", "Yahoo Symbol"],
        )
        writer.writeheader()
        writer.writerow({
            "Company Name": "Reliance Industries Ltd.",
            "Industry": "Oil Gas & Consumable Fuels",
            "Symbol": "RELIANCE",
            "Series": "EQ",
            "ISIN Code": "INE002A01018",
            "Yahoo Symbol": "RELIANCE.NS",
        })
        writer.writerow({
            "Company Name": "TCS Ltd.",
            "Industry": "Information Technology",
            "Symbol": "TCS",
            "Series": "EQ",
            "ISIN Code": "INE467B01029",
            "Yahoo Symbol": "TCS.NS",
        })
        writer.writerow({
            "Company Name": "Bad Corp Ltd.",
            "Industry": "Chemicals",
            "Symbol": "BADCORP",
            "Series": "EQ",
            "ISIN Code": "INE999Z01099",
            "Yahoo Symbol": "BADCORP.NS",
        })

    _history_through("2026-12-04", 265, breakout=False).to_csv(
        history_dir / "NIFTY50.csv", index=False
    )
    # Leave RELIANCE history ending at 2026-12-03 so legacy Yahoo baseline ends at 2026-12-03.
    _history_through("2026-12-03", 264, breakout=True).to_csv(
        history_dir / "RELIANCE.NS.csv", index=False
    )
    _history_through("2026-12-03", 264, breakout=False).to_csv(
        history_dir / "TCS.NS.csv", index=False
    )
    # Corrupt CSV for one security to verify partial data failure does not crash batch.
    (history_dir / "BADCORP.NS.csv").write_text("Date,Close\ninvalid,NaN\n", encoding="utf-8")

    # Pre-populate legacy processed dir from valid Yahoo files so legacy baseline exists separately.
    from automation.daily_job import build_calendar, normalize_file
    from normalize_data import SPECIAL_SESSIONS as NORM_SPECIAL
    from nse_calendar import migrate_legacy_calendar, serialize_calendar

    cal = build_calendar(history_dir / "NIFTY50.csv")
    cal.to_csv(processed_dir / "nse_trading_calendar.csv", index=False)
    (processed_dir / "nse_trading_calendar_v1.csv").write_text(
        serialize_calendar(migrate_legacy_calendar(cal)), encoding="utf-8"
    )
    cal_dates = set(pd.to_datetime(cal.Date))
    sp_dates = {pd.Timestamp(d): info[0] for d, info in NORM_SPECIAL.items()}
    for sym in ("NIFTY50", "RELIANCE.NS", "TCS.NS"):
        norm, _ = normalize_file(history_dir / f"{sym}.csv", cal_dates, sp_dates)
        norm.to_csv(processed_dir / f"{sym}.csv", index=False)

    return default_paths(
        nse_dir=base,
        fundamental_db=data_dir / "free_nse" / "nse_pipeline.sqlite3",
        journal_db=data_dir / "free_nse" / "nse_pipeline.sqlite3",
        processed_dir=processed_dir,
        history_dir=history_dir,
        universe_file=universe,
        reports_dir=reports_dir,
        scanner_cache_path=data_dir / "free_nse" / "last_swing_scan.json",
    )


def _rewrite_bhavcopy_session(source_zip: Path, target_zip: Path, trade_date: str) -> Path:
    with zipfile.ZipFile(source_zip) as zf:
        member = zf.namelist()[0]
        text = zf.read(member).decode("ascii")
    lines = text.splitlines()
    headers = lines[0].split(",")
    t_idx = headers.index("TradDt")
    b_idx = headers.index("BizDt")
    out_lines = [lines[0]]
    for line in lines[1:]:
        cells = line.split(",")
        cells[t_idx] = trade_date
        cells[b_idx] = trade_date
        out_lines.append(",".join(cells))
    csv_bytes = ("\n".join(out_lines) + "\n").encode("ascii")
    with zipfile.ZipFile(target_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"BhavCopy_{trade_date.replace('-', '')}.csv", csv_bytes)
    return target_zip


class Phase6AutomationTests(unittest.TestCase):
    def test_daily_job_execution_idempotent_and_scanner_after_ingestion(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = _build_temp_env(Path(tmp))
            yahoo_sha_before = sha256_file(paths.history_dir / "RELIANCE.NS.csv")
            session = _FakeSession(
                lambda url, **kw: _FakeResponse(200, BHAVCOPY_FIXTURE.read_bytes())
            )
            first = run_daily_workflow(
                paths,
                session_date="2026-12-04",
                official_index_csv=OFFICIAL_NIFTY_FIXTURE,
                http_session=session,
                run_scan=True,
            )
            self.assertEqual(first["status"], "SUCCESS")
            self.assertTrue(first["scan_executed"])
            self.assertEqual(first["price_basis"], NSE_UNADJUSTED_BASIS)
            self.assertGreater(first["ingest_report"]["new_bars"], 0)
            self.assertEqual(len(session.calls), 1)
            self.assertTrue(paths.scanner_cache_path.is_file())

            # Immutable Yahoo snapshot MUST NOT be modified or mixed with unadjusted NSE bars.
            self.assertEqual(sha256_file(paths.history_dir / "RELIANCE.NS.csv"), yahoo_sha_before)

            # Unadjusted NSE store MUST contain 2026-12-04 with explicit NSE_UDIFF_UNADJUSTED basis.
            unadj_path = paths.data_dir / "free_nse" / "unadjusted_history" / "RELIANCE.NS.csv"
            self.assertTrue(unadj_path.is_file())
            unadj_df = pd.read_csv(unadj_path)
            self.assertEqual(int((unadj_df["Date"] == "2026-12-04").sum()), 1)
            self.assertEqual(set(unadj_df["price_basis"]), {NSE_UNADJUSTED_BASIS})

            # Official NSE NIFTY 50 index stored separately from Yahoo NIFTY50.csv.
            nse_idx_path = paths.data_dir / "free_nse" / "unadjusted_history" / "NIFTY50_NSE.csv"
            self.assertTrue(nse_idx_path.is_file())
            nse_idx_df = pd.read_csv(nse_idx_path)
            self.assertEqual(set(nse_idx_df["price_basis"]), {NSE_INDEX_BASIS})

            # Second run for same session is idempotent and does NOT re-download.
            second = run_daily_workflow(
                paths,
                session_date="2026-12-04",
                http_session=session,
                run_scan=True,
            )
            self.assertEqual(second["status"], "SUCCESS")
            self.assertEqual(len(session.calls), 1)
            self.assertEqual(second["ingest_report"]["status"], "ALREADY_IMPORTED")
            unadj_df_after = pd.read_csv(unadj_path)
            self.assertEqual(len(unadj_df_after), len(unadj_df))

            # SQLite daily_bars has no duplicate rows.
            con = sqlite3.connect(paths.journal_db)
            bar_count = con.execute(
                "SELECT COUNT(*) FROM daily_bars WHERE trade_date='2026-12-04' AND symbol='RELIANCE'"
            ).fetchone()[0]
            ing_runs = con.execute("SELECT COUNT(*) FROM ingestion_runs").fetchone()[0]
            con.close()
            self.assertEqual(bar_count, 1)
            self.assertEqual(ing_runs, 1)

    def test_holiday_and_special_session_handling(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = _build_temp_env(Path(tmp))
            session = _FakeSession(lambda url, **kw: _FakeResponse(404))

            # Known NSE holiday 2026-01-15
            hol = run_daily_workflow(paths, session_date="2026-01-15", http_session=session)
            self.assertEqual(hol["status"], "SKIPPED_HOLIDAY")
            self.assertFalse(hol["scan_executed"])
            self.assertEqual(len(session.calls), 0)

            # Weekend 2026-12-05 (Saturday)
            wknd = run_daily_workflow(paths, session_date="2026-12-05", http_session=session)
            self.assertEqual(wknd["status"], "SKIPPED_HOLIDAY")

            # Special Muhurat session 2026-11-08: source bars saved separately, excluded from strategy history.
            sp_zip = _rewrite_bhavcopy_session(
                BHAVCOPY_FIXTURE,
                Path(tmp) / "BhavCopy_NSE_CM_0_0_0_20261108_F_0000.csv.zip",
                "2026-11-08",
            )
            sp_res = run_daily_workflow(
                paths,
                session_date="2026-11-08",
                bhavcopy_path=sp_zip,
                run_scan=True,
            )
            self.assertEqual(sp_res["status"], "SUCCESS")
            self.assertEqual(sp_res["session_category"], "SPECIAL_SESSION")
            self.assertGreater(sp_res["unadjusted_export"]["special_rows_saved"], 0)
            unadj_path = paths.data_dir / "free_nse" / "unadjusted_history" / "RELIANCE.NS.csv"
            self.assertFalse(unadj_path.is_file())
            self.assertTrue((paths.data_dir / "free_nse" / "special_session_bars.csv").is_file())

    def test_unavailable_bhavcopy_blocks_stale_scan_unless_explicitly_warned(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = _build_temp_env(Path(tmp))
            session_404 = _FakeSession(lambda url, **kw: _FakeResponse(404))

            # Without allow_stale_scan, scan must NOT run when Bhavcopy is unavailable.
            pending = run_daily_workflow(
                paths,
                session_date="2026-12-04",
                http_session=session_404,
                allow_stale_scan=False,
                max_retries=2,
            )
            self.assertEqual(pending["status"], "PENDING")
            self.assertFalse(pending["scan_executed"])
            self.assertEqual(len(session_404.calls), 2)
            self.assertTrue((paths.data_dir / "free_nse" / "pending_updates.json").is_file())

            # With allow_stale_scan=True, scan runs only with explicit STALE_DATA_WARNING.
            stale_ok = run_daily_workflow(
                paths,
                session_date="2026-12-04",
                http_session=session_404,
                allow_stale_scan=True,
            )
            self.assertEqual(stale_ok["status"], "PENDING")
            self.assertTrue(stale_ok["scan_executed"])
            self.assertIn("STALE_DATA_WARNING", stale_ok["scan_result"]["stale_data_warning"])

    def test_partial_data_failure_does_not_stop_valid_securities_and_preserves_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = _build_temp_env(Path(tmp))
            paths.scanner_cache_path.parent.mkdir(parents=True, exist_ok=True)
            paths.scanner_cache_path.write_text('{"marker": "previous_good"}', encoding="utf-8")

            res = run_daily_workflow(
                paths,
                session_date="2026-12-04",
                bhavcopy_path=BHAVCOPY_FIXTURE,
                official_index_csv=OFFICIAL_NIFTY_FIXTURE,
                run_scan=True,
            )
            self.assertEqual(res["status"], "SUCCESS")
            tech = res["scan_result"]["technical_report"]
            self.assertGreaterEqual(tech["symbols_eligible"], 2)
            self.assertGreaterEqual(tech["symbols_blocked"], 1)

            # A failed daily run must preserve the last successful scanner cache.
            bad_bhav = Path(tmp) / "bad_20261207.csv"
            bad_bhav.write_text("bad,header\n1,2\n", encoding="utf-8")
            failed = run_daily_workflow(
                paths,
                session_date="2026-12-07",
                bhavcopy_path=bad_bhav,
                run_scan=True,
            )
            self.assertEqual(failed["status"], "FAILED")
            cached = json.loads(paths.scanner_cache_path.read_text(encoding="utf-8"))
            self.assertEqual(cached["cutoff"], res["scan_result"]["cutoff"])

    def test_price_basis_mismatch_audit_and_mixed_basis_blocking(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = _build_temp_env(Path(tmp))
            # Put a deliberate Yahoo adjusted price on 2026-12-04 differing from NSE official 1341.60.
            y_path = paths.history_dir / "RELIANCE.NS.csv"
            y_df = _history_through("2026-12-04", 265, breakout=False)
            y_df.loc[y_df["Date"] == "2026-12-04", "Close"] = 1200.0
            y_df.to_csv(y_path, index=False)
            y_sha = sha256_file(y_path)

            res = run_daily_workflow(
                paths,
                session_date="2026-12-04",
                bhavcopy_path=BHAVCOPY_FIXTURE,
                official_index_csv=OFFICIAL_NIFTY_FIXTURE,
                run_scan=False,
            )
            self.assertEqual(res["status"], "SUCCESS")
            # Immutable Yahoo CSV untouched.
            self.assertEqual(sha256_file(y_path), y_sha)
            audit = pd.read_csv(paths.data_dir / "free_nse" / "reports" / "price_basis_audit.csv")
            rel_audit = audit.loc[audit["symbol"] == "RELIANCE.NS"].iloc[0]
            self.assertEqual(rel_audit["price_basis_status"], "OVERLAP_PRICE_MISMATCH")
            self.assertGreater(float(rel_audit["overlap_max_abs_diff"]), 100.0)

            # Inject a mixed price_adjustment_status row into processed CSV and confirm scanner blocks it.
            proc_rel = paths.processed_dir / "RELIANCE.NS.csv"
            df_p = pd.read_csv(proc_rel)
            df_p.loc[df_p.index[-1], "price_adjustment_status"] = NSE_UNADJUSTED_BASIS
            df_p.to_csv(proc_rel, index=False)
            scan = execute_swing_scan(
                paths,
                scan_mode="technical-development",
                cutoff="2026-12-03",
                symbols=["RELIANCE.NS"],
                save_cache=False,
            )
            self.assertEqual(scan["symbols_blocked"], 1)
            self.assertEqual(scan["breakout_matches"], 0)
            self.assertIn("INPUT_ERROR:ValueError", scan["all_results"][0]["reason"])

    def test_real_end_to_end_nse_unadjusted_252_session_scan_and_dashboard(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = _build_temp_env(Path(tmp))
            free_nse_dir = paths.data_dir / "free_nse"
            unadj_dir = free_nse_dir / "unadjusted_history"
            unadj_dir.mkdir(parents=True, exist_ok=True)

            # Seed 255 pure NSE_UDIFF_UNADJUSTED sessions through 2026-12-03 + official NIFTY50_NSE.
            # On 2026-12-04, real Bhavcopy_NSE_CM_0_0_0_20261204_F_0000.csv.zip adds the 256th bar.
            idx_seed = _history_through("2026-12-03", 255, breakout=False)
            idx_seed["price_basis"] = NSE_INDEX_BASIS
            idx_seed["source_type"] = "NSE_OFFICIAL_HISTORICAL_INDEX"
            idx_seed["source_sha256"] = "seed_idx"
            idx_seed.to_csv(unadj_dir / "NIFTY50_NSE.csv", index=False)

            rel_seed = _history_through("2026-12-03", 255, breakout=False)
            rel_seed["Close"] = np.linspace(1100.0, 1280.0, 255)
            rel_seed["High"] = rel_seed["Close"] + 2.0
            rel_seed["Low"] = rel_seed["Close"] - 2.0
            rel_seed["Open"] = rel_seed["Close"] - 1.0
            rel_seed["Volume"] = 5_000_000
            rel_seed["price_basis"] = NSE_UNADJUSTED_BASIS
            rel_seed["source_sha256"] = "seed_rel"
            rel_seed["source_filename"] = "seed_rel.csv"
            rel_seed.to_csv(unadj_dir / "RELIANCE.NS.csv", index=False)

            tcs_seed = _history_through("2026-12-03", 255, breakout=False)
            tcs_seed["price_basis"] = NSE_UNADJUSTED_BASIS
            tcs_seed["source_sha256"] = "seed_tcs"
            tcs_seed["source_filename"] = "seed_tcs.csv"
            tcs_seed.to_csv(unadj_dir / "TCS.NS.csv", index=False)

            # Also test official daily NSE index close download parsing (ind_close_all format).
            daily_idx_csv = (
                "Index Name,Index Date,Open Index Value,High Index Value,Low Index Value,Closing Index Value,Points Change,Change(%),Volume,Turnover (Rs. Cr.),P/E,P/B,Div Yield\n"
                "Nifty 50,04-12-2026,25677.65,25802.65,25457.15,25698.90,50.40,0.20,296632748,28669.54,22.1,3.5,1.2\n"
            ).encode("utf-8")
            idx_session = _FakeSession(lambda url, **kw: _FakeResponse(200, daily_idx_csv))

            e2e = run_daily_workflow(
                paths,
                session_date="2026-12-04",
                bhavcopy_path=BHAVCOPY_FIXTURE,
                download_nse_index=True,
                http_session=idx_session,
                run_scan=True,
            )
            self.assertEqual(e2e["status"], "SUCCESS")
            self.assertTrue(e2e["scan_executed"])
            self.assertEqual(e2e["scan_result"]["price_basis"], NSE_UNADJUSTED_BASIS)
            self.assertEqual(e2e["scan_result"]["cutoff"], "2026-12-04")
            tech = e2e["scan_result"]["technical_report"]
            self.assertIn("source_data_manifest_hash", tech)
            self.assertIn("breakout_matches", tech)
            self.assertIn("pullback_matches", tech)
            self.assertGreaterEqual(tech["symbols_eligible"], 2)

            # Verify Data Status & Dashboard reflect pure NSE unadjusted run.
            dq_status = get_data_status_report(paths, run_live_validation=False)
            self.assertIn("256 sessions through 2026-12-04", dq_status["nse_official_index_status"])

            env_backup = {k: os.environ.get(k) for k in (
                "NSE_TRADER_DIR", "NSE_TRADER_DATA_DIR", "NSE_TRADER_FUNDAMENTAL_DB",
                "NSE_TRADER_JOURNAL_DB", "NSE_TRADER_PROCESSED_DIR", "NSE_TRADER_HISTORY_DIR",
                "NSE_TRADER_UNIVERSE_FILE", "NSE_TRADER_REPORTS_DIR", "NSE_TRADER_SCANNER_CACHE",
            )}
            os.environ["NSE_TRADER_DIR"] = str(paths.nse_dir)
            os.environ["NSE_TRADER_DATA_DIR"] = str(paths.data_dir)
            os.environ["NSE_TRADER_FUNDAMENTAL_DB"] = str(paths.fundamental_db)
            os.environ["NSE_TRADER_JOURNAL_DB"] = str(paths.journal_db)
            os.environ["NSE_TRADER_PROCESSED_DIR"] = str(paths.processed_dir)
            os.environ["NSE_TRADER_HISTORY_DIR"] = str(paths.history_dir)
            os.environ["NSE_TRADER_UNIVERSE_FILE"] = str(paths.universe_file)
            os.environ["NSE_TRADER_REPORTS_DIR"] = str(paths.reports_dir)
            os.environ["NSE_TRADER_SCANNER_CACHE"] = str(paths.scanner_cache_path)
            try:
                at = AppTest.from_file(str(NSE_DIR / "app" / "dashboard.py"), default_timeout=25)
                at.run()
                self.assertFalse(at.exception)
                rendered_text = " ".join(str(m.value) for m in at.markdown)
                self.assertIn("NSE_UDIFF_UNADJUSTED", rendered_text)
            finally:
                for k, v in env_backup.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

    def test_quarterly_with_real_phase21_hdfc_snapshot_and_failure_safety(self):
        if not PHASE21_DB_FIXTURE.is_file():
            self.skipTest("phase21.sqlite3 fixture not found")
        with tempfile.TemporaryDirectory() as tmp:
            paths = _build_temp_env(Path(tmp))
            active_db = Path(tmp) / "phase21_copy.sqlite3"
            active_db.write_bytes(PHASE21_DB_FIXTURE.read_bytes())
            active_sha_before = sha256_file(active_db)
            paths = default_paths(
                nse_dir=paths.nse_dir,
                fundamental_db=active_db,
                journal_db=active_db,
                processed_dir=paths.processed_dir,
                history_dir=paths.history_dir,
                universe_file=paths.universe_file,
                reports_dir=paths.reports_dir,
                scanner_cache_path=paths.scanner_cache_path,
            )

            q_res = run_quarterly_refresh(paths, as_of_date="2026-12-12", stale_days=120)
            self.assertEqual(q_res["status"], "PROPOSED_AWAITING_APPROVAL")
            # Active DB remains untouched until user approval.
            self.assertEqual(sha256_file(active_db), active_sha_before)
            prop = load_fundamental_proposal(paths)
            self.assertEqual(prop["comparison"]["proposed_counts"]["QUALIFIED"], 0)
            stale_syms = [item["symbol"] for item in prop["comparison"]["stale_companies"]]
            self.assertIn("HDFCBANK", stale_syms)

            # A failed refresh (e.g. missing Screener file) must leave active DB intact.
            bad_res = run_quarterly_refresh(
                paths,
                screener_csv=Path(tmp) / "missing_screener.csv",
                as_of_date="2026-12-12",
            )
            self.assertEqual(bad_res["status"], "FAILED")
            self.assertEqual(sha256_file(active_db), active_sha_before)

    def test_quarterly_refresh_stale_preservation_and_approval_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = _build_temp_env(Path(tmp))
            # Seed initial DB with a stale snapshot for TCS and valid bars for RELIANCE & TCS.
            reg = Registry(paths.fundamental_db)
            reg.upsert_security({
                "isin": "INE002A01018",
                "symbol": "RELIANCE",
                "company_name": "Reliance Industries Ltd.",
                "exchange_segment": "NSE",
                "series": "EQ",
                "security_type": "EQUITY",
                "listing_status": "LISTED",
                "suspended": 0,
                "mapping_status": "ISIN_VERIFIED",
                "segment": "MAIN_BOARD",
                "source": "TEST",
                "effective_date": "2025-01-01",
                "last_update_date": "2025-01-01",
            })
            reg.upsert_security({
                "isin": "INE467B01029",
                "symbol": "TCS",
                "company_name": "TCS Ltd.",
                "exchange_segment": "NSE",
                "series": "EQ",
                "security_type": "EQUITY",
                "listing_status": "LISTED",
                "suspended": 0,
                "mapping_status": "ISIN_VERIFIED",
                "segment": "MAIN_BOARD",
                "source": "TEST",
                "effective_date": "2025-01-01",
                "last_update_date": "2025-01-01",
            })
            # Insert >=252 high-turnover daily_bars for both so liquidity check passes.
            for idx, dt in enumerate(pd.bdate_range("2025-01-01", periods=260)):
                d_str = dt.strftime("%Y-%m-%d")
                for isin, sym in (("INE002A01018", "RELIANCE"), ("INE467B01029", "TCS")):
                    reg.upsert_bar({
                        "isin": isin,
                        "trade_date": d_str,
                        "symbol": sym,
                        "series": "EQ",
                        "open": "1000",
                        "high": "1010",
                        "low": "990",
                        "close": "1005",
                        "volume": 50000,
                        "turnover": "50250000",
                        "source_sha256": "seedhash",
                        "source_filename": "seed.csv",
                        "adjusted": 0,
                    })
            reg.commit()
            reg.close()

            # Store an older filing for TCS (2025-09-30) so TCS has a prior valid snapshot.
            old_tcs = Path(tmp) / "TCS_old.xml"
            old_tcs.write_text(
                XBRL_GOOD.replace("2026-03-31", "2025-09-30").replace("2025-04-01", "2025-07-01"),
                encoding="utf-8",
            )
            store_filing(
                paths.fundamental_db,
                parse_xbrl_filing(
                    old_tcs,
                    isin="INE467B01029",
                    symbol="TCS",
                    company_name="TCS Ltd.",
                    filing_type="QUARTERLY",
                    consolidated=True,
                    publication_timestamp="2025-10-15T10:00:00+05:30",
                ),
            )
            generate_fundamental_snapshots(paths.fundamental_db, snapshot_timestamp="2025-10-20T00:00:00+00:00")

            # Drop a new XBRL filing for RELIANCE only; TCS has no new filing and is stale as of 2026-12-12.
            filings_dir = Path(tmp) / "xbrl_drop"
            filings_dir.mkdir()
            (filings_dir / "RELIANCE_2026_ANNUAL_CONSOLIDATED.xml").write_text(XBRL_GOOD, encoding="utf-8")

            # Also test mocked NSE financial-results API response returning 0 records for missing filings.
            mock_nse = _FakeSession(lambda url, **kw: _FakeResponse(200, json_data=[]))

            q_out = run_quarterly_refresh(
                paths,
                filings_dir=filings_dir,
                fetch_nse=True,
                stale_days=120,
                as_of_date="2026-12-12",
                http_session=mock_nse,
            )
            self.assertEqual(q_out["status"], "PROPOSED_AWAITING_APPROVAL")
            proposal = load_fundamental_proposal(paths)
            self.assertIsNotNone(proposal)
            self.assertEqual(proposal["approval_status"], "PENDING_APPROVAL")
            self.assertEqual(proposal["imported_xbrl_filings"], 1)
            self.assertGreaterEqual(proposal["preserved_stale_snapshots"], 1)

            comp = proposal["comparison"]
            added_syms = [item["symbol"] for item in comp["additions"]]
            stale_syms = [item["symbol"] for item in comp["stale_companies"]]
            self.assertIn("RELIANCE", added_syms)
            self.assertIn("TCS", stale_syms)

            # Active approved watchlist must NOT exist yet before user approval.
            self.assertIsNone(load_approved_fundamental_watchlist(paths))

            # Rejecting leaves approved watchlist unset.
            rejected = reject_proposed_universe(paths, reason="Hold for manual check")
            self.assertEqual(rejected["approval_status"], "REJECTED")
            self.assertIsNone(load_approved_fundamental_watchlist(paths))
            with self.assertRaises(ValueError):
                approve_proposed_universe(paths)

            # Re-run and approve.
            q_out2 = run_quarterly_refresh(
                paths,
                filings_dir=filings_dir,
                stale_days=120,
                as_of_date="2026-12-12",
            )
            self.assertEqual(q_out2["status"], "PROPOSED_AWAITING_APPROVAL")
            approved = approve_proposed_universe(paths, approver_note="Approved test")
            self.assertIn("RELIANCE", [x["symbol"] for x in approved["qualified_universe"]])
            self.assertIsNotNone(load_approved_fundamental_watchlist(paths))

    def test_task_scheduler_config_and_powershell_scripts_exist(self):
        cfg = TaskScheduleConfig(daily_time="18:45", quarterly_day=20, quarterly_time="19:15")
        defs = build_task_definitions(cfg)
        self.assertEqual(len(defs), 2)
        self.assertEqual(defs[0]["task_name"], "NSE-Swing-V1-Daily-Pipeline")
        self.assertEqual(defs[0]["start_time"], "18:45")
        self.assertEqual(defs[0]["run_level"], "Limited")
        self.assertEqual(defs[1]["day_of_month"], 20)

        with self.assertRaises(ValueError):
            TaskScheduleConfig(daily_time="25:99")
        with self.assertRaises(ValueError):
            TaskScheduleConfig(quarterly_day=31)

        self.assertTrue((NSE_DIR / "scripts" / "Manage-NseTasks.ps1").is_file())
        self.assertTrue((NSE_DIR / "scripts" / "Start-Dashboard.ps1").is_file())

    def test_quarterly_calendar_recurrence_xml_no_p90d_and_registration(self):
        default_cfg = TaskScheduleConfig()
        self.assertEqual(default_cfg.daily_time, "18:30")
        self.assertEqual(default_cfg.quarterly_day, 1)
        self.assertEqual(default_cfg.quarterly_time, "19:00")
        self.assertEqual(default_cfg.quarterly_months, (1, 4, 7, 10))

        # Quarterly schedule recurs every 3 calendar months: Jan 1, Apr 1, Jul 1, Oct 1.
        upcoming = next_quarterly_run_dates(
            default_cfg, after=datetime(2026, 12, 13, 15, 0, 0), count=5
        )
        self.assertEqual(
            upcoming,
            [
                datetime(2027, 1, 1, 19, 0, 0),
                datetime(2027, 4, 1, 19, 0, 0),
                datetime(2027, 7, 1, 19, 0, 0),
                datetime(2027, 10, 1, 19, 0, 0),
                datetime(2028, 1, 1, 19, 0, 0),
            ],
        )

        # Generated Task Scheduler XML uses ScheduleByMonth in local timezone without P90D/Repetition.
        q_xml = build_quarterly_task_xml(default_cfg, user_id="testuser", start_date=date(2026, 12, 13))
        self.assertNotIn("P90D", q_xml)
        self.assertNotIn("Repetition", q_xml)
        root = ET.fromstring(q_xml)
        ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
        start_boundary = root.findtext(".//t:CalendarTrigger/t:StartBoundary", namespaces=ns)
        self.assertEqual(start_boundary, "2026-12-13T19:00:00")
        self.assertEqual(root.findtext(".//t:DaysOfMonth/t:Day", namespaces=ns), "1")
        for m_name in ("January", "April", "July", "October"):
            self.assertIsNotNone(root.find(f".//t:Months/t:{m_name}", namespaces=ns))

        # PowerShell script must never contain invalid P90D repetition interval.
        ps1_path = NSE_DIR / "scripts" / "Manage-NseTasks.ps1"
        ps1_text = ps1_path.read_text(encoding="utf-8")
        self.assertNotIn("P90D", ps1_text)
        self.assertNotIn("New-TimeSpan -Days 90", ps1_text)
        self.assertNotIn("-RepetitionInterval", ps1_text)
        self.assertIn("ScheduleByMonth", ps1_text)

        # Register and idempotently re-register using an isolated test prefix on Windows, then remove.
        if os.name == "nt":
            prefix = "NSE-Swing-TestVerify"
            try:
                for _ in range(2):
                    proc = subprocess.run(
                        [
                            "powershell.exe",
                            "-NoProfile",
                            "-ExecutionPolicy",
                            "Bypass",
                            "-File",
                            str(ps1_path),
                            "-Action",
                            "install",
                            "-TaskPrefix",
                            prefix,
                        ],
                        capture_output=True,
                        text=True,
                        timeout=30,
                        check=False,
                    )
                    self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                inspect_ps = (
                    f"$d = Export-ScheduledTask -TaskName '{prefix}-Daily-Pipeline'; "
                    f"$q = Export-ScheduledTask -TaskName '{prefix}-Quarterly-Fundamentals'; "
                    f"$qi = Get-ScheduledTaskInfo -TaskName '{prefix}-Quarterly-Fundamentals'; "
                    "Write-Output ('P90D=' + ($q -match 'P90D')); "
                    "Write-Output ('Q_MONTHS=' + (($q -match '<January />') -and ($q -match '<April />') -and ($q -match '<July />') -and ($q -match '<October />'))); "
                    "Write-Output ('DAILY_WEEKLY=' + ($d -match '<ScheduleByWeek>')); "
                    "Write-Output ('NEXT_MONTH=' + $qi.NextRunTime.Month + '-' + $qi.NextRunTime.Day + '-' + $qi.NextRunTime.Hour)"
                )
                check = subprocess.run(
                    ["powershell.exe", "-NoProfile", "-Command", inspect_ps],
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                )
                self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
                self.assertIn("P90D=False", check.stdout)
                self.assertIn("Q_MONTHS=True", check.stdout)
                self.assertIn("DAILY_WEEKLY=True", check.stdout)
                self.assertIn("NEXT_MONTH=1-1-19", check.stdout)
            finally:
                subprocess.run(
                    [
                        "powershell.exe",
                        "-NoProfile",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-File",
                        str(ps1_path),
                        "-Action",
                        "remove",
                        "-TaskPrefix",
                        prefix,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )

    def test_run_lock_and_secret_redaction_logging(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock_dir = Path(tmp) / "locks"
            log_dir = Path(tmp) / "logs"

            with JobLock(lock_dir, "daily_pipeline"):
                with self.assertRaises(JobLockError):
                    with JobLock(lock_dir, "daily_pipeline"):
                        pass
            # Released after context exit; re-acquire succeeds.
            with JobLock(lock_dir, "daily_pipeline"):
                pass

            payload = {
                "job_name": "daily_pipeline",
                "status": "FAILED",
                "api_key": "super_secret_123",
                "headers": {"Authorization": "Bearer abcdef"},
                "error_details": "Connection failed with token=xyz999 password=mysecret",
            }
            redacted = redact_secrets(payload)
            self.assertEqual(redacted["api_key"], "[REDACTED]")
            self.assertEqual(redacted["headers"]["Authorization"], "[REDACTED]")
            self.assertNotIn("xyz999", redacted["error_details"])
            self.assertNotIn("mysecret", redacted["error_details"])

            write_job_run_log(log_dir, payload)
            history = load_job_history(log_dir)
            self.assertEqual(len(history), 1)
            raw_text = (log_dir / "job_runs.jsonl").read_text(encoding="utf-8")
            self.assertNotIn("super_secret_123", raw_text)
            self.assertNotIn("abcdef", raw_text)
            self.assertNotIn("xyz999", raw_text)

    def test_dashboard_phase6_status_and_manual_controls(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = _build_temp_env(Path(tmp))
            run_daily_workflow(
                paths,
                session_date="2026-12-04",
                bhavcopy_path=BHAVCOPY_FIXTURE,
                run_scan=True,
            )
            status = get_automation_status(paths, check_windows_tasks=False)
            self.assertNotEqual(status["last_market_data_update_time"], "Not run yet")
            self.assertNotEqual(status["last_successful_scan_time"], "Not run yet")

            env_backup = {k: os.environ.get(k) for k in (
                "NSE_TRADER_DIR",
                "NSE_TRADER_DATA_DIR",
                "NSE_TRADER_FUNDAMENTAL_DB",
                "NSE_TRADER_JOURNAL_DB",
                "NSE_TRADER_PROCESSED_DIR",
                "NSE_TRADER_HISTORY_DIR",
                "NSE_TRADER_UNIVERSE_FILE",
                "NSE_TRADER_REPORTS_DIR",
                "NSE_TRADER_SCANNER_CACHE",
            )}
            os.environ["NSE_TRADER_DIR"] = str(paths.nse_dir)
            os.environ["NSE_TRADER_DATA_DIR"] = str(paths.data_dir)
            os.environ["NSE_TRADER_FUNDAMENTAL_DB"] = str(paths.fundamental_db)
            os.environ["NSE_TRADER_JOURNAL_DB"] = str(paths.journal_db)
            os.environ["NSE_TRADER_PROCESSED_DIR"] = str(paths.processed_dir)
            os.environ["NSE_TRADER_HISTORY_DIR"] = str(paths.history_dir)
            os.environ["NSE_TRADER_UNIVERSE_FILE"] = str(paths.universe_file)
            os.environ["NSE_TRADER_REPORTS_DIR"] = str(paths.reports_dir)
            os.environ["NSE_TRADER_SCANNER_CACHE"] = str(paths.scanner_cache_path)
            try:
                at = AppTest.from_file(str(NSE_DIR / "app" / "dashboard.py"), default_timeout=25)
                at.run()
                self.assertFalse(at.exception)
                # Trigger manual quarterly refresh button from Dashboard Overview.
                q_btn = next(b for b in at.button if b.key == "dash_run_quarterly")
                q_btn.click().run()
                self.assertFalse(at.exception)
                self.assertIsNotNone(load_fundamental_proposal(paths))
            finally:
                for k, v in env_backup.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
