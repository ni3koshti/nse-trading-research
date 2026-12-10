"""Run six independent NSE daily swing strategy portfolio simulations."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

NSE_DIR = Path(__file__).resolve().parents[1]
if str(NSE_DIR) not in sys.path:
    sys.path.insert(0, str(NSE_DIR))

from backtest.config import BacktestConfig, CostConfig, DEFAULT_CONFIG
from backtest.portfolio import simulate_portfolio
from backtest.reporting import summarize_run, write_comparison, write_markdown_summary, write_run_files
from strategies.breakout import signals_from_frame as breakout_signals
from strategies.common import DEFAULT_CONFIG as STRATEGY_DEFAULTS
from strategies.common import evaluate_symbol, load_normalized_history
from strategies.pullback import signals_from_frame as pullback_signals

PROCESSED_DIR = NSE_DIR / "data" / "processed"
REPORT_DIR = NSE_DIR / "reports"
UNIVERSE_FILE = NSE_DIR / "data" / "nifty500_universe.csv"


def _date(value):
    return pd.Timestamp(value).normalize()


def _read_raw_row_map(path, cutoff):
    raw = pd.read_csv(path)
    if "Date" not in raw:
        raise ValueError("normalized file has no Date column")
    raw["Date"] = pd.to_datetime(raw.Date, errors="coerce").dt.normalize()
    raw = raw.loc[raw.Date.notna() & (raw.Date <= cutoff)]
    row_map = {}
    for row in raw.to_dict("records"):
        day = row["Date"]
        if day in row_map:
            row_map[day] = {"valid_price_observation": False, "duplicate_date": True}
        else:
            row_map[day] = row
    return row_map


def load_backtest_inputs(processed_dir=PROCESSED_DIR, universe_file=UNIVERSE_FILE,
                         end_date=None, min_history_sessions=252):
    processed_dir = Path(processed_dir)
    if end_date is None:
        from strategies.common import default_completed_through
        cutoff = default_completed_through()
    else:
        cutoff = _date(end_date)
    calendar_path = processed_dir / "nse_trading_calendar.csv"
    if not calendar_path.exists():
        raise FileNotFoundError(f"NSE calendar not found: {calendar_path}")
    calendar_frame = pd.read_csv(calendar_path)
    calendar_frame["Date"] = pd.to_datetime(calendar_frame.Date, errors="coerce").dt.normalize()
    calendar = sorted(set(calendar_frame.loc[calendar_frame.Date.notna() &
                                               (calendar_frame.Date <= cutoff), "Date"]))
    if not calendar:
        raise ValueError("No NSE calendar sessions fall within the requested date range")
    index_path = processed_dir / "NIFTY50.csv"
    nifty = load_normalized_history(index_path, completed_through=cutoff)
    if nifty.empty:
        raise ValueError("No valid normalized NIFTY50 history is available")

    if Path(universe_file).exists():
        universe = pd.read_csv(universe_file)
        expected = set(universe["Yahoo Symbol"].dropna().astype(str))
    else:
        expected = set()
    files = {p.stem: p for p in processed_dir.glob("*.csv")
             if p.name not in {"NIFTY50.csv", "nse_trading_calendar.csv", "excluded_observations.csv"}}
    symbols = sorted(expected | set(files))
    prepared_by_symbol, raw_rows, signal_frames, exclusions = {}, {}, {}, {}
    for strategy in ("BREAKOUT", "PULLBACK"):
        signal_frames[strategy] = []
        exclusions[strategy] = []
    for symbol in symbols:
        path = files.get(symbol)
        if path is None:
            for strategy in exclusions:
                exclusions[strategy].append({"symbol": symbol, "reason": "MISSING_NORMALIZED_FILE"})
            continue
        try:
            raw_rows[symbol] = _read_raw_row_map(path, cutoff)
            prepared = evaluate_symbol(path, nifty, STRATEGY_DEFAULTS, completed_through=cutoff)
            if prepared.empty:
                reason = "NO_VALID_PRICE_OBSERVATIONS"
                for strategy in exclusions:
                    exclusions[strategy].append({"symbol": symbol, "reason": reason})
                prepared_by_symbol[symbol] = prepared
                continue
            prepared_by_symbol[symbol] = prepared
            observed = int(prepared.valid_price_observation.sum())
            if observed < min_history_sessions:
                reason = f"INSUFFICIENT_VALID_HISTORY:{observed}<{min_history_sessions}"
                for strategy in exclusions:
                    exclusions[strategy].append({"symbol": symbol, "reason": reason})
                continue
            # Existing Phase 2 evaluators define all signal conditions. Each
            # stock's fully valid history is retained for indicator warm-up.
            signal_frames["BREAKOUT"].append(breakout_signals(prepared, symbol, STRATEGY_DEFAULTS))
            signal_frames["PULLBACK"].append(pullback_signals(prepared, symbol, STRATEGY_DEFAULTS))
        except Exception as exc:
            raw_rows.pop(symbol, None)
            prepared_by_symbol.pop(symbol, None)
            for strategy in exclusions:
                exclusions[strategy].append({"symbol": symbol,
                                             "reason": f"NORMALIZED_DATA_OR_SIGNAL_ENGINE_ERROR:{type(exc).__name__}:{exc}"})
    # Include the index bars in the available session map only if they might be
    # an entry symbol (they are not); kept separate from stock trade universe.
    if "NIFTY50" in prepared_by_symbol:
        del prepared_by_symbol["NIFTY50"]
    validation_path = NSE_DIR / "reports" / "normalized_data_validation.csv"
    data_warnings = []
    if validation_path.exists():
        validation = pd.read_csv(validation_path)
        if "significant_gap_review" in validation:
            warning_mask = validation.significant_gap_review.astype(str).str.lower().isin({"true", "1"})
            for row in validation.loc[warning_mask].to_dict("records"):
                data_warnings.append({"symbol": row.get("symbol", ""),
                                      "reason": f"{row.get('missing_calendar_sessions_within_coverage', 0)} missing calendar sessions within file coverage"})
    return calendar, prepared_by_symbol, raw_rows, signal_frames, exclusions, data_warnings, cutoff


def run_backtests(processed_dir=PROCESSED_DIR, report_dir=REPORT_DIR,
                  config: BacktestConfig = DEFAULT_CONFIG, end_date=None,
                  universe_file=UNIVERSE_FILE):
    calendar, prepared, raw, signal_frames, exclusions, data_warnings, cutoff = load_backtest_inputs(
        processed_dir, universe_file, end_date, min_history_sessions=STRATEGY_DEFAULTS.min_history_sessions)
    summaries = []
    trade_outputs = {}
    equity_outputs = {}
    for strategy in ("BREAKOUT", "PULLBACK"):
        parts = signal_frames[strategy]
        signals = pd.concat([part for part in parts if not part.empty], ignore_index=True) \
            if any(not part.empty for part in parts) else pd.DataFrame(
                columns=["date", "symbol", "entry_reference_price", "ATR14", "RSI14", "EMA20",
                         "EMA50", "MACD", "relative_volume", "strategy"])
        for multiplier in config.atr_multipliers:
            trades, equity = simulate_portfolio(strategy, signals, prepared, raw, calendar,
                                                multiplier, config, exclusions[strategy], data_warnings)
            summary = summarize_run(trades, equity, config.starting_capital, strategy, multiplier)
            summary["data_start_date"] = calendar[0].strftime("%Y-%m-%d")
            summary["data_end_date"] = calendar[-1].strftime("%Y-%m-%d")
            summary["candidate_signals"] = int(len(signals))
            summaries.append(summary)
            trade_outputs[(strategy, multiplier)] = trades
            equity_outputs[(strategy, multiplier)] = equity
            write_run_files(report_dir, strategy, multiplier, trades, equity)
    write_comparison(report_dir, summaries)
    write_markdown_summary(report_dir, summaries, config,
                           calendar[0].strftime("%Y-%m-%d"), calendar[-1].strftime("%Y-%m-%d"),
                           data_warnings)
    return summaries, trade_outputs, equity_outputs, cutoff


def _parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--processed-dir", type=Path, default=PROCESSED_DIR)
    parser.add_argument("--report-dir", type=Path, default=REPORT_DIR)
    parser.add_argument("--universe-file", type=Path, default=UNIVERSE_FILE)
    parser.add_argument("--end-date", help="Latest completed NSE session to include (YYYY-MM-DD)")
    parser.add_argument("--capital", type=float, default=DEFAULT_CONFIG.starting_capital)
    parser.add_argument("--risk-per-trade", type=float, default=DEFAULT_CONFIG.risk_per_trade)
    parser.add_argument("--max-positions", type=int, default=DEFAULT_CONFIG.max_simultaneous_positions)
    parser.add_argument("--cash-reserve", type=float, default=DEFAULT_CONFIG.cash_reserve_fraction)
    parser.add_argument("--max-holding-sessions", type=int, default=DEFAULT_CONFIG.max_holding_sessions)
    parser.add_argument("--technical-exit-rsi", type=float,
                        default=DEFAULT_CONFIG.technical_exit_rsi_threshold)
    parser.add_argument("--atr-multipliers", type=float, nargs="+", default=list(DEFAULT_CONFIG.atr_multipliers))
    parser.add_argument("--slippage-bps", type=float, default=DEFAULT_CONFIG.slippage_bps_per_side)
    parser.add_argument("--brokerage-rate", type=float, default=DEFAULT_CONFIG.cost.brokerage_rate)
    parser.add_argument("--brokerage-fixed", type=float, default=DEFAULT_CONFIG.cost.brokerage_fixed_per_order)
    parser.add_argument("--brokerage-cap", type=float, default=DEFAULT_CONFIG.cost.brokerage_cap_per_order)
    parser.add_argument("--stt-buy-rate", type=float, default=DEFAULT_CONFIG.cost.stt_buy_rate)
    parser.add_argument("--stt-sell-rate", type=float, default=DEFAULT_CONFIG.cost.stt_sell_rate)
    parser.add_argument("--exchange-rate", type=float, default=DEFAULT_CONFIG.cost.exchange_transaction_rate)
    parser.add_argument("--sebi-rate", type=float, default=DEFAULT_CONFIG.cost.sebi_turnover_rate)
    parser.add_argument("--stamp-duty-rate", type=float, default=DEFAULT_CONFIG.cost.stamp_duty_buy_rate)
    parser.add_argument("--gst-rate", type=float, default=DEFAULT_CONFIG.cost.gst_rate)
    parser.add_argument("--dp-charge", type=float, default=DEFAULT_CONFIG.cost.dp_sell_per_scrip_including_gst)
    return parser.parse_args()


def main():
    args = _parse_args()
    costs = CostConfig(brokerage_fixed_per_order=args.brokerage_fixed,
                       brokerage_rate=args.brokerage_rate,
                       brokerage_cap_per_order=args.brokerage_cap,
                       stt_buy_rate=args.stt_buy_rate, stt_sell_rate=args.stt_sell_rate,
                       exchange_transaction_rate=args.exchange_rate,
                       sebi_turnover_rate=args.sebi_rate,
                       stamp_duty_buy_rate=args.stamp_duty_rate, gst_rate=args.gst_rate,
                       dp_sell_per_scrip_including_gst=args.dp_charge)
    config = BacktestConfig(starting_capital=args.capital, risk_per_trade=args.risk_per_trade,
                            max_simultaneous_positions=args.max_positions,
                            cash_reserve_fraction=args.cash_reserve,
                            max_holding_sessions=args.max_holding_sessions,
                            technical_exit_rsi_threshold=args.technical_exit_rsi,
                            atr_multipliers=tuple(args.atr_multipliers),
                            slippage_bps_per_side=args.slippage_bps, cost=costs)
    summaries, _, _, cutoff = run_backtests(args.processed_dir, args.report_dir, config,
                                             args.end_date, args.universe_file)
    print(f"Completed {len(summaries)} independent runs through {cutoff.date()}")
    print(f"Reports written to {args.report_dir}")


if __name__ == "__main__":
    main()
