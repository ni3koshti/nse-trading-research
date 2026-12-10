"""Portfolio statistics and reproducible backtest report exports."""
from __future__ import annotations

from pathlib import Path

import pandas as pd


def summarize_run(trades: pd.DataFrame, equity: pd.DataFrame, starting_capital: float,
                 strategy: str, atr_multiplier: float) -> dict:
    closed = trades.loc[trades.status == "CLOSED"].copy() if not trades.empty else pd.DataFrame()
    opened = trades.loc[trades.status == "OPEN_AT_END"].copy() if not trades.empty else pd.DataFrame()
    pnl = pd.to_numeric(closed.get("realized_net_pnl", pd.Series(dtype=float)), errors="coerce").dropna()
    winners, losers = pnl[pnl > 0], pnl[pnl < 0]
    gross_wins = float(winners.sum())
    gross_losses = float(abs(losers.sum()))
    profit_factor = gross_wins / gross_losses if gross_losses else (float("inf") if gross_wins else 0.0)
    final_capital = float(equity.equity.iloc[-1]) if not equity.empty else float(starting_capital)
    dates = pd.to_datetime(equity.date, errors="coerce") if not equity.empty else pd.Series(dtype="datetime64[ns]")
    elapsed_days = int((dates.iloc[-1] - dates.iloc[0]).days) if len(dates) > 1 else 0
    cagr = ((final_capital / starting_capital) ** (365.25 / elapsed_days) - 1) * 100 \
        if elapsed_days > 0 and final_capital > 0 else float("nan")
    fees = pd.to_numeric(trades.get("transaction_costs_paid", pd.Series(dtype=float)), errors="coerce").fillna(0)
    brokerage = pd.to_numeric(trades.get("brokerage_total", pd.Series(dtype=float)), errors="coerce").fillna(0)
    slippage = pd.to_numeric(trades.get("slippage_costs", pd.Series(dtype=float)), errors="coerce").fillna(0)
    avg_hold = pd.to_numeric(closed.get("holding_sessions", pd.Series(dtype=float)), errors="coerce").mean()
    max_dd = float(pd.to_numeric(equity.drawdown_pct, errors="coerce").min()) if not equity.empty else 0.0
    return {
        "strategy": strategy, "atr_multiplier": atr_multiplier,
        "initial_capital": starting_capital, "final_capital": final_capital,
        "net_profit": final_capital - starting_capital,
        "return_pct": (final_capital / starting_capital - 1) * 100,
        "cagr_pct": cagr, "realized_pnl": float(pnl.sum()),
        "unrealized_pnl": float(pd.to_numeric(equity.unrealized_pnl, errors="coerce").iloc[-1])
            if not equity.empty else 0.0,
        "total_trades": int(len(closed)), "winning_trades": int((pnl > 0).sum()),
        "losing_trades": int((pnl < 0).sum()), "open_positions_end": int(len(opened)),
        "win_rate_pct": float((pnl > 0).mean() * 100) if len(pnl) else 0.0,
        "average_winning_trade": float(winners.mean()) if len(winners) else 0.0,
        "average_losing_trade": float(losers.mean()) if len(losers) else 0.0,
        "average_profit_loss_per_trade": float(pnl.mean()) if len(pnl) else 0.0,
        "profit_factor": profit_factor,
        "max_drawdown_pct": max_dd,
        "average_holding_sessions": float(avg_hold) if pd.notna(avg_hold) else 0.0,
        "largest_winning_trade": float(winners.max()) if len(winners) else 0.0,
        "largest_losing_trade": float(losers.min()) if len(losers) else 0.0,
        "average_exposure_pct": float(pd.to_numeric(equity.gross_exposure_pct, errors="coerce").mean()) if not equity.empty else 0.0,
        "max_exposure_pct": float(pd.to_numeric(equity.gross_exposure_pct, errors="coerce").max()) if not equity.empty else 0.0,
        "average_cash_utilization_pct": float(pd.to_numeric(equity.cash_utilization_pct, errors="coerce").mean()) if not equity.empty else 0.0,
        "total_transaction_costs": float(fees.sum()), "total_brokerage": float(brokerage.sum()),
        "total_slippage_costs": float(slippage.sum()),
        "excluded_signals": int((trades.status.eq("EXCLUDED") &
                                  trades.record_type.eq("SIGNAL_DECISION")).sum()) if not trades.empty else 0,
        "data_exclusions": int(trades.record_type.eq("DATA_EXCLUSION").sum()) if not trades.empty else 0,
        "data_quality_warnings": int(trades.record_type.eq("DATA_QUALITY_WARNING").sum()) if not trades.empty else 0,
        "max_hold_delayed_exits": int(trades.max_hold_delay_flag.fillna(False).astype(bool).sum()) if not trades.empty else 0,
        "technical_exit_delayed_trades": int(trades.technical_exit_delay_flag.fillna(False).astype(bool).sum()) if not trades.empty else 0,
    }


