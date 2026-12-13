"""Generate independent NSE daily breakout and pullback signal reports."""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from strategies.breakout import signals_from_frame as breakout_signals
from strategies.common import (DEFAULT_CONFIG, StrategyConfig, default_completed_through,
                               evaluate_symbol, load_normalized_history)
from strategies.pullback import signals_from_frame as pullback_signals

BASE_DIR = Path(__file__).resolve().parent
PROCESSED_DIR = BASE_DIR / "data" / "processed"
REPORT_DIR = BASE_DIR / "reports"


def scan(processed_dir=PROCESSED_DIR, report_dir=REPORT_DIR,
         config: StrategyConfig = DEFAULT_CONFIG, completed_through=None, *,
         historical_compatibility: bool = False):
    """Scan valid signals; historical compatibility is in-memory only and never writes reports."""
    processed_dir, report_dir = Path(processed_dir), Path(report_dir)
    index_path = processed_dir / "NIFTY50.csv"
    if not index_path.exists():
        raise FileNotFoundError(f"Normalized NIFTY50 history not found: {index_path}")
    cutoff = (default_completed_through() if completed_through is None
              else pd.Timestamp(completed_through).normalize())
    nifty = load_normalized_history(index_path, completed_through=cutoff)
    if nifty.empty:
        raise ValueError("No completed valid NIFTY50 observations are available")

    breakout_frames, pullback_frames = [], []
    for path in sorted(processed_dir.glob("*.csv")):
        if path.name in {"NIFTY50.csv", "nse_trading_calendar.csv", "excluded_observations.csv"}:
            continue
        prepared = evaluate_symbol(
            path, nifty, config, completed_through=cutoff,
            legacy_relative_volume_zero_denominator=historical_compatibility)
        breakout = breakout_signals(prepared, path.stem, config,
                                    historical_compatibility=historical_compatibility)
        pullback = pullback_signals(prepared, path.stem, config,
                                    historical_compatibility=historical_compatibility)
        if not breakout.empty: breakout_frames.append(breakout)
        if not pullback.empty: pullback_frames.append(pullback)
    columns = ["date", "symbol", "entry_reference_price", "ATR14", "RSI14",
               "EMA20", "EMA50", "MACD", "relative_volume", "strategy"]
    breakout_result = pd.concat(breakout_frames, ignore_index=True) if breakout_frames else pd.DataFrame(columns=columns)
    pullback_result = pd.concat(pullback_frames, ignore_index=True) if pullback_frames else pd.DataFrame(columns=columns)
    if not historical_compatibility:
        numeric_fields = ["entry_reference_price", "ATR14", "RSI14", "EMA20", "EMA50",
                          "MACD", "relative_volume"]
        for name, result in (("breakout", breakout_result), ("pullback", pullback_result)):
            if not np.isfinite(result[numeric_fields].to_numpy(dtype=float)).all():
                raise ValueError(f"Refusing to write {name} signals with non-finite numeric values")
        report_dir.mkdir(parents=True, exist_ok=True)
        breakout_result.to_csv(report_dir / "breakout_signals.csv", index=False)
        pullback_result.to_csv(report_dir / "pullback_signals.csv", index=False)
    return breakout_result, pullback_result


def _parse_args():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--processed-dir", type=Path, default=PROCESSED_DIR)
    p.add_argument("--report-dir", type=Path, default=REPORT_DIR)
    p.add_argument("--completed-through", help="Latest fully completed daily session (YYYY-MM-DD); defaults to yesterday in Asia/Kolkata")
    p.add_argument("--min-history", type=int, default=DEFAULT_CONFIG.min_history_sessions)
    p.add_argument("--breakout-rsi-min", type=float, default=DEFAULT_CONFIG.breakout_rsi_min)
    p.add_argument("--breakout-relative-volume-min", type=float, default=DEFAULT_CONFIG.breakout_relative_volume_min)
    p.add_argument("--breakout-lookback", type=int, default=DEFAULT_CONFIG.breakout_lookback)
    p.add_argument("--pullback-rsi-min", type=float, default=DEFAULT_CONFIG.pullback_rsi_min)
    p.add_argument("--pullback-relative-volume-min", type=float, default=DEFAULT_CONFIG.pullback_relative_volume_min)
    p.add_argument("--pullback-lookback", type=int, default=DEFAULT_CONFIG.pullback_lookback)
    p.add_argument("--pullback-ema-tolerance", type=float, default=DEFAULT_CONFIG.pullback_ema_tolerance,
                   help="Fractional tolerance around EMA20, e.g. 0.02 for 2%%")
    return p.parse_args()


def main():
    args = _parse_args()
    config = StrategyConfig(
        min_history_sessions=args.min_history,
        breakout_rsi_min=args.breakout_rsi_min,
        breakout_relative_volume_min=args.breakout_relative_volume_min,
        breakout_lookback=args.breakout_lookback,
        pullback_rsi_min=args.pullback_rsi_min,
        pullback_relative_volume_min=args.pullback_relative_volume_min,
        pullback_lookback=args.pullback_lookback,
        pullback_ema_tolerance=args.pullback_ema_tolerance,
    )
    breakout, pullback = scan(args.processed_dir, args.report_dir, config,
                              args.completed_through)
    print(f"Breakout signals: {len(breakout)} -> {args.report_dir / 'breakout_signals.csv'}")
    print(f"Pullback signals: {len(pullback)} -> {args.report_dir / 'pullback_signals.csv'}")


if __name__ == "__main__":
    main()
