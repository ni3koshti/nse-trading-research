"""Offline NSE fundamental import and snapshot command."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from fundamentals import (
    generate_fundamental_snapshots,
    import_screener_csv,
    parse_xbrl_filing,
    store_filing,
    store_screener_import,
)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    xbrl = sub.add_parser("xbrl")
    xbrl.add_argument("file", type=Path)
    xbrl.add_argument("--db", type=Path, required=True)
    xbrl.add_argument("--isin", default="")
    xbrl.add_argument("--symbol", default="")
    xbrl.add_argument("--company", default="")
    xbrl.add_argument("--filing-type", default="QUARTERLY")
    xbrl.add_argument("--consolidated", choices=("consolidated", "standalone"))
    xbrl.add_argument("--revised", action="store_true")
    xbrl.add_argument("--publication-timestamp")
    xbrl.add_argument("--source-url", default="")

    screener = sub.add_parser("screener")
    screener.add_argument("file", type=Path)
    screener.add_argument("--db", type=Path, required=True)
    screener.add_argument("--source-url", default="")

    snapshot = sub.add_parser("snapshot")
    snapshot.add_argument("--db", type=Path, required=True)
    snapshot.add_argument("--output", type=Path)

    args = parser.parse_args(argv)
    if args.command == "xbrl":
        consolidated = None
        if args.consolidated:
            consolidated = args.consolidated == "consolidated"
        parsed = parse_xbrl_filing(
            args.file,
            isin=args.isin,
            symbol=args.symbol,
            company_name=args.company,
            filing_type=args.filing_type,
            filing_revised=args.revised,
            consolidated=consolidated,
            publication_timestamp=args.publication_timestamp,
            source_url=args.source_url,
        )
        store_filing(args.db, parsed)
        print(json.dumps(parsed, indent=2, sort_keys=True))
    elif args.command == "screener":
        parsed = import_screener_csv(
            args.file,
            source_url=args.source_url,
        )
        store_screener_import(args.db, parsed)
        print(json.dumps(parsed, indent=2, sort_keys=True))
    else:
        result = generate_fundamental_snapshots(args.db)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(
                json.dumps(result, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
        print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
