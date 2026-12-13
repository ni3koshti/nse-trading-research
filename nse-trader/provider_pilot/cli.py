"""CLI for the isolated Angel One provider pilot."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .pilot import run_universe_pilot


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--authenticate", action="store_true",
                        help="Interactively authenticate and retrieve historical candles")
    parser.add_argument("--nse-dir", type=Path,
                        default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output-dir", type=Path,
                        default=Path(__file__).resolve().parents[1] / "data" / "provider_pilot")
    parser.add_argument("--nse-bhavcopy", type=Path,
                        help="Optional official NSE CM-UDiFF ZIP/CSV for post-pilot cross-check")
    parser.add_argument("--nse-session", help="Expected YYYY-MM-DD session for the Bhavcopy")
    args = parser.parse_args()
    result = run_universe_pilot(args.nse_dir, args.output_dir,
                                authenticate=args.authenticate,
                                nse_bhavcopy=args.nse_bhavcopy,
                                nse_session=args.nse_session)
    print(json.dumps({
        "selected_candidates": result["selected_candidates"],
        "selected_mapped": result["selected_mapped"],
        "selected_unmapped": result["selected_unmapped"],
        "authentication": result["authentication"],
        "output": str(args.output_dir),
    }, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
