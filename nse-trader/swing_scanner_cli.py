"""CLI for Phase 3 NSE daily swing strategy scans."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from swing_scanner import run_swing_scan


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path,
                        default=Path(__file__).resolve().parent / "data" / "processed")
    parser.add_argument("--nifty", type=Path)
    parser.add_argument("--universe", type=Path,
                        default=Path(__file__).resolve().parent / "data" / "nifty500_universe.csv")
    parser.add_argument("--fundamental-db", type=Path)
    parser.add_argument("--mode", choices=("technical-development", "fundamental-qualified"),
                        default="technical-development")
    parser.add_argument("--cutoff")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)

    universe = pd.read_csv(args.universe, dtype=str)
    symbol_column = "Yahoo Symbol" if "Yahoo Symbol" in universe else "Symbol"
    symbols = universe[symbol_column].dropna().astype(str).str.strip().tolist()
    report = run_swing_scan(
        args.data_dir,
        symbols,
        nifty_path=args.nifty or args.data_dir / "NIFTY50.csv",
        fundamental_db=args.fundamental_db,
        scan_mode=args.mode,
        cutoff=args.cutoff,
    )
    payload = json.dumps(report, indent=2, sort_keys=True, allow_nan=False)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload + "\n", encoding="utf-8")
    print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
