"""NSE daily 20-session high breakout signal rules."""
from __future__ import annotations

import pandas as pd

from .common import (DEFAULT_CONFIG, StrategyConfig, evaluate_symbol, format_signals,
                     valid_signal_inputs)


def signals_from_frame(frame: pd.DataFrame, symbol: str,
                       config: StrategyConfig = DEFAULT_CONFIG, *,
                       historical_compatibility: bool = False) -> pd.DataFrame:
    potential = (
        frame.VALID_HISTORY & (frame.EMA20 > frame.EMA50) &
        (frame.Close > frame.EMA20) & (frame.Close > frame.EMA50) &
        (frame.Close > frame.PRIOR_20_SESSION_HIGH) &
        (frame.MACD > frame.MACD_SIGNAL) &
        (frame.Volume > 0) & frame.NIFTY_BULLISH
    )
    valid_inputs = valid_signal_inputs(
        frame, symbol, "BREAKOUT", additional_fields=("PRIOR_20_SESSION_HIGH",),
        candidate_mask=potential, historical_compatibility=historical_compatibility)
    condition = (potential & (frame.RSI14 > config.breakout_rsi_min) &
                 (frame.RELATIVE_VOLUME > config.breakout_relative_volume_min) & valid_inputs)
    return format_signals(frame, symbol, "BREAKOUT", condition,
                          historical_compatibility=historical_compatibility)


def generate_signals(path, nifty_frame: pd.DataFrame,
                     config: StrategyConfig = DEFAULT_CONFIG,
                     completed_through=None) -> pd.DataFrame:
    return signals_from_frame(evaluate_symbol(path, nifty_frame, config, completed_through),
                              path.stem if hasattr(path, "stem") else str(path).split("/")[-1].removesuffix(".csv"), config)
