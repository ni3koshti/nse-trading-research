"""Read-only OHLCV and data-quality validation for the provider pilot."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd


def candles_to_frame(candles: list) -> pd.DataFrame:
    records = []
    for candle in candles:
        if not isinstance(candle, list) or len(candle) < 6:
            continue
        records.append({
            "timestamp": candle[0],
            "open": candle[1],
            "high": candle[2],
            "low": candle[3],
            "close": candle[4],
            "volume": candle[5],
        })
    frame = pd.DataFrame(records)
    if frame.empty:
        return frame
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], errors="coerce")
    for field in ("open", "high", "low", "close", "volume"):
        frame[field] = pd.to_numeric(frame[field], errors="coerce")
    frame = frame.sort_values("timestamp").drop_duplicates("timestamp", keep=False)
    return frame.reset_index(drop=True)


def validate_candles(candles: list) -> dict:
    issues = []
    invalid_rows = 0
    timestamps = pd.to_datetime(
        [candle[0] for candle in candles if isinstance(candle, list) and candle],
        errors="coerce",
    )
    duplicate_count = int(timestamps.duplicated(keep=False).sum()) if len(timestamps) else 0
    if duplicate_count:
        issues.append("DUPLICATE_OBSERVATIONS")
    frame = candles_to_frame(candles)
    if frame.empty:
        return {
            "observations": 0,
            "first_date": None,
            "last_date": None,
            "duplicates": duplicate_count,
            "missing_dates": 0,
            "invalid_rows": 0,
            "zero_volume_rows": 0,
            "issues": issues or ["NO_CANDLES"],
        }
    numeric = frame[["open", "high", "low", "close", "volume"]]
    nonfinite = ~np.isfinite(numeric.to_numpy(dtype=float))
    nonpositive = numeric[["open", "high", "low", "close"]].le(0).to_numpy()
    negative_volume = numeric["volume"].lt(0).to_numpy()
    invalid_ohlc = (
        (frame["high"] < frame["low"])
        | (frame["high"] < frame[["open", "close"]].max(axis=1))
        | (frame["low"] > frame[["open", "close"]].min(axis=1))
    ).to_numpy()
    invalid_mask = nonfinite.any(axis=1) | nonpositive.any(axis=1) | negative_volume | invalid_ohlc
    invalid_rows = int(invalid_mask.sum())
    zero_volume_rows = int(frame["volume"].eq(0).sum())
    if duplicate_count:
        issues.append("DUPLICATE_OBSERVATIONS")
    if invalid_rows:
        issues.append("INVALID_OHLCV")
    if zero_volume_rows:
        issues.append("ZERO_VOLUME")

    return {
        "observations": len(frame),
        "first_date": frame["timestamp"].min().strftime("%Y-%m-%d") if frame["timestamp"].notna().any() else None,
        "last_date": frame["timestamp"].max().strftime("%Y-%m-%d") if frame["timestamp"].notna().any() else None,
        "duplicates": duplicate_count,
        "missing_dates": 0,
        "invalid_rows": invalid_rows,
        "zero_volume_rows": zero_volume_rows,
        "issues": issues,
    }
