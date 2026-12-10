"""Chronological period-reset evaluation for the existing NSE swing engine.

This is a retrospective holdout analysis. It reuses the existing normalized
inputs, strategy signal rules, transaction costs, and portfolio simulator.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sys

import pandas as pd

NSE_DIR = Path(__file__).resolve().parents[1]
if str(NSE_DIR) not in sys.path:
    sys.path.insert(0, str(NSE_DIR))

from backtest.config import BacktestConfig, DEFAULT_CONFIG
from backtest.engine import (
    PROCESSED_DIR,
    REPORT_DIR,
    UNIVERSE_FILE,
    load_backtest_inputs,
)
from backtest.portfolio import simulate_portfolio


@dataclass(frozen=True)
class EvaluationPeriod:
    name: str
    start: pd.Timestamp
    end: pd.Timestamp
    label: str

    def __post_init__(self):
        object.__setattr__(self, "start", pd.Timestamp(self.start).normalize())
        object.__setattr__(self, "end", pd.Timestamp(self.end).normalize())
        if self.start > self.end:
            raise ValueError("period start must be on or before period end")


PERIODS = (
    EvaluationPeriod("development", "2021-12-06", "2023-12-31", "Development"),
    EvaluationPeriod("validation", "2024-01-01", "2024-12-31", "Validation"),
    EvaluationPeriod("retrospective_holdout", "2025-01-01", "2100-01-01",
                     "Retrospective holdout (previously inspected)"),
)

INITIAL_CAPITAL = 1_000_000.0
OUTPUT_CSV = REPORT_DIR / "walk_forward_results.csv"
OUTPUT_MD = REPORT_DIR / "walk_forward_analysis.md"


def sessions_in_period(calendar, period: EvaluationPeriod) -> list[pd.Timestamp]:
    """Return actual NSE sessions inside inclusive calendar date boundaries."""
    start, end = period.start, period.end
    return sorted({pd.Timestamp(day).normalize() for day in calendar
                   if start <= pd.Timestamp(day).normalize() <= end})


def signals_in_period(signals: pd.DataFrame, period: EvaluationPeriod) -> pd.DataFrame:
    """Filter already-causally-calculated signals by their completed signal date."""
    if signals.empty:
        return signals.copy()
    dates = pd.to_datetime(signals["date"], errors="coerce").dt.normalize()
    mask = dates.between(period.start, period.end, inclusive="both")
    return signals.loc[mask].copy().reset_index(drop=True)


def simulate_period(strategy: str, signals: pd.DataFrame, prepared_by_symbol: dict,
                    raw_rows: dict, calendar, period: EvaluationPeriod,
                    multiplier: float, config: BacktestConfig,
                    data_exclusions=(), data_warnings=()):
    """Run one independent period with fresh cash/positions and period-only fills.

    Indicator frames and signals may contain pre-period observations so their
    warm-up remains intact. Only signals in this period are passed to the
    simulator, and the simulator receives only the period's actual NSE sessions.
    A final-session signal therefore has no in-period next-session entry.
    """
    period_calendar = sessions_in_period(calendar, period)
    if not period_calendar:
        raise ValueError(f"No NSE sessions in period {period.name}")
    selected = signals_in_period(signals, period)
    trades, equity = simulate_portfolio(
        strategy, selected, prepared_by_symbol, raw_rows, period_calendar,
        multiplier, config, data_exclusions, data_warnings,
    )
    return selected, trades, equity


def _as_float(value, default=0.0):
    number = pd.to_numeric(pd.Series([value]), errors="coerce").iloc[0]
    return float(number) if pd.notna(number) else default


def _closed_metrics(closed: pd.DataFrame) -> dict:
    if closed.empty:
        return {"closed_trades": 0, "winning_trades": 0, "losing_trades": 0,
                "win_rate_pct": 0.0, "average_trade_return_pct": None,
                "median_trade_return_pct": None, "expectancy_inr": None,
                "profit_factor": None}
    pnl = pd.to_numeric(closed["realized_net_pnl"], errors="coerce").fillna(0.0)
    entry_value = (pd.to_numeric(closed["entry_fill_price"], errors="coerce") *
                   pd.to_numeric(closed["shares"], errors="coerce"))
    returns = (100.0 * pnl / entry_value.replace(0, pd.NA)).dropna()
    winners, losers = pnl[pnl > 0], pnl[pnl < 0]
    gross_losses = abs(float(losers.sum()))
    return {
        "closed_trades": int(len(closed)),
        "winning_trades": int((pnl > 0).sum()),
        "losing_trades": int((pnl < 0).sum()),
        "win_rate_pct": float((pnl > 0).mean() * 100.0),
        "average_trade_return_pct": float(returns.mean()) if len(returns) else None,
        "median_trade_return_pct": float(returns.median()) if len(returns) else None,
        "expectancy_inr": float(pnl.mean()),
        "profit_factor": float(winners.sum() / gross_losses) if gross_losses else None,
    }


def _trade_return_series(trades: pd.DataFrame) -> pd.Series:
    if trades.empty:
        return pd.Series(dtype=float)
    pnl = pd.to_numeric(trades["realized_net_pnl"], errors="coerce")
    notional = (pd.to_numeric(trades["entry_fill_price"], errors="coerce") *
                pd.to_numeric(trades["shares"], errors="coerce"))
    return (100.0 * pnl / notional.replace(0, pd.NA)).dropna()


def _data_diagnostics(trades: pd.DataFrame) -> dict:
    if trades.empty:
        return {"data_exclusion_count": 0, "data_exclusion_symbols": "",
                "data_quality_warning_count": 0, "data_quality_warning_symbols": "",
                "missing_stock_sessions": 0, "zero_volume_sessions": 0,
                "trades_with_missing_sessions": 0, "delayed_exit_trades": 0,
                "delayed_exit_sessions": 0}
    exclusions = trades[trades.record_type.eq("DATA_EXCLUSION")]
    warnings = trades[trades.record_type.eq("DATA_QUALITY_WARNING")]
    executed = trades[trades.status.isin(["CLOSED", "OPEN_AT_END"])]
    missing = pd.to_numeric(executed.get("missing_stock_sessions_while_open", 0),
                             errors="coerce").fillna(0)
    zero = pd.to_numeric(executed.get("zero_volume_sessions_while_open", 0),
                          errors="coerce").fillna(0)
    tech_delay = pd.to_numeric(executed.get("technical_exit_delay_sessions", 0),
                                errors="coerce").fillna(0)
    hold_delay = pd.to_numeric(executed.get("max_hold_delay_sessions", 0),
                                errors="coerce").fillna(0)
    return {
        "data_exclusion_count": int(exclusions.symbol.nunique()),
        "data_exclusion_symbols": ";".join(sorted(exclusions.symbol.dropna().astype(str).unique())),
        "data_quality_warning_count": int(warnings.symbol.nunique()),
        "data_quality_warning_symbols": ";".join(sorted(warnings.symbol.dropna().astype(str).unique())),
        "missing_stock_sessions": int(missing.sum()),
        "zero_volume_sessions": int(zero.sum()),
        "trades_with_missing_sessions": int((missing > 0).sum()),
        "delayed_exit_trades": int(((tech_delay > 0) | (hold_delay > 0)).sum()),
        "delayed_exit_sessions": int(tech_delay.sum() + hold_delay.sum()),
    }


def _stock_contributions(trades: pd.DataFrame) -> pd.DataFrame:
    active = trades[trades.status.isin(["CLOSED", "OPEN_AT_END"])].copy()
    if active.empty:
        return pd.DataFrame(columns=["symbol", "stock_pnl_inr"])
    realized = pd.to_numeric(active.realized_net_pnl, errors="coerce").fillna(0.0)
    unrealized = pd.to_numeric(active.unrealized_pnl, errors="coerce").fillna(0.0)
    active["stock_pnl_inr"] = realized + unrealized
    return (active.groupby("symbol", as_index=False).stock_pnl_inr.sum()
            .sort_values(["stock_pnl_inr", "symbol"], ascending=[False, True])
            .reset_index(drop=True))


def _period_rows(period: EvaluationPeriod, strategy: str, multiplier: float,
                 selected: pd.DataFrame, trades: pd.DataFrame, equity: pd.DataFrame,
                 config: BacktestConfig, period_calendar: list[pd.Timestamp]):
    if equity.empty:
        raise AssertionError(f"Portfolio returned no equity observations for {period.name}")
    final = equity.iloc[-1]
    start_capital = float(config.starting_capital)
    cash = _as_float(final.cash)
    market_value = _as_float(final.market_value)
    total_equity = _as_float(final.equity)
    realized = _as_float(final.realized_pnl_cumulative)
    unrealized = _as_float(final.unrealized_pnl)
    if abs((cash + market_value) - total_equity) > 0.02:
        raise AssertionError(f"Cash plus market value does not reconcile for {period.name}/{strategy}/{multiplier}")
    if abs((start_capital + realized + unrealized) - total_equity) > 0.02:
        raise AssertionError(f"P&L does not reconcile for {period.name}/{strategy}/{multiplier}")

    closed = trades[trades.status.eq("CLOSED")].copy()
    active_count = int(trades.status.isin(["CLOSED", "OPEN_AT_END"]).sum())
    metric = _closed_metrics(closed)
    stocks = _stock_contributions(trades)
    net_profit = total_equity - start_capital
    top5 = stocks.head(5)
    top10 = stocks.head(10)
    if abs(float(stocks.stock_pnl_inr.sum()) - net_profit) > 0.02:
        raise AssertionError(f"Stock contributions do not reconcile for {period.name}/{strategy}/{multiplier}")
    positive_count = int((stocks.stock_pnl_inr > 0).sum()) if not stocks.empty else 0
    diagnostics = _data_diagnostics(trades)
    summary = {
        "row_type": "PERIOD", "period": period.name, "period_label": period.label,
        "period_start": period_calendar[0].date().isoformat(),
        "period_end": period_calendar[-1].date().isoformat(),
        "strategy": strategy, "atr_multiplier": multiplier,
        "signals": int(len(selected)), "trades": active_count,
        **metric,
        "starting_capital_inr": start_capital, "ending_cash_inr": cash,
        "open_market_value_inr": market_value, "realized_pnl_inr": realized,
        "unrealized_pnl_inr": unrealized, "ending_equity_inr": total_equity,
        "net_profit_inr": net_profit,
        "net_return_pct": 100.0 * net_profit / start_capital,
        "max_drawdown_pct": float(pd.to_numeric(equity.drawdown_pct, errors="coerce").min()),
        "traded_stocks": int(len(stocks)), "positive_stocks": positive_count,
        "positive_stocks_pct": 100.0 * positive_count / len(stocks) if len(stocks) else 0.0,
        "top5_contribution_inr": float(top5.stock_pnl_inr.sum()),
        "top5_contribution_pct_net": float(100.0 * top5.stock_pnl_inr.sum() / net_profit)
            if net_profit else None,
        "top5_symbols": ";".join(top5.symbol.astype(str)),
        "top10_contribution_inr": float(top10.stock_pnl_inr.sum()),
        "top10_contribution_pct_net": float(100.0 * top10.stock_pnl_inr.sum() / net_profit)
            if net_profit else None,
        "profit_ex_top5_inr": float(net_profit - top5.stock_pnl_inr.sum()),
        "reconcile_cash_plus_market_value_delta_inr": cash + market_value - total_equity,
        "reconcile_capital_plus_pnl_delta_inr": start_capital + realized + unrealized - total_equity,
        **diagnostics,
    }
    stock_rows = []
    for rank, stock in enumerate(stocks.itertuples(index=False), start=1):
        stock_rows.append({
            "row_type": "STOCK", "period": period.name, "period_label": period.label,
            "period_start": summary["period_start"], "period_end": summary["period_end"],
            "strategy": strategy, "atr_multiplier": multiplier,
            "symbol": stock.symbol, "stock_rank": rank,
            "stock_pnl_inr": float(stock.stock_pnl_inr),
            "stock_contribution_pct_net": 100.0 * float(stock.stock_pnl_inr) / net_profit
                if net_profit else None,
        })
    annual_rows = _annual_rows(period, strategy, multiplier, selected, trades, equity,
                               start_capital)
    return [summary, *stock_rows, *annual_rows]


def _annual_rows(period, strategy, multiplier, selected, trades, equity, starting_capital):
    curve = equity.copy()
    curve["date"] = pd.to_datetime(curve.date)
    signal_dates = pd.to_datetime(selected.date, errors="coerce") if not selected.empty else pd.Series(dtype="datetime64[ns]")
    entry_dates = pd.to_datetime(trades.entry_date, errors="coerce")
    exit_dates = pd.to_datetime(trades.exit_date, errors="coerce")
    previous_equity = starting_capital
    previous_realized = 0.0
    rows = []
    for year, part in curve.groupby(curve.date.dt.year, sort=True):
        end = part.iloc[-1]
        end_equity = _as_float(end.equity)
        start_equity = previous_equity
        annual_return = 100.0 * (end_equity / start_equity - 1.0) if start_equity else 0.0
        annual_realized = _as_float(end.realized_pnl_cumulative) - previous_realized
        previous_realized = _as_float(end.realized_pnl_cumulative)
        previous_equity = end_equity
        local_curve = pd.concat([
            pd.Series([start_equity]), pd.to_numeric(part.equity, errors="coerce").reset_index(drop=True)
        ], ignore_index=True)
        local_peak = local_curve.cummax()
        annual_dd = ((local_curve / local_peak) - 1.0).min() * 100.0
        annual_closed = trades.loc[(trades.status == "CLOSED") & exit_dates.dt.year.eq(year)].copy()
        metrics = _closed_metrics(annual_closed)
        annual_signals = int(signal_dates.dt.year.eq(year).sum()) if len(signal_dates) else 0
        annual_entries = int(entry_dates.dt.year.eq(year).sum()) if len(entry_dates) else 0
        rows.append({
            "row_type": "ANNUAL", "period": period.name, "period_label": period.label,
            "year": int(year), "strategy": strategy, "atr_multiplier": multiplier,
            "signals": annual_signals, "trades": annual_entries,
            "closed_trades": metrics["closed_trades"],
            "winning_trades": metrics["winning_trades"], "losing_trades": metrics["losing_trades"],
            "win_rate_pct": metrics["win_rate_pct"],
            "average_trade_return_pct": metrics["average_trade_return_pct"],
            "median_trade_return_pct": metrics["median_trade_return_pct"],
            "expectancy_inr": metrics["expectancy_inr"], "profit_factor": metrics["profit_factor"],
            "annual_start_equity_inr": start_equity, "ending_cash_inr": _as_float(end.cash),
            "open_market_value_inr": _as_float(end.market_value),
            "realized_pnl_inr": annual_realized,
            "unrealized_pnl_inr": _as_float(end.unrealized_pnl),
            "ending_equity_inr": end_equity, "net_profit_inr": end_equity - start_equity,
            "net_return_pct": annual_return, "max_drawdown_pct": float(annual_dd),
            "period_start": part.date.min().date().isoformat(),
            "period_end": part.date.max().date().isoformat(),
        })
    return rows


def evaluate_walk_forward(processed_dir=PROCESSED_DIR, universe_file=UNIVERSE_FILE,
                          config: BacktestConfig = DEFAULT_CONFIG,
                          periods=PERIODS):
    """Run period-reset evaluations and return flat CSV-ready rows.

    Calculated signals use data through the latest available session, but every
    indicator is causal and period output filters signal dates before simulation.
    This is retrospective holdout analysis because full-period outcomes are known.
    """
    if abs(config.starting_capital - INITIAL_CAPITAL) > 1e-8:
        raise ValueError("walk-forward periods must start with INR 10 lakh")
    calendar, prepared, raw_rows, frames, exclusions, warnings, _ = load_backtest_inputs(
        processed_dir=processed_dir, universe_file=universe_file)
    latest = max(calendar)
    effective_periods = []
    for period in periods:
        end = min(period.end, latest)
        effective_periods.append(EvaluationPeriod(period.name, period.start, end, period.label))
    rows = []
    for period in effective_periods:
        period_calendar = sessions_in_period(calendar, period)
        if not period_calendar:
            raise ValueError(f"No available NSE sessions in period {period.name}")
        for strategy in ("BREAKOUT", "PULLBACK"):
            parts = frames[strategy]
            signals = (pd.concat([item for item in parts if not item.empty], ignore_index=True)
                       if any(not item.empty for item in parts) else pd.DataFrame(
                           columns=["date", "symbol", "entry_reference_price", "ATR14", "RSI14",
                                    "EMA20", "EMA50", "MACD", "relative_volume", "strategy"]))
            for multiplier in config.atr_multipliers:
                selected, trades, equity = simulate_period(
                    strategy, signals, prepared, raw_rows, calendar, period,
                    multiplier, config, exclusions[strategy], warnings,
                )
                rows.extend(_period_rows(period, strategy, multiplier, selected, trades,
                                         equity, config, period_calendar))
    return pd.DataFrame(rows), calendar


def _format_report(results: pd.DataFrame, calendar) -> str:
    period_rows = results[results.row_type.eq("PERIOD")]
    annual_rows = results[results.row_type.eq("ANNUAL")]
    lines = [
        "# Chronological NSE walk-forward evaluation",
        "",
        "**Retrospective holdout evaluation:** 2025-2026 full-period results were inspected previously. The holdout below is not sealed or untouched out-of-sample evidence.",
        "",
        f"Available NSE sessions: {min(calendar).date()} through {max(calendar).date()} ({len(calendar)} sessions).",
        "Each period starts with INR 10,00,000 and no positions or pending orders. Indicator warm-up uses earlier historical bars, while only signals dated within that period are eligible. Entries require the immediately following NSE session to remain inside the same period. Open positions at the period end are marked to market; nothing is carried into the next period.",
        "",
        "Metrics use the existing cost, slippage, ranking, position-sizing, entry, and exit rules. Trade return is realized net P&L divided by entry fill notional. Expectancy is mean realized net INR per closed trade. Top-stock P&L includes open unrealized P&L. Top-five percentages may be unusually large when period net profit is close to zero.",
        "",
        "## Period comparison",
        "",
        "| Period | Strategy | ATR | Signals | Trades | Closed | Win rate | Net return | Max DD | Avg / median trade return | Expectancy | Profit factor | Positive stocks | Top 5 / net | Ex-top-5 profit |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in period_rows.itertuples(index=False):
        lines.append(
            f"| {row.period_label} | {row.strategy} | {row.atr_multiplier:g}x | {int(row.signals)} | {int(row.trades)} | {int(row.closed_trades)} | {row.win_rate_pct:.1f}% | {row.net_return_pct:.2f}% | {row.max_drawdown_pct:.2f}% | {row.average_trade_return_pct if pd.notna(row.average_trade_return_pct) else float('nan'):.2f}% / {row.median_trade_return_pct if pd.notna(row.median_trade_return_pct) else float('nan'):.2f}% | INR {row.expectancy_inr if pd.notna(row.expectancy_inr) else 0:,.0f} | {row.profit_factor if pd.notna(row.profit_factor) else float('nan'):.2f} | {row.positive_stocks_pct:.1f}% ({int(row.positive_stocks)}/{int(row.traded_stocks)}) | INR {row.top5_contribution_inr:,.0f} ({row.top5_contribution_pct_net if pd.notna(row.top5_contribution_pct_net) else float('nan'):.1f}%) | INR {row.profit_ex_top5_inr:,.0f} |"
        )
    lines += [
        "",
        "## Period accounting reconciliation",
        "",
        "| Period | Strategy | ATR | Start capital | End cash | Open market value | Realized P&L | Unrealized P&L | Marked equity | Net return |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in period_rows.itertuples(index=False):
        lines.append(
            f"| {row.period_label} | {row.strategy} | {row.atr_multiplier:g}x | INR {row.starting_capital_inr:,.0f} | INR {row.ending_cash_inr:,.0f} | INR {row.open_market_value_inr:,.0f} | INR {row.realized_pnl_inr:,.0f} | INR {row.unrealized_pnl_inr:,.0f} | INR {row.ending_equity_inr:,.0f} | {row.net_return_pct:.2f}% |"
        )
    lines += [
        "",
        "Cash plus open market value equals marked equity. Starting capital plus realized P&L plus unrealized P&L also equals marked equity; the exact deltas are included in the CSV.",
        "",
        "## Annual results within each period",
        "",
        "| Period | Year | Strategy | ATR | Signals | Entries | Closed | Win rate | Net return | Max DD | Avg / median trade return | Expectancy | Profit factor |",
        "|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in annual_rows.itertuples(index=False):
        avg = row.average_trade_return_pct if pd.notna(row.average_trade_return_pct) else float("nan")
        median = row.median_trade_return_pct if pd.notna(row.median_trade_return_pct) else float("nan")
        expectancy = row.expectancy_inr if pd.notna(row.expectancy_inr) else 0.0
        pf = row.profit_factor if pd.notna(row.profit_factor) else float("nan")
        lines.append(
            f"| {row.period_label} | {int(row.year)} | {row.strategy} | {row.atr_multiplier:g}x | {int(row.signals)} | {int(row.trades)} | {int(row.closed_trades)} | {row.win_rate_pct:.1f}% | {row.net_return_pct:.2f}% | {row.max_drawdown_pct:.2f}% | {avg:.2f}% / {median:.2f}% | INR {expectancy:,.0f} | {pf:.2f} |"
        )
    lines += [
        "",
        "STOCK rows in the CSV provide each traded stock's contribution. PERIOD rows include top-five/top-ten concentration and profit excluding the top five.",
        "",
        "## Data diagnostics",
        "",
        "Data-quality exclusions (including insufficient-history symbols), significant-gap review symbols, missing and zero-volume sessions while positions were open, and delayed exits are recorded on period rows. Open-position marks at period end use the existing portfolio policy and are not charged hypothetical future exit costs.",
        "",
        "Data-quality exclusions (including insufficient-history symbols), significant-gap review symbols, missing and zero-volume sessions while positions were open, and delayed exits are recorded on period rows. Open-position marks at period end use the existing portfolio policy and are not charged hypothetical future exit costs.",
        "",
        "## Limitations",
        "",
        "This framework is retrospective, not an untouched out-of-sample test. It retains current-universe survivorship bias, unverified corporate-action adjustment provenance, and the existing illustrative uniform cost/slippage schedule. Missing stock sessions can hide price moves and affect exit timing. These historical simulations are not evidence of future profitability and do not place broker orders.",
        "",
    ]
    return "\n".join(lines)


def write_walk_forward_reports(results: pd.DataFrame, calendar,
                               csv_path=OUTPUT_CSV, markdown_path=OUTPUT_MD):
    csv_path, markdown_path = Path(csv_path), Path(markdown_path)
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    markdown_path.parent.mkdir(parents=True, exist_ok=True)
    results.to_csv(csv_path, index=False)
    markdown_path.write_text(_format_report(results, calendar), encoding="utf-8")
    return csv_path, markdown_path


def main():
    results, calendar = evaluate_walk_forward()
    csv_path, markdown_path = write_walk_forward_reports(results, calendar)
    print(f"Wrote {csv_path}")
    print(f"Wrote {markdown_path}")


if __name__ == "__main__":
    main()
