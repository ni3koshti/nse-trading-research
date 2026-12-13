"""Representative Angel One pilot orchestration."""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
import time

import pandas as pd

from .angel_adapter import AngelOnePilotError, AngelOneReadOnlyClient
from .instrument_master import download_instrument_master
from .mapping import map_universe
from .validator import validate_candles
from .nse_crosscheck import crosscheck_symbol


PILOT_SELECTION = [
    ("RELIANCE.NS", "Large-cap", "RELIANCE"),
    ("HDFCBANK.NS", "Bank / large-cap", "HDFCBANK"),
    ("ICICIBANK.NS", "Bank / large-cap", "ICICIBANK"),
    ("SBIN.NS", "Bank / large-cap", "SBIN"),
    ("TCS.NS", "Large-cap", "TCS"),
    ("INFY.NS", "Large-cap", "INFY"),
    ("LT.NS", "Large-cap", "LT"),
    ("BHARTIARTL.NS", "Large-cap", "BHARTIARTL"),
    ("TATAPOWER.NS", "Mid-cap / other", "TATAPOWER"),
    ("PERSISTENT.NS", "Mid-cap / technology", "PERSISTENT"),
    ("VOLTAS.NS", "Mid-cap / manufacturing", "VOLTAS"),
    ("TITAN.NS", "Large-cap", "TITAN"),
    ("BAJFINANCE.NS", "NBFC", "BAJFINANCE"),
    ("CHOLAFIN.NS", "NBFC", "CHOLAFIN"),
    ("LICHSGFIN.NS", "NBFC", "LICHSGFIN"),
    ("SBILIFE.NS", "Insurance", "SBILIFE"),
    ("HDFCLIFE.NS", "Insurance", "HDFCLIFE"),
    ("ICICIGI.NS", "Insurance", "ICICIGI"),
    ("SME-NOT-IN-CURRENT-UNIVERSE", "SME", "SME-NOT-AVAILABLE"),
    ("SMALLCAP-CANDIDATE-NOT-CLASSIFIED", "Small-cap", "NOT-IN-MARKET-CAP-DATA"),
]


def run_universe_pilot(nse_dir: str | Path, output_dir: str | Path,
                       *, authenticate: bool = False,
                       nse_bhavcopy: str | Path | None = None,
                       nse_session: str | None = None) -> dict:
    nse_dir = Path(nse_dir)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    universe_path = nse_dir / "data" / "nifty500_universe.csv"

    master = download_instrument_master(output_dir)
    mappings = map_universe(universe_path, master["rows"])
    universe_symbols = set(mappings["symbol"])

    selected_rows = []
    unresolved = []
    for yahoo_symbol, segment, symbol in PILOT_SELECTION:
        symbol = symbol if not symbol.startswith("NOT-") else ""
        if symbol and symbol in universe_symbols:
            selected = mappings.loc[mappings["symbol"].eq(symbol)].iloc[0].to_dict()
            selected["pilot_segment"] = segment
            selected_rows.append(selected)
        else:
            unresolved.append({"candidate": yahoo_symbol, "segment": segment,
                               "status": "NOT_IN_CURRENT_UNIVERSE"})
    selection = pd.DataFrame(selected_rows)

    result = {
        "status": "CONDITIONAL_GO" if selection.shape[0] else "NO_GO",
        "selected_candidates": len(PILOT_SELECTION),
        "selected_mapped": int(selection.mapping_status.eq("MAPPED").sum()) if not selection.empty else 0,
        "selected_unmapped": int(selection.mapping_status.ne("MAPPED").sum()) if not selection.empty else 0,
        "instrument_master": {
            "source_url": master["instrument_master_url"],
            "source_sha256": master["source_sha256"],
            "nse_rows": master["nse_rows"],
            "raw_file": master["raw_file"],
        },
        "unresolved": unresolved,
        "mapping_summary": (selection.to_dict("records") if not selection.empty else []),
        "authentication": "NOT_ATTEMPTED",
        "historical": [],
        "limitations": [
            "Angel One credentials are not configured in this session.",
            "SME is absent from the existing 495-company Main Board universe.",
            "Small-cap classification is absent from the existing universe.",
            "A live NSE/Angel One price cross-check was not attempted.",
            "Corporate-action and adjustment basis remain unresolved.",
        ],
    }
    (output_dir / "mapping_report.json").write_text(
        json.dumps(result, indent=2, sort_keys=True, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    if not selection.empty:
        selection.to_csv(output_dir / "instrument_mappings.csv", index=False)

    if authenticate:
        client = AngelOneReadOnlyClient()
        auth = client.authenticate_interactive()
        result["authentication"] = auth
        # Authentication is intentionally separate from unattended scheduling.
        end = date.today()
        start = end - timedelta(days=365 * 4)
        historical = []
        for record in selection.loc[selection.mapping_status.eq("MAPPED")].to_dict("records"):
            token = record["angel_token"]
            if not token:
                continue
            symbol = record["symbol"]
            try:
                candles = client.get_historical(token, start.isoformat(), end.isoformat())
                quality = validate_candles(candles)
                record = {"symbol": symbol, "token": token,
                          "quality": quality, "candle_count": len(candles)}
                if nse_bhavcopy:
                    try:
                        record["nse_crosscheck"] = crosscheck_symbol(
                            nse_bhavcopy, symbol, candles,
                            expected_session=nse_session,
                        )
                    except Exception as exc:
                        record["nse_crosscheck"] = {
                            "status": "UNAVAILABLE",
                            "error": f"{type(exc).__name__}",
                        }
                historical.append(record)
            except AngelOnePilotError as exc:
                historical.append({"symbol": symbol, "token": token,
                                   "quality": {"issues": ["PROVIDER_ERROR"]},
                                   "error": str(exc)})
            time.sleep(1.0)
        result["historical"] = historical
        (output_dir / "mapping_report.json").write_text(
            json.dumps(result, indent=2, sort_keys=True, allow_nan=False) + "\n",
            encoding="utf-8",
        )
    return result
