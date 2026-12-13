"""CLI entry point for Phase 6 daily and quarterly NSE automation workflows."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

NSE_DIR = Path(__file__).resolve().parents[1]
if str(NSE_DIR) not in sys.path:
    sys.path.insert(0, str(NSE_DIR))

from app.services import default_paths
from automation.backfill import run_official_nse_backfill
from automation.daily_job import run_daily_workflow
from automation.logging_utils import load_job_history, load_latest_job_status
from automation.quarterly_job import (
    approve_proposed_universe,
    load_fundamental_proposal,
    reject_proposed_universe,
    run_quarterly_refresh,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    daily = sub.add_parser("daily", help="Run daily NSE Bhavcopy update, validation, and scan")
    daily.add_argument("--session", help="Target NSE session YYYY-MM-DD (default: today)")
    daily.add_argument("--test-session", help="Historical test session YYYY-MM-DD")
    daily.add_argument("--bhavcopy", type=Path, help="Local official NSE Bhavcopy ZIP/CSV")
    daily.add_argument("--official-index-csv", type=Path, help="Official NSE Historical Index CSV")
    daily.add_argument("--download-nse-index", action="store_true",
                       help="Download official NSE daily index close CSV (ind_close_all)")
    daily.add_argument("--scan-basis", choices=("auto", "nse-unadjusted", "legacy-yahoo-baseline"),
                       default="auto", help="Price basis selection for post-ingestion scan")
    daily.add_argument("--allow-stale-scan", action="store_true",
                       help="Allow scan on latest prior session if today's Bhavcopy is pending")
    daily.add_argument("--allow-yfinance-index", action="store_true",
                       help="Optional isolated Yahoo ^NSEI fallback (never marked official NSE)")
    daily.add_argument("--retries", type=int, default=1, help="Download retry attempts")
    daily.add_argument("--retry-delay", type=float, default=0.0, help="Seconds between retries")
    daily.add_argument("--skip-scan", action="store_true", help="Only run data update and validation")
    daily.add_argument("--force-redownload", action="store_true")

    quarterly = sub.add_parser("quarterly", help="Run quarterly fundamental refresh workflow")
    quarterly.add_argument("--filings-dir", type=Path, help="Directory with local XBRL XML/ZIP filings")
    quarterly.add_argument("--screener-csv", type=Path, help="Optional manual Screener CSV export")
    quarterly.add_argument("--fetch-nse", action="store_true", help="Query NSE financial-results API")
    quarterly.add_argument("--stale-days", type=int, default=120)
    quarterly.add_argument("--as-of", help="Reference date YYYY-MM-DD")
    quarterly.add_argument("--approve", action="store_true", help="Approve pending proposed universe")
    quarterly.add_argument("--reject", action="store_true", help="Reject pending proposed universe")
    quarterly.add_argument("--note", default="Approved via automation CLI")

    sub.add_parser("status", help="Inspect latest automation job runs and proposal state")

    bf = sub.add_parser("backfill", help="Run official NSE historical Bhavcopy & index backfill")
    bf.add_argument("--start-date", default="2021-12-13", help="Backfill start date YYYY-MM-DD")
    bf.add_argument("--end-date", default="2026-12-11", help="Backfill end date YYYY-MM-DD")
    bf.add_argument("--sleep", type=float, default=0.02, help="Polite delay between NSE requests")

    args = parser.parse_args(argv)
    paths = default_paths()

    if args.command == "daily":
        session = args.test_session or args.session
        result = run_daily_workflow(
            paths,
            session_date=session,
            bhavcopy_path=args.bhavcopy,
            official_index_csv=args.official_index_csv,
            download_nse_index=args.download_nse_index,
            allow_stale_scan=args.allow_stale_scan,
            allow_yfinance_index=args.allow_yfinance_index,
            scan_basis=args.scan_basis,
            max_retries=args.retries,
            retry_delay_seconds=args.retry_delay,
            force_redownload=args.force_redownload,
            run_scan=not args.skip_scan,
        )
        print(json.dumps(result, indent=2, sort_keys=True, default=str))
        return 1 if result.get("status") == "FAILED" else 0

    if args.command == "quarterly":
        if args.approve:
            approved = approve_proposed_universe(paths, approver_note=args.note)
            print(json.dumps(approved, indent=2, sort_keys=True, default=str))
            return 0
        if args.reject:
            rejected = reject_proposed_universe(paths, reason=args.note)
            print(json.dumps(rejected, indent=2, sort_keys=True, default=str))
            return 0
        result = run_quarterly_refresh(
            paths,
            filings_dir=args.filings_dir,
            screener_csv=args.screener_csv,
            fetch_nse=args.fetch_nse,
            stale_days=args.stale_days,
            as_of_date=args.as_of,
        )
        print(json.dumps(result, indent=2, sort_keys=True, default=str))
        return 1 if result.get("status") == "FAILED" else 0

    if args.command == "backfill":
        result = run_official_nse_backfill(
            paths,
            start_date=args.start_date,
            end_date=args.end_date,
            sleep_seconds=args.sleep,
        )
        print(json.dumps(result, indent=2, sort_keys=True, default=str))
        return 0

    log_dir = paths.data_dir / "free_nse" / "logs"
    status_payload = {
        "latest_jobs": load_latest_job_status(log_dir),
        "recent_history": load_job_history(log_dir, limit=10),
        "pending_proposal": load_fundamental_proposal(paths),
    }
    print(json.dumps(status_payload, indent=2, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
