"""Command-line entry point for research-only JSON technical scans."""
from __future__ import annotations

import argparse
from pathlib import Path

from .evaluator import run_scan


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", required=True, type=Path)
    parser.add_argument("--data-dir", required=True, type=Path)
    parser.add_argument("--cutoff-session", required=True, help="Completed NSE session, YYYY-MM-DD")
    parser.add_argument("--universe", type=Path)
    parser.add_argument("--calendar", type=Path,
                        help="Optional explicit session sequence required for offsets/rolling windows")
    parser.add_argument("--calendar-sha256",
                        help="Expected SHA-256 pin for --calendar")
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args(argv)
    result, manifest = run_scan(args.profile, args.data_dir, args.output_dir,
                                cutoff_session=args.cutoff_session,
                                universe_path=args.universe,
                                calendar_path=args.calendar,
                                calendar_sha256=args.calendar_sha256)
    print(f"Scanned {len(result)} symbols; {manifest['symbols_matched']} matched")
    print(f"Results: {args.output_dir / 'scan_results.csv'}")
    print(f"Manifest: {args.output_dir / 'run_manifest.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

