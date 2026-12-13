"""Map NSE universe identities to Angel One instrument-master rows."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path

import pandas as pd
import re

from .instrument_master import parse_angel_row


def map_universe(universe_path: str | Path, master_rows: list[dict]) -> pd.DataFrame:
    universe = pd.read_csv(universe_path, dtype=str)
    required = {"Symbol", "ISIN Code"}
    missing = sorted(required - set(universe.columns))
    if missing:
        raise ValueError(f"Universe missing required columns: {', '.join(missing)}")

    parsed = [parse_angel_row(row) for row in master_rows]
    by_isin: dict[str, list[dict]] = defaultdict(list)
    by_symbol: dict[str, list[dict]] = defaultdict(list)
    for row in parsed:
        if row["exch_seg"].upper() == "NSE" and not row["expiry"]:
            if row["isin"]:
                by_isin[row["isin"].upper()].append(row)
            symbol = re.sub(r"-(EQ|SM|BE|BZ|ST|GS|GB)$",
                            "", row["symbol"].strip().upper())
            if symbol:
                by_symbol[symbol].append(row)

    records = []
    for row in universe.to_dict("records"):
        symbol = str(row.get("Symbol", "") or "").strip().upper()
        isin = str(row.get("ISIN Code", "") or "").strip().upper()
        candidates = by_isin.get(isin, []) if isin else []
        mapping_source = "ISIN" if candidates else ""
        if not candidates:
            candidates = by_symbol.get(symbol, [])
            mapping_source = "SYMBOL" if candidates else ""
        unique = {
            (candidate["token"], candidate["symbol"], candidate["name"], candidate["instrumenttype"])
            for candidate in candidates
        }
        if len(unique) == 1:
            match = unique.pop()
            status = "MAPPED"
            token, master_symbol, name, instrument_type = match
        elif len(unique) > 1:
            status = "AMBIGUOUS"
            token, master_symbol, name, instrument_type = "", "", "", ""
        else:
            status = "UNMAPPED"
            token, master_symbol, name, instrument_type = "", "", "", ""
        records.append({
            "symbol": symbol,
            "isin": isin,
            "company_name": str(row.get("Company Name", "") or ""),
            "industry": str(row.get("Industry", "") or ""),
            "mapping_status": status,
            "mapping_source": mapping_source,
            "angel_token": token,
            "angel_symbol": master_symbol,
            "angel_name": name,
            "instrument_type": instrument_type,
        })
    return pd.DataFrame(records)
