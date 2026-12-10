"""Manual import commands; no network, broker, scheduler, or order functions."""
from __future__ import annotations

import argparse
import csv
import json
from dataclasses import asdict
from pathlib import Path

from .ingest import load_nifty50_history, load_udiff_bhavcopy
from .storage import archive_source, approve_official_source, verify_archived_source


def _write_csv(path: Path, fieldnames: list[str], rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        existing = path.read_bytes()
        import io
        buf = io.StringIO(newline="")
        w = csv.DictWriter(buf, fieldnames=fieldnames, lineterminator="\n")
        w.writeheader(); w.writerows(rows)
        if existing != buf.getvalue().encode("utf-8"):
            raise FileExistsError(f"Refusing to overwrite different imported data: {path}")
        return
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames, lineterminator="\n")
        w.writeheader(); w.writerows(rows)


def import_bhavcopy(path: Path, root: Path, session: str) -> Path:
    metadata = archive_source(path, root / "source_files", provider="NSE CM UDiFF Common Bhavcopy Final",
                              session_date=session, adjustment_status="RAW_UNADJUSTED")
    metadata_path = Path(metadata["archived_path"] + ".metadata.json")
    verified = verify_archived_source(metadata_path, root / "source_files", provider_prefix="NSE CM UDiFF")
    parsed = load_udiff_bhavcopy(verified["archived_path"], expected_session=session,
                                 source_sha256=verified["sha256"], source_filename=verified["source_filename"])
    dest = root / "raw_execution" / f"cm_eq_v2_{session}_{metadata['sha256'][:12]}.csv"
    _write_csv(dest, ["date", "symbol", "series", "isin", "fin_instrm_id", "open", "high", "low", "close", "volume",
                      "zero_volume", "source_sha256", "source_filename"],
               ({"date": x.session_date, "symbol": x.symbol, "series": x.series,
                 "isin": x.isin, "fin_instrm_id": x.fin_instrm_id,
                 "open": x.open, "high": x.high, "low": x.low, "close": x.close,
                 "volume": x.volume, "zero_volume": x.zero_volume,
                 "source_sha256": x.source_sha256, "source_filename": x.source_filename}
                for x in parsed.rows))
    print(json.dumps({"rows": len(parsed.rows), "excluded_non_eq_rows": parsed.excluded_series_rows,
                      "session": session, "archive": metadata["archived_path"], "output": str(dest)}, indent=2))
    return dest


def import_nifty(path: Path, root: Path, session: str) -> Path:
    metadata = archive_source(path, root / "source_files", provider="NSE Historical Index Data (NIFTY 50)",
                              session_date=session, adjustment_status="INDEX_UNADJUSTED")
    metadata_path = Path(metadata["archived_path"] + ".metadata.json")
    verified = verify_archived_source(metadata_path, root / "source_files", provider_prefix="NSE Historical Index Data")
    parsed = load_nifty50_history(verified["archived_path"])
    if session not in {row.session_date for row in parsed}:
        raise ValueError(f"Metadata session {session} is not present in the imported Nifty data")
    dest = root / "index" / f"nifty50_{parsed[0].session_date}_{parsed[-1].session_date}_{metadata['sha256'][:12]}.csv"
    _write_csv(dest, ["date", "open", "high", "low", "close", "shares_traded", "turnover_crore",
                      "source_sha256", "source_filename"],
               ({"date": x.session_date, "open": x.open, "high": x.high, "low": x.low,
                 "close": x.close, "shares_traded": x.shares_traded, "turnover_crore": x.turnover_crore,
                 "source_sha256": metadata["sha256"], "source_filename": path.name} for x in parsed))
    print(json.dumps({"rows": len(parsed), "archive": metadata["archived_path"], "output": str(dest)}, indent=2))
    return dest


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Import official NSE daily files; no trading actions")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("bhavcopy", "nifty50"):
        cmd = sub.add_parser(name)
        cmd.add_argument("file", type=Path)
        cmd.add_argument("--session", required=True, help="NSE session date YYYY-MM-DD")
        cmd.add_argument("--data-root", type=Path, default=Path(__file__).resolve().parents[1] / "data" / "paper_trading")
    review = sub.add_parser("approve-source", help="record explicit review of an archived official NSE source")
    review.add_argument("metadata", type=Path)
    review.add_argument("--source-reference", required=True, help="Official NSE HTTPS page/file URL reviewed")
    review.add_argument("--reviewer", required=True)
    review.add_argument("--data-root", type=Path, default=Path(__file__).resolve().parents[1] / "data" / "paper_trading")
    args = parser.parse_args(argv)
    if args.command == "approve-source":
        event=approve_official_source(args.metadata, args.data_root / "source_files",
            args.data_root / "source_approvals.jsonl", source_reference=args.source_reference,
            reviewer=args.reviewer)
        print(json.dumps(event,indent=2))
    elif args.command == "bhavcopy":
        import_bhavcopy(args.file, args.data_root, args.session)
    else:
        import_nifty(args.file, args.data_root, args.session)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
