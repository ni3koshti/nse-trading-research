"""Shared indicator, data-gating, market-filter, and output helpers."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
import logging
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from indicators import calculate_indicators

SIGNAL_COLUMNS = ["date", "symbol", "entry_reference_price", "ATR14", "RSI14",
                  "EMA20", "EMA50", "MACD", "relative_volume", "strategy"]
LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class StrategyConfig:
    ema_fast_period: int = 20
    ema_slow_period: int = 50
    rsi_period: int = 14
    macd_fast_period: int = 12
    macd_slow_period: int = 26
    macd_signal_period: int = 9
    atr_period: int = 14
    relative_volume_period: int = 20
    min_history_sessions: int = 252
    breakout_lookback: int = 20
    breakout_rsi_min: float = 55.0
    breakout_relative_volume_min: float = 1.5
    pullback_rsi_min: float = 50.0
    pullback_relative_volume_min: float = 1.0
    pullback_lookback: int = 5
    pullback_ema_tolerance: float = 0.02
    nifty_ema_fast_period: int = 20
    nifty_ema_slow_period: int = 50

    def __post_init__(self):
        positive = (self.ema_fast_period, self.ema_slow_period, self.rsi_period,
                    self.macd_fast_period, self.macd_slow_period,
                    self.macd_signal_period, self.atr_period,
                    self.relative_volume_period, self.min_history_sessions,
                    self.breakout_lookback, self.pullback_lookback,
                    self.nifty_ema_fast_period, self.nifty_ema_slow_period)
        if any(value < 1 for value in positive):
            raise ValueError("Periods and minimum history must be positive integers")
        if self.pullback_ema_tolerance < 0:
            raise ValueError("pullback_ema_tolerance cannot be negative")


DEFAULT_CONFIG = StrategyConfig()


def default_completed_through() -> pd.Timestamp:
    """Use only dates before today in India, guarding against an in-progress bar."""
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    return pd.Timestamp(today - timedelta(days=1))


def _truthy(series: pd.Series) -> pd.Series:
    return series.map(lambda value: value if isinstance(value, bool) else
                      str(value).strip().lower() in {"true", "1", "yes"})


def _safe_float_array(series: pd.Series) -> np.ndarray:
    try:
        return pd.to_numeric(series, errors="coerce").to_numpy(dtype=float, na_value=np.nan)
    except (OverflowError, TypeError, ValueError):
        values = np.full(len(series), np.nan, dtype=float)
        for position, value in enumerate(series.to_numpy()):
            try:
                values[position] = float(value)
            except (TypeError, ValueError, OverflowError):
                continue
        return values


def _prepare_normalized_history(
    frame: pd.DataFrame, *, source_name: str = "<frame>", completed_through=None
) -> pd.DataFrame:
    """Validate and filter an already-loaded normalized history DataFrame."""
    required = {"Date", "Open", "High", "Low", "Close", "Volume",
                "valid_price_observation", "valid_session_count"}
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError(f"{source_name} is not a normalized history; missing {', '.join(missing)}")
    frame = frame.copy()
    frame["Date"] = pd.to_datetime(frame.Date, errors="coerce").dt.normalize()
    frame["valid_price_observation"] = _truthy(frame.valid_price_observation)
    frame = frame.loc[frame.valid_price_observation & frame.Date.notna()].copy()
    frame = frame.sort_values("Date").drop_duplicates("Date", keep=False)
    if completed_through is not None:
        cutoff = pd.Timestamp(completed_through).normalize()
        frame = frame.loc[frame.Date <= cutoff]
    for col in ["Open", "High", "Low", "Close", "Volume", "valid_session_count"]:
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    frame = frame.dropna(subset=["Open", "High", "Low", "Close", "Volume"])
    frame = frame.loc[(frame[["Open", "High", "Low", "Close"]] > 0).all(axis=1) &
                      (frame.Volume >= 0)]
    return frame.sort_values("Date").reset_index(drop=True)


def load_normalized_history(path: str | Path, completed_through=None) -> pd.DataFrame:
    """Read a normalized history; fail closed if normalized-quality flags are absent."""
    frame = pd.read_csv(path)
    return _prepare_normalized_history(frame, source_name=str(path), completed_through=completed_through)


def add_indicators(frame: pd.DataFrame, config: StrategyConfig = DEFAULT_CONFIG,
                   *, nifty: bool = False,
                   legacy_relative_volume_zero_denominator: bool = False) -> pd.DataFrame:
    """Calculate strict indicators; historical reproduction must opt into legacy relative volume."""
    fast = config.nifty_ema_fast_period if nifty else config.ema_fast_period
    slow = config.nifty_ema_slow_period if nifty else config.ema_slow_period
    df = calculate_indicators(
        frame,
        ema_fast_period=fast,
        ema_slow_period=slow,
        rsi_period=config.rsi_period,
        macd_fast_period=config.macd_fast_period,
        macd_slow_period=config.macd_slow_period,
        macd_signal_period=config.macd_signal_period,
        atr_period=config.atr_period,
        relative_volume_period=config.relative_volume_period,
        sort_by_date=True,
        legacy_relative_volume_zero_denominator=legacy_relative_volume_zero_denominator,
    )
    df["PRIOR_20_SESSION_HIGH"] = df.High.shift(1).rolling(
        config.breakout_lookback, min_periods=config.breakout_lookback).max()
    tolerance = config.pullback_ema_tolerance
    df["RECENT_EMA20_RETRACEMENT"] = (
        (df.Low >= df.EMA20 * (1 - tolerance)) &
        (df.Low <= df.EMA20 * (1 + tolerance))
    ).shift(1).rolling(config.pullback_lookback,
                       min_periods=config.pullback_lookback).max().eq(1)
    df["PREVIOUS_CLOSE_AT_OR_BELOW_EMA20"] = df.Close.shift(1).le(df.EMA20.shift(1))
    df["VALID_HISTORY"] = pd.to_numeric(df.valid_session_count, errors="coerce").ge(
        config.min_history_sessions)
    return df


def valid_signal_inputs(frame: pd.DataFrame, symbol: str, strategy: str,
                        *, additional_fields=(),
                        candidate_mask: pd.Series | None = None,
                        historical_compatibility: bool = False) -> pd.Series:
    """Mark finite, usable signal inputs and log explicit reasons for rejected rows."""
    required = ("Open", "High", "Low", "Close", "ATR14", "RSI14", "EMA20", "EMA50", "MACD",
                "MACD_SIGNAL", "RELATIVE_VOLUME", "Volume", *additional_fields)
    missing = [field for field in required if field not in frame]
    valid = pd.Series(not missing, index=frame.index, dtype=bool)
    numeric = {}
    for field in required:
        if field in frame:
            numeric[field] = _safe_float_array(frame[field])

    legacy_infinity = np.zeros(len(frame), dtype=bool)
    if historical_compatibility and "AVG_VOLUME_PREVIOUS" in frame:
        average = _safe_float_array(frame["AVG_VOLUME_PREVIOUS"])
        volume = numeric.get("Volume", np.full(len(frame), np.nan))
        relative_volume = numeric.get("RELATIVE_VOLUME", np.full(len(frame), np.nan))
        legacy_infinity = (np.isposinf(relative_volume) & (average == 0) & (volume > 0))

    for field in required:
        if field in numeric:
            finite = np.isfinite(numeric[field])
            if field == "RELATIVE_VOLUME" and historical_compatibility:
                finite |= legacy_infinity
            valid &= finite

    for field in ("Open", "High", "Low", "Close", "ATR14", "RELATIVE_VOLUME", "Volume"):
        if field in numeric:
            valid &= numeric[field] > 0
    if all(field in numeric for field in ("Open", "High", "Low", "Close")):
        valid &= (numeric["High"] >= np.maximum(numeric["Open"], numeric["Close"]))
        valid &= (numeric["Low"] <= np.minimum(numeric["Open"], numeric["Close"]))
        valid &= numeric["High"] >= numeric["Low"]
    valid_history = (frame["VALID_HISTORY"].fillna(False).astype(bool)
                    if "VALID_HISTORY" in frame else pd.Series(True, index=frame.index))
    candidate = (pd.Series(True, index=frame.index) if candidate_mask is None
                 else candidate_mask.reindex(frame.index).fillna(False).astype(bool))
    for position in np.flatnonzero(valid_history.to_numpy() & candidate.to_numpy() & ~valid.to_numpy()):
        reasons = []
        if missing:
            reasons.extend(f"MISSING_REQUIRED_FIELD:{field}" for field in missing)
        for field in required:
            if field in numeric and not np.isfinite(numeric[field][position]):
                if field == "RELATIVE_VOLUME" and legacy_infinity[position]:
                    continue
                reasons.append(f"NONFINITE:{field}")
        for field in ("Open", "High", "Low", "Close", "ATR14"):
            if field in numeric and np.isfinite(numeric[field][position]) and numeric[field][position] <= 0:
                reasons.append(f"NONPOSITIVE:{field}")
        if (all(field in numeric and np.isfinite(numeric[field][position])
                for field in ("Open", "High", "Low", "Close")) and
                not (numeric["High"][position] >= max(numeric["Open"][position], numeric["Close"][position]) and
                     numeric["Low"][position] <= min(numeric["Open"][position], numeric["Close"][position]) and
                     numeric["High"][position] >= numeric["Low"][position])):
            reasons.append("INVALID_OHLC_RELATIONSHIP")
        if reasons:
            LOGGER.warning("Rejected %s signal input for %s on %s: %s",
                           strategy, symbol, frame.iloc[position].get("Date", "unknown"),
                           ";".join(reasons))
    return valid


def add_nifty_filter(stock: pd.DataFrame, nifty: pd.DataFrame,
                     config: StrategyConfig = DEFAULT_CONFIG) -> pd.DataFrame:
    """Join index state on the exact date; never carry an index value forward."""
    stock = stock.drop(columns=["NIFTY_BULLISH"], errors="ignore")
    market = add_indicators(nifty, config, nifty=True)
    market["NIFTY_BULLISH"] = (market.Close > market.EMA50) & (market.EMA20 > market.EMA50)
    result = stock.merge(market[["Date", "NIFTY_BULLISH"]], on="Date", how="left",
                         validate="many_to_one")
    result["NIFTY_BULLISH"] = result.NIFTY_BULLISH.map(
        lambda value: bool(value) if pd.notna(value) else False)
    return result


def format_signals(frame: pd.DataFrame, symbol: str, strategy: str,
                   condition: pd.Series, *,
                   historical_compatibility: bool = False) -> pd.DataFrame:
    if frame.empty:
        return pd.DataFrame(columns=SIGNAL_COLUMNS)
    chosen = frame.loc[condition.fillna(False)].copy()
    if chosen.empty:
        return pd.DataFrame(columns=SIGNAL_COLUMNS)
    output = pd.DataFrame({
        "date": chosen.Date.dt.strftime("%Y-%m-%d"),
        "symbol": symbol,
        "entry_reference_price": chosen.Close,
        "ATR14": chosen.ATR14,
        "RSI14": chosen.RSI14,
        "EMA20": chosen.EMA20,
        "EMA50": chosen.EMA50,
        "MACD": chosen.MACD,
        "relative_volume": chosen.RELATIVE_VOLUME,
        "strategy": strategy,
    })
    numeric_fields = ["entry_reference_price", "ATR14", "RSI14", "EMA20", "EMA50",
                      "MACD", "relative_volume"]
    values = np.column_stack([_safe_float_array(output[field]) for field in numeric_fields])
    finite = np.isfinite(values)
    if historical_compatibility and "AVG_VOLUME_PREVIOUS" in chosen:
        average = _safe_float_array(chosen["AVG_VOLUME_PREVIOUS"])
        volume = _safe_float_array(chosen["Volume"])
        legacy_infinity = (np.isposinf(values[:, numeric_fields.index("relative_volume")]) &
                           (average == 0) & (volume > 0))
        finite[:, numeric_fields.index("relative_volume")] |= legacy_infinity
    valid = (finite.all(axis=1) & (values[:, 0] > 0) & (values[:, 1] > 0) &
             (values[:, 2] >= 0) & (values[:, 2] <= 100))
    for position in np.flatnonzero(~valid):
        invalid_fields = [field for index, field in enumerate(numeric_fields)
                          if not finite[position, index]]
        LOGGER.error("Suppressed %s signal for %s on %s: INVALID_OR_NONFINITE_OUTPUT:%s",
                     strategy, symbol, chosen.iloc[position].Date,
                     ",".join(invalid_fields) or "NONPOSITIVE_PRICE_OR_ATR")
    output = output.loc[valid]
    return output[SIGNAL_COLUMNS].reset_index(drop=True)


def evaluate_symbol(path: str | Path, nifty_frame: pd.DataFrame,
                    config: StrategyConfig = DEFAULT_CONFIG,
                    completed_through=None, *,
                    legacy_relative_volume_zero_denominator: bool = False) -> pd.DataFrame:
    frame = load_normalized_history(path, completed_through=completed_through)
    if frame.empty:
        return frame
    # Keep the full valid history for indicator warm-up; eligibility only gates
    # candidate signal rows, never the indicator input series.
    return add_nifty_filter(
        add_indicators(frame, config,
                       legacy_relative_volume_zero_denominator=legacy_relative_volume_zero_denominator),
        nifty_frame, config)
