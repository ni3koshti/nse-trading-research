"""NSE daily EMA20 pullback and reclaim signal rules."""
from __future__ import annotations

import pandas as pd

from .common import DEFAULT_CONFIG, StrategyConfig, evaluate_symbol, format_signals


def signals_from_frame(frame: pd.DataFrame, symbol: str,
                       config: StrategyConfig = DEFAULT_CONFIG) -> pd.DataFrame:
    condition = (
        frame.VALID_HISTORY & (frame.EMA20 > frame.EMA50) &
        (frame.Close > frame.EMA50) & frame.RECENT_EMA20_RETRACEMENT &
        frame.PREVIOUS_CLOSE_AT_OR_BELOW_EMA20 & (frame.Close > frame.EMA20) &
        (frame.RSI14 > config.pullback_rsi_min) &
        (frame.MACD > frame.MACD_SIGNAL) &
        (frame.RELATIVE_VOLUME > config.pullback_relative_volume_min) &
        (frame.Volume > 0) & frame.NIFTY_BULLISH &
        frame[["ATR14", "RSI14", "RELATIVE_VOLUME"]].notna().all(axis=1)
    )
    return format_signals(frame, symbol, "PULLBACK", condition)


def generate_signals(path, nifty_frame: pd.DataFrame,
                     config: StrategyConfig = DEFAULT_CONFIG,
                     completed_through=None) -> pd.DataFrame:
    return signals_from_frame(evaluate_symbol(path, nifty_frame, config, completed_through),
                              path.stem if hasattr(path, "stem") else str(path).split("/")[-1].removesuffix(".csv"), config)
