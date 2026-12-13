"""Phase 3 NSE daily momentum-breakout and EMA20-pullback swing scanner.

This module intentionally reuses ``indicators.calculate_indicators`` and the
existing strategy data-gating helpers. It does not place orders or calculate
entry, stop-loss, target or position size.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import sqlite3
import time
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd

from indicators import calculate_indicators
from strategies.common import load_normalized_history, valid_signal_inputs


@dataclass(frozen=True)
class SwingConfig:
    breakout_lookback: int = 20
    relative_volume_min: float = 1.5
    momentum_sessions: int = 126
    momentum_exclude_sessions: int = 5
    rsi_min: float = 55.0
    pullback_rsi_min: float = 50.0
    pullback_ema_tolerance: float = 0.02
    pullback_lookback: int = 5
    minimum_valid_observations: int = 252

    def __post_init__(self) -> None:
        positive = (
            self.breakout_lookback,
            self.momentum_sessions,
            self.pullback_lookback,
            self.minimum_valid_observations,
        )
        if any(value < 1 for value in positive):
            raise ValueError("Swing periods must be positive")
        if self.momentum_exclude_sessions < 0:
            raise ValueError("momentum_exclude_sessions cannot be negative")
        if self.relative_volume_min < 0 or self.pullback_ema_tolerance < 0:
            raise ValueError("Swing thresholds cannot be negative")
        if not 0 <= self.rsi_min <= 100 or not 0 <= self.pullback_rsi_min <= 100:
            raise ValueError("RSI thresholds must be from 0 to 100")


DEFAULT_SWING_CONFIG = SwingConfig()


def completed_weekly_frame(frame: pd.DataFrame) -> pd.DataFrame:
    """Aggregate only completed daily observations into Monday-week candles."""
    result = frame.copy()
    if "Date" not in result:
        return pd.DataFrame()
    result["Date"] = pd.to_datetime(result["Date"], errors="coerce")
    result = result.loc[result.Date.notna()].sort_values("Date").set_index("Date")
    required = {"Open", "High", "Low", "Close", "Volume"}
    if not required.issubset(result.columns):
        return pd.DataFrame()
    weekly = result.resample("W-FRI").agg({
        "Open": "first",
        "High": "max",
        "Low": "min",
        "Close": "last",
        "Volume": "sum",
    }).dropna()
    return weekly.reset_index()


def weekly_confirmation(frame: pd.DataFrame) -> tuple[str, dict]:
    weekly = completed_weekly_frame(frame)
    if len(weekly) < 50:
        return "UNAVAILABLE", {
            "weekly_trend": "UNAVAILABLE",
            "weekly_ema20_above_ema50": None,
            "weekly_close_above_ema20": None,
            "weekly_observations": len(weekly),
        }
    close = pd.to_numeric(weekly["Close"], errors="coerce")
    ema20 = close.ewm(span=20, adjust=False).mean()
    ema50 = close.ewm(span=50, adjust=False).mean()
    confirmed = bool(np.isfinite([close.iloc[-1], ema20.iloc[-1], ema50.iloc[-1]]).all()
                     and close.iloc[-1] > ema20.iloc[-1] and ema20.iloc[-1] > ema50.iloc[-1])
    trend = "BULLISH" if confirmed else "NOT_BULLISH"
    details = {
        "weekly_trend": trend,
        "weekly_ema20_above_ema50": bool(ema20.iloc[-1] > ema50.iloc[-1]),
        "weekly_close_above_ema20": bool(close.iloc[-1] > ema20.iloc[-1]),
        "weekly_observations": len(weekly),
    }
    return trend, details


def market_regime(nifty_frame: pd.DataFrame) -> tuple[str, dict]:
    if nifty_frame is None or nifty_frame.empty:
        return "UNAVAILABLE", {"nifty_close": None, "nifty_sma50": None,
                               "nifty_sma200": None, "weekly_trend": "UNAVAILABLE"}
    frame = nifty_frame.copy()
    if "Date" in frame:
        frame["Date"] = pd.to_datetime(frame["Date"], errors="coerce")
    frame = calculate_indicators(frame, sort_by_date=True)
    if frame.empty:
        return "UNAVAILABLE", {}
    row = frame.iloc[-1]
    close = float(row["Close"]) if np.isfinite(row["Close"]) else np.nan
    sma50 = float(row["SMA50"]) if np.isfinite(row["SMA50"]) else np.nan
    sma200 = float(row["SMA200"]) if np.isfinite(row["SMA200"]) else np.nan
    if not np.isfinite([close, sma50, sma200]).all():
        return "UNAVAILABLE", {"nifty_close": close, "nifty_sma50": sma50,
                               "nifty_sma200": sma200,
                               "weekly_trend": "UNAVAILABLE"}
    weekly_trend, weekly = weekly_confirmation(frame)
    bullish = close > sma50 and close > sma200 and weekly_trend == "BULLISH"
    details = {"nifty_close": close, "nifty_sma50": sma50,
               "nifty_sma200": sma200, **weekly}
    return ("BULLISH" if bullish else "NOT_BULLISH"), details


def volatility_adjusted_momentum(frame: pd.DataFrame,
                                 config: SwingConfig = DEFAULT_SWING_CONFIG) -> float | None:
    """Six-month return, excluding the latest week, divided by recent ATR-like volatility."""
    close = pd.to_numeric(frame["Close"], errors="coerce")
    if len(close) < config.momentum_sessions:
        return None
    start_index = len(close) - config.momentum_sessions
    excluded_index = len(close) - 1 - config.momentum_exclude_sessions
    start = close.iloc[start_index]
    recent = close.iloc[excluded_index]
    if not np.isfinite([start, recent]).all() or start <= 0:
        return None
    returns = close.pct_change().replace([np.inf, -np.inf], np.nan)
    sample = returns.iloc[max(1, len(close) - config.momentum_sessions):excluded_index + 1].dropna()
    volatility = float(sample.std(ddof=1)) if len(sample) > 1 else np.nan
    if not np.isfinite(volatility) or volatility <= 0:
        return None
    return float((recent / start - 1.0) / volatility)


def relative_strength_score(frame: pd.DataFrame, nifty_frame: pd.DataFrame,
                            config: SwingConfig = DEFAULT_SWING_CONFIG) -> float | None:
    stock_momentum = volatility_adjusted_momentum(frame, config)
    nifty_momentum = volatility_adjusted_momentum(nifty_frame, config)
    if stock_momentum is None or nifty_momentum is None:
        return None
    return float(stock_momentum - nifty_momentum)


def prepare_market_context(
    nifty_frame: pd.DataFrame,
    *,
    scan_date: str | None = None,
    config: SwingConfig = DEFAULT_SWING_CONFIG,
) -> tuple[str, dict, float | None]:
    """Precompute NIFTY market regime and benchmark momentum once per scan cutoff."""
    nf = nifty_frame.copy() if nifty_frame is not None else pd.DataFrame()
    if scan_date and not nf.empty and "Date" in nf:
        nf["Date"] = pd.to_datetime(nf["Date"], errors="coerce")
        cutoff = pd.Timestamp(scan_date)
        nf = nf.loc[nf["Date"] <= cutoff].copy()
    regime, market_details = market_regime(nf)
    nifty_momentum = volatility_adjusted_momentum(nf, config) if not nf.empty else None
    return regime, market_details, nifty_momentum


def scan_stock(frame: pd.DataFrame, nifty_frame: pd.DataFrame,
               *, symbol: str, isin: str = "", company_name: str = "",
               fundamental_status: str = "UNAVAILABLE",
               scan_mode: str = "technical-development",
               scan_date: str | None = None,
               config: SwingConfig = DEFAULT_SWING_CONFIG,
               market_context: tuple[str, dict, float | None] | None = None) -> dict:
    if scan_date is None:
        scan_date = pd.Timestamp(frame["Date"].iloc[-1]).strftime("%Y-%m-%d") if len(frame) else ""
    frame = frame.copy()
    frame["Date"] = pd.to_datetime(frame["Date"], errors="coerce")
    cutoff = pd.Timestamp(scan_date) if scan_date else None
    if cutoff is not None:
        frame = frame.loc[frame["Date"] <= cutoff].copy()
    frame = calculate_indicators(frame, sort_by_date=True)
    frame["PRIOR_20_SESSION_HIGH"] = frame["High"].shift(1).rolling(
        config.breakout_lookback, min_periods=config.breakout_lookback).max()
    if len(frame) < config.minimum_valid_observations:
        return _stock_result(
            frame, symbol, isin, company_name, fundamental_status, scan_mode,
            scan_date, "INELIGIBLE", "INSUFFICIENT_VALID_HISTORY",
            regime="UNAVAILABLE", market_details={},
        )
    row = frame.iloc[-1]
    numeric_fields = ("Close", "EMA20", "EMA50", "SMA200", "RSI14",
                      "RELATIVE_VOLUME", "PRIOR_20_SESSION_HIGH")
    if any(field not in frame or not np.isfinite(float(row[field]))
           for field in numeric_fields):
        return _stock_result(
            frame, symbol, isin, company_name, fundamental_status, scan_mode,
            scan_date, "UNKNOWN_DATA", "MISSING_OR_NONFINITE_INDICATOR",
            regime="UNAVAILABLE", market_details={},
        )

    if market_context is not None:
        regime, market_details, nifty_momentum = market_context
    else:
        regime, market_details, nifty_momentum = prepare_market_context(
            nifty_frame, scan_date=scan_date, config=config
        )
    market_pass = regime == "BULLISH"
    weekly_trend, weekly_details = weekly_confirmation(frame)
    momentum = volatility_adjusted_momentum(frame, config)
    relative_strength = (
        None
        if (momentum is None or nifty_momentum is None)
        else float(momentum - nifty_momentum)
    )

    breakout_conditions = {
        "PRICE_ABOVE_EMA50": bool(row["Close"] > row["EMA50"]),
        "PRICE_ABOVE_SMA200": bool(row["Close"] > row["SMA200"]),
        "CLOSE_ABOVE_PREVIOUS_20_HIGH": bool(row["Close"] > row["PRIOR_20_SESSION_HIGH"]),
        "RELATIVE_VOLUME_MIN": bool(row["RELATIVE_VOLUME"] >= config.relative_volume_min),
        "RSI_MIN": bool(row["RSI14"] >= config.rsi_min),
        "MARKET_REGIME": market_pass,
        "WEEKLY_TREND": weekly_trend == "BULLISH",
    }
    previous_close = float(frame.iloc[-2]["Close"]) if len(frame) > 1 else np.nan
    pullback_conditions = {
        "EMA20_ABOVE_EMA50": bool(row["EMA20"] > row["EMA50"]),
        "PRICE_ABOVE_EMA50": bool(row["Close"] > row["EMA50"]),
        "PRICE_ABOVE_SMA200": bool(row["Close"] > row["SMA200"]),
        "EMA20_RECOVERY": bool(previous_close <= row["EMA20"] *
                               (1 + config.pullback_ema_tolerance)
                               and row["Close"] > row["EMA20"]),
        "PULLBACK_RSI_MIN": bool(row["RSI14"] >= config.pullback_rsi_min),
        "MARKET_REGIME": market_pass,
        "WEEKLY_TREND": weekly_trend == "BULLISH",
    }
    breakout_match = all(breakout_conditions.values()) and momentum is not None
    pullback_match = all(pullback_conditions.values()) and momentum is not None

    if scan_mode == "fundamental-qualified" and fundamental_status != "QUALIFIED":
        breakout_match = False
        pullback_match = False

    breakout_rank = (
        (relative_strength or 0.0) * 40
        + (momentum or 0.0) * 30
        + float(row["RELATIVE_VOLUME"] - 1.0) * 20
        + (10 if market_pass else 0)
        if breakout_match else 0.0
    )
    pullback_rank = (
        (relative_strength or 0.0) * 30
        + (momentum or 0.0) * 30
        + float(row["RSI14"]) * 0.2
        + (10 if market_pass else 0)
        if pullback_match else 0.0
    )

    base = _stock_result(
        frame, symbol, isin, company_name, fundamental_status, scan_mode,
        scan_date, "MATCHED" if breakout_match or pullback_match else "NOT_MATCHED",
        None, regime=regime, market_details={**market_details, **weekly_details},
    )
    base.update({
        "momentum_score": None if momentum is None else float(momentum),
        "relative_strength_score": None if relative_strength is None else float(relative_strength),
        "atr": _safe_indicator(row, "ATR14"),
        "swing_low": float(frame["Low"].tail(5).min()),
        "breakout_level": _safe_indicator(row, "PRIOR_20_SESSION_HIGH"),
        "weekly_confirmation": weekly_trend,
        "matched_conditions": {
            "BREAKOUT": [key for key, passed in breakout_conditions.items() if passed],
            "PULLBACK": [key for key, passed in pullback_conditions.items() if passed],
        },
        "failed_conditions": {
            "BREAKOUT": [key for key, passed in breakout_conditions.items() if not passed],
            "PULLBACK": [key for key, passed in pullback_conditions.items() if not passed],
        },
        "strategy": "MOMENTUM_BREAKOUT" if breakout_match else (
            "EMA20_PULLBACK" if pullback_match else "NONE"),
        "breakout_match": breakout_match,
        "pullback_match": pullback_match,
        "breakout_rank": float(breakout_rank),
        "pullback_rank": float(pullback_rank),
    })
    return base


def _stock_result(frame: pd.DataFrame, symbol: str, isin: str, company_name: str,
                  fundamental_status: str, scan_mode: str, scan_date: str,
                  result_status: str, reason: str | None,
                  *, regime: str, market_details: dict) -> dict:
    row = frame.iloc[-1] if len(frame) else {}
    close = float(row["Close"]) if len(frame) and np.isfinite(row["Close"]) else None
    return {
        "isin": isin,
        "symbol": symbol,
        "company_name": company_name,
        "fundamental_status": fundamental_status,
        "scan_mode": scan_mode,
        "scan_date": scan_date,
        "result_status": result_status,
        "reason": reason,
        "current_close": close,
        "ema20": _safe_indicator(row, "EMA20"),
        "ema50": _safe_indicator(row, "EMA50"),
        "sma200": _safe_indicator(row, "SMA200"),
        "rsi": _safe_indicator(row, "RSI14"),
        "relative_volume": _safe_indicator(row, "RELATIVE_VOLUME"),
        "market_regime": regime,
        "market_details": market_details,
        "data_quality_status": "VALID" if reason is None else "BLOCKED",
        "momentum_score": None,
        "relative_strength_score": None,
        "weekly_confirmation": "UNAVAILABLE",
        "matched_conditions": {},
        "failed_conditions": {},
        "strategy": "NONE",
        "breakout_match": False,
        "pullback_match": False,
        "breakout_rank": 0.0,
        "pullback_rank": 0.0,
    }


def _safe_indicator(row: object, field: str) -> float | None:
    if not isinstance(row, pd.Series) or field not in row:
        return None
    value = row[field]
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if np.isfinite(number) else None


def fundamental_statuses(db_path: str | Path, symbols: Iterable[str]) -> dict[str, str]:
    db = Path(db_path)
    if not db.is_file():
        return {str(symbol): "UNAVAILABLE" for symbol in symbols}
    connection = sqlite3.connect(db)
    try:
        statuses = {}
        for symbol in symbols:
            row = connection.execute(
                """
                SELECT qualification_status
                FROM fundamental_snapshots
                WHERE symbol=?
                ORDER BY snapshot_timestamp DESC
                LIMIT 1
                """,
                (symbol,),
            ).fetchone()
            statuses[str(symbol)] = row[0] if row else "UNAVAILABLE"
        return statuses
    except sqlite3.Error:
        return {str(symbol): "UNAVAILABLE" for symbol in symbols}
    finally:
        connection.close()


def run_swing_scan(data_dir: str | Path, symbols: Iterable[str],
                   *, nifty_path: str | Path | None = None,
                   fundamental_db: str | Path | None = None,
                   scan_mode: str = "technical-development",
                   cutoff: str | None = None,
                   config: SwingConfig = DEFAULT_SWING_CONFIG) -> dict:
    """Scan an iterable independently; one bad history does not stop the batch."""
    started = time.perf_counter()
    data_dir = Path(data_dir)
    if nifty_path is None:
        nifty_path = data_dir / "NIFTY50.csv"
    nifty_frame = pd.DataFrame()
    try:
        nifty_frame = load_normalized_history(nifty_path, completed_through=cutoff)
    except (FileNotFoundError, ValueError, pd.errors.EmptyDataError):
        nifty_frame = pd.DataFrame()

    symbols = list(dict.fromkeys(str(symbol) for symbol in symbols))
    statuses = (fundamental_statuses(fundamental_db, symbols)
                if fundamental_db and scan_mode == "fundamental-qualified"
                else {symbol: "UNAVAILABLE" for symbol in symbols})
    results = []
    for symbol in symbols:
        path = data_dir / f"{symbol}.csv"
        try:
            frame = load_normalized_history(path, completed_through=cutoff)
            if frame.empty:
                results.append({
                    "isin": "", "symbol": symbol, "company_name": "",
                    "fundamental_status": statuses.get(symbol, "UNAVAILABLE"),
                    "scan_mode": scan_mode, "scan_date": cutoff or "",
                    "result_status": "INELIGIBLE", "reason": "NO_VALID_PRICE_OBSERVATIONS",
                    "current_close": None, "ema20": None, "ema50": None,
                    "sma200": None, "rsi": None, "relative_volume": None,
                    "market_regime": "UNAVAILABLE", "market_details": {},
                    "momentum_score": None, "relative_strength_score": None,
                    "weekly_confirmation": "UNAVAILABLE",
                    "matched_conditions": {}, "failed_conditions": {},
                    "strategy": "NONE", "breakout_match": False,
                    "pullback_match": False, "breakout_rank": 0.0,
                    "pullback_rank": 0.0,
                    "data_quality_status": "BLOCKED",
                })
                continue
            results.append(scan_stock(
                frame, nifty_frame, symbol=symbol,
                fundamental_status=statuses.get(symbol, "UNAVAILABLE"),
                scan_mode=scan_mode, scan_date=cutoff,
                config=config,
            ))
        except Exception as exc:
            results.append({
                "isin": "", "symbol": symbol, "company_name": "",
                "fundamental_status": statuses.get(symbol, "UNAVAILABLE"),
                "scan_mode": scan_mode, "scan_date": cutoff or "",
                "result_status": "UNKNOWN_DATA",
                "reason": f"INPUT_ERROR:{type(exc).__name__}",
                "current_close": None, "ema20": None, "ema50": None,
                "sma200": None, "rsi": None, "relative_volume": None,
                "market_regime": "UNAVAILABLE", "market_details": {},
                "momentum_score": None, "relative_strength_score": None,
                "weekly_confirmation": "UNAVAILABLE",
                "matched_conditions": {}, "failed_conditions": {},
                "strategy": "NONE", "breakout_match": False,
                "pullback_match": False, "breakout_rank": 0.0,
                "pullback_rank": 0.0,
                "data_quality_status": "BLOCKED",
            })

    breakout = sorted(
        (row for row in results if row["breakout_match"]),
        key=lambda row: (-row["breakout_rank"], row["symbol"]),
    )
    pullback = sorted(
        (row for row in results if row["pullback_match"]),
        key=lambda row: (-row["pullback_rank"], row["symbol"]),
    )
    return {
        "scan_mode": scan_mode,
        "cutoff": cutoff,
        "symbols_evaluated": len(results),
        "symbols_eligible": sum(row["result_status"] in {"MATCHED", "NOT_MATCHED"}
                                for row in results),
        "symbols_blocked": sum(row["result_status"] in {"INELIGIBLE", "UNKNOWN_DATA"}
                               for row in results),
        "breakout_matches": len(breakout),
        "pullback_matches": len(pullback),
        "breakout_results": breakout,
        "pullback_results": pullback,
        "all_results": results,
        "runtime_seconds": round(time.perf_counter() - started, 6),
    }
