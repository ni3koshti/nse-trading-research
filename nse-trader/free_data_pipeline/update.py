"""Incremental daily official NSE Bhavcopy update command."""
from __future__ import annotations

import argparse
import json
from datetime import date, timedelta
from pathlib import Path

from .pipeline import download_bhavcopy, ingest_bhavcopy


def latest_weekday(start: date, lookback_days: int = 7) -> list[date]:
    dates = []
    for offset in range(lookback_days):
        candidate = start - timedelta(days=offset)
        if candidate.weekday() < 5:
            dates.append(candidate)
    return dates


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bhavcopy", type=Path,
                        help="Use an already downloaded official NSE Bhavcopy")
    parser.add_argument("--session", help="NSE session date YYYY-MM-DD")
    parser.add_argument("--data-dir", type=Path,
                        default=Path(__file__).resolve().parents[1] / "data" / "free_nse")
    parser.add_argument("--universe", type=Path,
                        default=Path(__file__).resolve().parents[1] / "data" / "nifty500_universe.csv")
    args = parser.parse_args(argv)

    session = date.fromisoformat(args.session) if args.session else date.today()
    if args.bhavcopy:
        report = ingest_bhavcopy(
            args.bhavcopy,
            args.data_dir,
            trade_date=session.isoformat(),
            universe_path=args.universe,
        )
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0

    for candidate in latest_weekday(session):
        download = download_bhavcopy(candidate, args.data_dir / "downloads")
        if download["status"] == "DOWNLOADED":
            report = ingest_bhavcopy(
                download["path"],
                args.data_dir,
                trade_date=candidate.isoformat(),
                universe_path=args.universe,
                source_url=download["url"],
            )
            print(json.dumps(report, indent=2, sort_keys=True))
            return 0
    print(json.dumps({
        "status": "PENDING",
        "reason": "LATEST_OFFICIAL_BHAVCOPY_NOT_PUBLISHED",
        "checked_through": session.isoformat(),
    }, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
