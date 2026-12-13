"""Optional official NSE Bhavcopy cross-check for the Angel One pilot."""
from __future__ import annotations

from pathlib import Path

from paper_trading.ingest import load_udiff_bhavcopy


def crosscheck_symbol(path: str | Path, symbol: str, candles: list,
                      *, expected_session: str | None = None) -> dict:
    result = load_udiff_bhavcopy(path, expected_session=expected_session)
    nse_rows = {row.session_date: row for row in result.rows
                if row.symbol.upper() == symbol.upper() and row.series == "EQ"}
    compared = []
    for candle in candles:
        if not isinstance(candle, list) or len(candle) < 6:
            continue
        try:
            session = str(candle[0]).split("T", 1)[0]
            if session not in nse_rows:
                continue
            row = nse_rows[session]
            compared.append({
                "date": session,
                "angel_open": float(candle[1]),
                "nse_open": float(row.open),
                "angel_high": float(candle[2]),
                "nse_high": float(row.high),
                "angel_low": float(candle[3]),
                "nse_low": float(row.low),
                "angel_close": float(candle[4]),
                "nse_close": float(row.close),
                "angel_volume": float(candle[5]),
                "nse_volume": row.volume,
            })
        except (TypeError, ValueError):
            continue
    return {
        "symbol": symbol,
        "source_sha256": result.source_sha256,
        "nse_sessions_available": len(nse_rows),
        "overlapping_observations": len(compared),
        "comparisons": compared,
    }
