"""Download and parse the official Angel One NSE instrument master."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import time

import requests


INSTRUMENT_MASTER_URL = (
    "https://margincalculator.angelone.in/OpenAPI_File/files/OpenAPIScripMaster.json"
)


def download_instrument_master(output_dir: str | Path,
                               session: requests.Session | None = None,
                               max_attempts: int = 4) -> dict:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    session = session or requests.Session()
    delay = 1.0
    for attempt in range(max_attempts):
        try:
            response = session.get(INSTRUMENT_MASTER_URL, timeout=60)
        except requests.RequestException as exc:
            if attempt == max_attempts - 1:
                raise RuntimeError(f"Instrument-master download failed: {exc}") from exc
            time.sleep(delay)
            delay *= 2
            continue
        if response.status_code in {429, 500, 502, 503, 504} and attempt + 1 < max_attempts:
            time.sleep(delay)
            delay *= 2
            continue
        response.raise_for_status()
        break
    data = response.json()
    digest = hashlib.sha256(response.content).hexdigest()
    raw_path = output_dir / "angel_scrip_master.json"
    raw_path.write_bytes(response.content)
    rows = [
        row for row in data
        if str(row.get("exch_seg", "")).upper() == "NSE"
    ]
    return {
        "instrument_master_url": INSTRUMENT_MASTER_URL,
        "source_sha256": digest,
        "raw_file": str(raw_path),
        "nse_rows": len(rows),
        "rows": rows,
    }


def parse_angel_row(row: dict) -> dict:
    isin = row.get("isin") or row.get("ISIN") or row.get("isin_code")
    symbol = str(row.get("symbol", "") or "").strip()
    instrument_type = str(row.get("instrumenttype", "") or "").strip()
    if not instrument_type and symbol.upper().endswith("-EQ"):
        instrument_type = "EQ"
    elif not instrument_type and symbol.upper().endswith("-SM"):
        instrument_type = "SM"
    return {
        "token": str(row.get("token", "") or ""),
        "symbol": symbol,
        "name": str(row.get("name", "") or "").strip(),
        "isin": "" if isin is None else str(isin).strip(),
        "instrumenttype": instrument_type,
        "exch_seg": str(row.get("exch_seg", "") or "").strip(),
        "expiry": str(row.get("expiry", "") or "").strip(),
    }

