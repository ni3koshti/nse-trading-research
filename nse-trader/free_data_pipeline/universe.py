"""Export the eligible Main Board and SME security universe."""
from __future__ import annotations

from pathlib import Path

from .registry import Registry


def export_universe(db_path: str | Path, output_csv: str | Path) -> int:
    db_path, output_csv = Path(db_path), Path(output_csv)
    registry = Registry(db_path)
    try:
        rows = registry.connection.execute(
            """
            SELECT isin, symbol, company_name, exchange_segment, series,
                   security_type, listing_status, suspended, mapping_status,
                   segment, source, effective_date, last_update_date
            FROM securities
            WHERE security_type='EQUITY'
              AND suspended=0
              AND mapping_status LIKE '%VERIFIED%'
            ORDER BY segment, symbol
            """
        ).fetchall()
    finally:
        registry.close()
    import csv
    output_csv.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "isin", "symbol", "company_name", "exchange_segment", "series",
        "security_type", "listing_status", "suspended", "mapping_status",
        "segment", "source", "effective_date", "last_update_date",
    ]
    with output_csv.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(fields)
        writer.writerows(rows)
    return len(rows)