def write_run_files(report_dir, strategy, multiplier, trades, equity):
    report_dir = Path(report_dir)
    report_dir.mkdir(parents=True, exist_ok=True)
    tag = f"{multiplier:g}".replace(".", "_")
    stem = f"{strategy.lower()}_atr_{tag}"
    trades.to_csv(report_dir / f"{stem}_trades.csv", index=False)
    equity.to_csv(report_dir / f"{stem}_equity.csv", index=False)
    return stem


def write_comparison(report_dir, summaries):
    path = Path(report_dir) / "strategy_comparison.csv"
    pd.DataFrame(summaries).to_csv(path, index=False)
    return path


def write_markdown_summary(report_dir, summaries, config, start_date, end_date, data_warnings=()):
    report_dir = Path(report_dir)
    rows = []
    for item in summaries:
        rows.append("| {strategy} | {atr_multiplier:.1f}x | ₹{initial_capital:,.0f} | "
                    "₹{final_capital:,.0f} | ₹{net_profit:,.0f} | {return_pct:.2f}% | "
                    "{total_trades} | {win_rate_pct:.1f}% | {max_drawdown_pct:.2f}% | "
                    "₹{total_transaction_costs:,.0f} |".format(**item))
    detailed_runs = []
    for item in summaries:
        pf = "∞" if item["profit_factor"] == float("inf") else f"{item['profit_factor']:.2f}"
        detailed_runs.extend([
            f"### {item['strategy']}: ATR {item['atr_multiplier']:.1f}x",
            "",
            f"- Capital: initial ₹{item['initial_capital']:,.0f}; final marked equity ₹{item['final_capital']:,.0f}; net profit ₹{item['net_profit']:,.0f} ({item['return_pct']:.2f}%); CAGR {item['cagr_pct']:.2f}%.",
            f"- P&L: realized ₹{item['realized_pnl']:,.0f}; unrealized ₹{item['unrealized_pnl']:,.0f}.",
            f"- Trades: {item['total_trades']} closed, {item['winning_trades']} winners, {item['losing_trades']} losers, {item['open_positions_end']} open at end; win rate {item['win_rate_pct']:.1f}%.",
            f"- Per trade: average winner ₹{item['average_winning_trade']:,.0f}; average loser ₹{item['average_losing_trade']:,.0f}; average P/L ₹{item['average_profit_loss_per_trade']:,.0f}; profit factor {pf}.",
            f"- Risk and duration: maximum drawdown {item['max_drawdown_pct']:.2f}%; average holding {item['average_holding_sessions']:.1f} sessions; largest win ₹{item['largest_winning_trade']:,.0f}; largest loss ₹{item['largest_losing_trade']:,.0f}.",
            f"- Portfolio use: average / maximum exposure {item['average_exposure_pct']:.1f}% / {item['max_exposure_pct']:.1f}%; average cash utilization {item['average_cash_utilization_pct']:.1f}%.",
            f"- Costs: transaction charges ₹{item['total_transaction_costs']:,.0f}; brokerage ₹{item['total_brokerage']:,.0f}; slippage ₹{item['total_slippage_costs']:,.0f}.",
            f"- Audit: {item['candidate_signals']} engine signals; {item['excluded_signals']} rejected signals; {item['data_exclusions']} stock/data exclusions; {item['data_quality_warnings']} data-gap review flags; {item['max_hold_delayed_exits']} delayed max-hold exits; {item['technical_exit_delayed_trades']} delayed technical exits.",
            "",
        ])
    cost = config.cost
    text = [
        "# NSE daily swing strategy backtest",
        "",
        f"Simulation dates: **{start_date} to {end_date}**. These are historical simulations, not evidence of future profitability.",
        "",
        "## Run comparison",
        "",
        "| Strategy | Stop | Initial capital | Final equity | Net profit | Return | Closed trades | Win rate | Max drawdown | Transaction costs |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        *rows,
        "",
        "Full metrics are in `strategy_comparison.csv`; each run has a trade-history CSV and daily equity-curve CSV.",
        "Trade-history files include excluded candidate signals and data exclusions with explicit reasons. Open positions at the end remain open and are marked to market.",
        "",
        "## Detailed run metrics",
        "",
        *detailed_runs,
        "## Execution and portfolio assumptions",
        "",
        f"- Starting cash ₹{config.starting_capital:,.0f}; risk budget {config.risk_per_trade:.2%} of current marked equity per position; maximum {config.max_simultaneous_positions} concurrent positions; cash reserve {config.cash_reserve_fraction:.1%}.",
        f"- Position size is integer shares and must fit both the cash reserve and the risk budget after estimated round-trip fees and slippage. Stop is entry fill less signal-session ATR14 × multiplier.",
        "- Next NSE calendar session Open is the only entry attempt. A missing, invalid, or zero-volume stock bar on that date excludes the signal; entry is never deferred.",
        f"- Exit order: gap below stop at Open; previously scheduled technical exit at Open; intraday Low stop; then close-time technical-exit scheduling. Technical exit conditions are Close < EMA50 or RSI14 < {config.technical_exit_rsi_threshold:g} and execute at the next executable stock Open.",
        f"- Maximum holding period is {config.max_holding_sessions} NSE sessions, counting the entry session as session one. If no executable bar exists on the expiry session, exit at the first subsequent executable Open and flag the delay; otherwise exit at the expiry-session Close.",
        "- Candidate ordering when simultaneous: RSI14 descending, relative volume descending, then symbol alphabetically. Phase 2 provides no strategy-score field.",
        "- Zero-volume bars are not executable for entries or exits. Valid OHLC on zero-volume dates may update a mark or technical close condition, but no fill is assumed. Missing dates are never filled; valuation carries the last observed close and flags stale marks.",
        "- Open positions contribute daily unrealized P&L separately from realized closed-trade P&L. Daily equity is cash plus market value, before hypothetical future exit charges on open positions.",
        "- Exposure is gross marked position value divided by equity; cash utilization is gross marked position value divided by starting capital. The equity curve separately reports actual cash balance.",
        "- Trade history counts missing and zero-volume stock sessions while positions are open, and flags delayed technical and maximum-holding exits.",
        "",
        "## Cost model",
        "",
        "The following **current illustrative Zerodha-style delivery schedule is applied uniformly across all historical dates**; it is not a historical effective-dated fee reconstruction or a broker quote:",
        f"- Brokerage: ₹{cost.brokerage_fixed_per_order:,.2f} fixed per order plus {cost.brokerage_rate:.4%} of turnover, with the variable component capped at ₹{cost.brokerage_cap_per_order:,.2f} (default zero for delivery).",
        f"- STT: {cost.stt_buy_rate:.3%} on buys and {cost.stt_sell_rate:.3%} on sells; NSE transaction charge {cost.exchange_transaction_rate:.5%} each side; SEBI turnover fee {cost.sebi_turnover_rate:.4%} each side.",
        f"- Stamp duty: {cost.stamp_duty_buy_rate:.3%} on buys; GST {cost.gst_rate:.0%} on brokerage, exchange and SEBI charges. DP sell charge ₹{cost.dp_sell_per_scrip_including_gst:.2f} per scrip per selling day already includes GST; no additional GST is applied to it.",
        f"- Slippage: {config.slippage_bps_per_side:g} bps each side. Actual fills are adverse by this amount from the selected reference price.",
        "- Rates are configurable in `backtest/config.py` and the engine CLI. NSE publishes the statutory levies and STT schedule; the Zerodha schedule is used as a broker-specific proxy. [NSE levies](https://www.nseindia.com/static/invest/first-time-investor-sebi-turnover-fees-stt-other-levies) · [Zerodha charges](https://zerodha.com/charges).",
        "",
        "## Limitations",
        "",
        "- **Survivorship bias:** the available universe is the current Nifty 500 constituent set and does not reconstruct historical constituents or delisted securities.",
        "- **Corporate actions:** normalized OHLC is passed through from files downloaded with `auto_adjust=True`, but adjustment history is not independently verifiable from the stored CSVs. Adjusted historical values can affect signals, stops, and returns.",
        "- **Data gaps:** stock-specific missing dates are not repaired. Stops and exits cannot be observed during missing bars; open positions are marked using the last available close until a new valid observation. All delayed exits and excluded signals are recorded.",
        "- **Flagged gap review:** " + ("; ".join(f"{item['symbol']} ({item['reason']})" for item in data_warnings)
                                         if data_warnings else "no significant per-symbol gap warnings in the validation report."),
        "- **Market impact / liquidity:** fixed percentage slippage does not model order-book depth, partial fills, price bands, market impact, or broker-specific order handling. This is a research simulation only; no broker orders are placed.",
        "- Taxes on capital gains, dividends, financing, and other account-specific charges are not included.",
        "",
    ]
    (report_dir / "backtest_summary.md").write_text("\n".join(text), encoding="utf-8")
