"""Shared indicator, data-gating, market-filter, and output helpers."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

SIGNAL_COLUMNS = ["date", "symbol", "entry_reference_price", "ATR14", "RSI14",
                  "EMA20", "EMA50", "MACD", "relative_volume", "strategy"]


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


def load_normalized_history(path: str | Path, completed_through=None) -> pd.DataFrame:
    """Read a normalized history; fail closed if normalized-quality flags are absent."""
    frame = pd.read_csv(path)
    required = {"Date", "Open", "High", "Low", "Close", "Volume",
                "valid_price_observation", "valid_session_count"}
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError(f"{path} is not a normalized history; missing {', '.join(missing)}")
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


def add_indicators(frame: pd.DataFrame, config: StrategyConfig = DEFAULT_CONFIG,
                   *, nifty: bool = False) -> pd.DataFrame:
    """Calculate indicators in valid-observation order without future data."""
    df = frame.copy().sort_values("Date").reset_index(drop=True)
    fast = config.nifty_ema_fast_period if nifty else config.ema_fast_period
    slow = config.nifty_ema_slow_period if nifty else config.ema_slow_period
    df["EMA20"] = df.Close.ewm(span=fast, adjust=False).mean()
    df["EMA50"] = df.Close.ewm(span=slow, adjust=False).mean()

    delta = df.Close.diff()
    avg_gain = delta.clip(lower=0).ewm(alpha=1 / config.rsi_period, adjust=False,
                                       min_periods=config.rsi_period).mean()
    avg_loss = (-delta.clip(upper=0)).ewm(alpha=1 / config.rsi_period, adjust=False,
                                          min_periods=config.rsi_period).mean()
    rs = avg_gain / avg_loss
    df["RSI14"] = 100 - 100 / (1 + rs)
    df.loc[(avg_loss == 0) & (avg_gain > 0), "RSI14"] = 100.0
    df.loc[(avg_gain == 0) & (avg_loss > 0), "RSI14"] = 0.0

    macd_fast = df.Close.ewm(span=config.macd_fast_period, adjust=False).mean()
    macd_slow = df.Close.ewm(span=config.macd_slow_period, adjust=False).mean()
    df["MACD"] = macd_fast - macd_slow
    df["MACD_SIGNAL"] = df.MACD.ewm(span=config.macd_signal_period,
                                    adjust=False).mean()
    df["AVG_VOLUME_PREVIOUS"] = df.Volume.shift(1).rolling(
        config.relative_volume_period, min_periods=config.relative_volume_period).mean()
    df["RELATIVE_VOLUME"] = df.Volume / df.AVG_VOLUME_PREVIOUS

    previous_close = df.Close.shift(1)
    tr = pd.concat([df.High - df.Low, (df.High - previous_close).abs(),
                    (df.Low - previous_close).abs()], axis=1).max(axis=1)
    atr = pd.Series(float("nan"), index=df.index, dtype=float)
    period = config.atr_period
    if len(df) >= period:
        atr.iloc[period - 1] = tr.iloc[:period].mean()
        for i in range(period, len(df)):
            atr.iloc[i] = (atr.iloc[i - 1] * (period - 1) + tr.iloc[i]) / period
    df["ATR14"] = atr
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
                   condition: pd.Series) -> pd.DataFrame:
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
    return output[SIGNAL_COLUMNS].reset_index(drop=True)


def evaluate_symbol(path: str | Path, nifty_frame: pd.DataFrame,
                    config: StrategyConfig = DEFAULT_CONFIG,
                    completed_through=None) -> pd.DataFrame:
    frame = load_normalized_history(path, completed_through=completed_through)
    if frame.empty:
        return frame
    # Keep the full valid history for indicator warm-up; eligibility only gates
    # candidate signal rows, never the indicator input series.
    return add_nifty_filter(add_indicators(frame, config), nifty_frame, config)
