"""Phase 3.4 robustness and concentration analysis.

This module reads the existing baseline outputs and reuses, without modifying,
the established simulator for independent exclusion sensitivity reruns.
"""
from __future__ import annotations

from pathlib import Path
import sys

import numpy as np
import pandas as pd

NSE_DIR = Path(__file__).resolve().parents[1]
if str(NSE_DIR) not in sys.path:
    sys.path.insert(0, str(NSE_DIR))

from backtest.config import DEFAULT_CONFIG
from backtest.engine import (
    PROCESSED_DIR, REPORT_DIR, UNIVERSE_FILE, _read_raw_row_map,
)
from backtest.portfolio import simulate_portfolio
from backtest.walk_forward import (
    PERIODS, EvaluationPeriod, _period_rows, signals_in_period, simulate_period,
)
from strategies.common import default_completed_through, load_normalized_history

SECTOR_CSV = REPORT_DIR / "sector_attribution.csv"
STOCK_CSV = REPORT_DIR / "stock_concentration.csv"
REGIME_CSV = REPORT_DIR / "market_regime_analysis.csv"
SUMMARY_MD = REPORT_DIR / "robustness_phase_3_4.md"
STARTING_CAPITAL = DEFAULT_CONFIG.starting_capital
_DEFAULT_CONFIG_SIGNATURE = repr(DEFAULT_CONFIG)
INDUSTRY_SOURCE = "data/nifty500_constituents.csv:Industry (via data/nifty500_universe.csv)"
INDUSTRY_SOURCE_STATUS = "STATIC_CLASSIFICATION_SNAPSHOT_DATE_UNKNOWN"
_SIGNAL_FIELDS = ["date", "symbol", "entry_reference_price", "ATR14", "RSI14",
                  "EMA20", "EMA50", "MACD", "relative_volume", "strategy"]
REGIME_RULE = (
    "At close t: bullish if NIFTY50 Close > trailing 200-session EMA and EMA200(t) > EMA200(t-20); "
    "bearish if both inequalities reverse; otherwise sideways. Requires 220 valid closes. "
    "Entry regime is the prior valid NIFTY close known at the entry Open."
)


def _true_mask(values: pd.Series) -> pd.Series:
    return values.map(lambda x: x if isinstance(x, bool) else
                      str(x).strip().lower() in {"true", "1", "yes"})


def _execution_indicators(history: pd.DataFrame) -> pd.DataFrame:
    """Calculate only fields the unchanged execution simulator reads from bars."""
    frame = history.copy().sort_values("Date").reset_index(drop=True)
    frame["EMA50"] = frame.Close.ewm(span=50, adjust=False).mean()
    delta = frame.Close.diff()
    average_gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    average_loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    relative_strength = average_gain / average_loss
    frame["RSI14"] = 100 - 100 / (1 + relative_strength)
    frame.loc[(average_loss == 0) & (average_gain > 0), "RSI14"] = 100.0
    frame.loc[(average_gain == 0) & (average_loss > 0), "RSI14"] = 0.0
    return frame


def _load_replay_inputs(processed_dir, report_dir, universe_file):
    """Load just normalized histories needed by saved baseline signal candidates.

    The exported signals are verified against every baseline trade history before
    use. This avoids recomputing 500 symbol signal frames; execution bars and
    indicators still come from normalized data and the unchanged simulator.
    """
    processed_dir, report_dir = Path(processed_dir), Path(report_dir)
    cutoff = default_completed_through()
    calendar_frame = pd.read_csv(processed_dir / "nse_trading_calendar.csv")
    calendar_frame["Date"] = pd.to_datetime(calendar_frame.Date, errors="coerce").dt.normalize()
    calendar = sorted(set(calendar_frame.loc[
        calendar_frame.Date.notna() & calendar_frame.Date.le(cutoff), "Date"]))
    if not calendar:
        raise ValueError("No NSE sessions in normalized calendar")
    cutoff = min(cutoff, max(calendar))
    nifty = load_normalized_history(processed_dir / "NIFTY50.csv", completed_through=cutoff)
    if nifty.empty:
        raise ValueError("No valid normalized NIFTY50 data")
    signal_frames, exclusions, warnings = {}, {}, {}
    symbols = set()
    for strategy in ("BREAKOUT", "PULLBACK"):
        signals_path = report_dir / f"{strategy.lower()}_signals.csv"
        signals = pd.read_csv(signals_path)
        missing = set(_SIGNAL_FIELDS) - set(signals.columns)
        if missing:
            raise ValueError(f"{signals_path.name} lacks required fields: {sorted(missing)}")
        signals["date"] = pd.to_datetime(signals.date, errors="coerce").dt.strftime("%Y-%m-%d")
        signals = signals.loc[pd.to_datetime(signals.date, errors="coerce").le(cutoff)].copy()
        signals["symbol"] = signals.symbol.astype(str)
        signals["strategy"] = strategy
        signal_frames[strategy] = signals[_SIGNAL_FIELDS].reset_index(drop=True)
        symbols.update(signals.symbol.astype(str))
        for multiplier in DEFAULT_CONFIG.atr_multipliers:
            tag = f"{multiplier:g}".replace(".", "_")
            baseline = pd.read_csv(report_dir / f"{strategy.lower()}_atr_{tag}_trades.csv")
            decisions = baseline.loc[baseline.record_type.eq("SIGNAL_DECISION")].copy()
            baseline_pairs = list(zip(decisions.signal_date.astype(str), decisions.symbol.astype(str)))
            signal_pairs = list(zip(signal_frames[strategy].date.astype(str),
                                    signal_frames[strategy].symbol.astype(str)))
            from collections import Counter
            if Counter(baseline_pairs) != Counter(signal_pairs):
                raise AssertionError(f"Saved {strategy} signal export does not match baseline ATR {multiplier:g} decisions")
            decisions = decisions.sort_values(["signal_date", "symbol"]).reset_index(drop=True)
            exported = signal_frames[strategy].sort_values(["date", "symbol"]).reset_index(drop=True)
            for source, target in (("ATR14", "ATR14_signal"), ("RSI14", "RSI14_signal"),
                                   ("relative_volume", "relative_volume_signal")):
                left = pd.to_numeric(exported[source], errors="coerce").to_numpy()
                right = pd.to_numeric(decisions[target], errors="coerce").to_numpy()
                if len(left) != len(right) or not np.allclose(left, right, rtol=0, atol=1e-6,
                                                               equal_nan=True):
                    raise AssertionError(f"Saved {strategy} {source} differs from baseline trade history")
        representative_tag = f"{DEFAULT_CONFIG.atr_multipliers[0]:g}".replace(".", "_")
        representative = pd.read_csv(report_dir / f"{strategy.lower()}_atr_{representative_tag}_trades.csv")
        exclusions[strategy] = (representative.loc[representative.record_type.eq("DATA_EXCLUSION"),
                                                   ["symbol", "exclusion_reason"]]
                                .drop_duplicates().rename(columns={"exclusion_reason": "reason"})
                                .to_dict("records"))
        warnings[strategy] = (representative.loc[representative.record_type.eq("DATA_QUALITY_WARNING"),
                                                 ["symbol", "exclusion_reason"]]
                              .drop_duplicates().rename(columns={"exclusion_reason": "reason"})
                              .to_dict("records"))
    prepared, raw_rows = {}, {}
    for symbol in sorted(symbols):
        path = Path(processed_dir) / f"{symbol}.csv"
        if not path.exists():
            raise FileNotFoundError(f"Normalized data missing for signal symbol {symbol}")
        raw_rows[symbol] = _read_raw_row_map(path, cutoff)
        history = load_normalized_history(path, completed_through=cutoff)
        prepared[symbol] = _execution_indicators(history)
    return calendar, prepared, raw_rows, signal_frames, exclusions, warnings, cutoff, nifty


def industry_map(universe: pd.DataFrame) -> tuple[dict[str, str], dict[str, str]]:
    """Create an explicit symbol mapping; conflicts and missing values fail closed."""
    symbol_col = "Yahoo Symbol" if "Yahoo Symbol" in universe else "Symbol"
    if symbol_col not in universe or "Industry" not in universe:
        raise ValueError("Universe must contain Symbol/Yahoo Symbol and Industry")
    source = universe[[symbol_col, "Industry"]].copy()
    source[symbol_col] = source[symbol_col].astype(str).str.strip()
    source["Industry"] = source["Industry"].astype("string").str.strip()
    mappings: dict[str, str] = {}
    statuses: dict[str, str] = {}
    for symbol, rows in source.groupby(symbol_col, dropna=False):
        values = sorted({str(v) for v in rows.Industry.dropna() if str(v).strip()})
        if len(values) == 1:
            mappings[str(symbol)] = values[0]
            statuses[str(symbol)] = "MAPPED_STATIC_SOURCE"
        elif len(values) == 0:
            mappings[str(symbol)] = "UNAVAILABLE_OR_AMBIGUOUS"
            statuses[str(symbol)] = "MISSING_CLASSIFICATION"
        else:
            mappings[str(symbol)] = "UNAVAILABLE_OR_AMBIGUOUS"
            statuses[str(symbol)] = "CONFLICTING_CLASSIFICATIONS"
    return mappings, statuses


def classify_market_regime(index: pd.DataFrame, ema_period: int = 200,
                           slope_lookback: int = 20) -> pd.DataFrame:
    """Causally label valid index sessions using a fixed long-trend rule."""
    if ema_period < 2 or slope_lookback < 1:
        raise ValueError("EMA and slope periods must be positive (EMA >= 2)")
    required = {"Date", "Close"}
    if not required.issubset(index.columns):
        raise ValueError(f"NIFTY data missing columns: {sorted(required - set(index.columns))}")
    data = index.copy()
    data["Date"] = pd.to_datetime(data.Date, errors="coerce").dt.normalize()
    data["Close"] = pd.to_numeric(data.Close, errors="coerce")
    data = data.loc[data.Date.notna() & data.Close.gt(0)]
    if "valid_price_observation" in data:
        data = data.loc[_true_mask(data.valid_price_observation)]
    data = data.sort_values("Date").drop_duplicates("Date", keep=False).reset_index(drop=True)
    data["EMA200"] = data.Close.ewm(span=ema_period, adjust=False,
                                    min_periods=ema_period).mean()
    data["EMA200_SLOPE_REFERENCE"] = data.EMA200.shift(slope_lookback)
    warm = data.EMA200.notna() & data.EMA200_SLOPE_REFERENCE.notna()
    bullish = warm & data.Close.gt(data.EMA200) & data.EMA200.gt(data.EMA200_SLOPE_REFERENCE)
    bearish = warm & data.Close.lt(data.EMA200) & data.EMA200.lt(data.EMA200_SLOPE_REFERENCE)
    data["market_regime"] = np.select(
        [bullish, bearish, warm], ["BULLISH", "BEARISH", "SIDEWAYS"],
        default="UNCLASSIFIED_WARMUP",
    )
    return data[["Date", "Close", "EMA200", "EMA200_SLOPE_REFERENCE", "market_regime"]]


def stock_contributions(trades: pd.DataFrame) -> pd.DataFrame:
    """Aggregate realized and ending unrealized P&L per stock."""
    if trades.empty:
        return pd.DataFrame(columns=["symbol", "realized_pnl_inr", "unrealized_pnl_inr",
                                     "stock_pnl_inr", "closed_trades", "open_positions"])
    active = trades.loc[trades.status.isin(["CLOSED", "OPEN_AT_END"])].copy()
    if active.empty:
        return pd.DataFrame(columns=["symbol", "realized_pnl_inr", "unrealized_pnl_inr",
                                     "stock_pnl_inr", "closed_trades", "open_positions"])
    active["realized_pnl_inr"] = pd.to_numeric(active.realized_net_pnl, errors="coerce").fillna(0.0)
    active["unrealized_pnl_inr"] = pd.to_numeric(active.unrealized_pnl, errors="coerce").fillna(0.0)
    active["closed_trade_flag"] = active.status.eq("CLOSED").astype(int)
    active["open_position_flag"] = active.status.eq("OPEN_AT_END").astype(int)
    grouped = active.groupby("symbol", as_index=False).agg(
        realized_pnl_inr=("realized_pnl_inr", "sum"),
        unrealized_pnl_inr=("unrealized_pnl_inr", "sum"),
        closed_trades=("closed_trade_flag", "sum"),
        open_positions=("open_position_flag", "sum"),
    )
    grouped["stock_pnl_inr"] = grouped.realized_pnl_inr + grouped.unrealized_pnl_inr
    return grouped.sort_values(["stock_pnl_inr", "symbol"], ascending=[False, True]).reset_index(drop=True)


def _net_profit_status(net_profit: float, starting_capital: float) -> str:
    return ("ZERO_NET_PROFIT" if abs(net_profit) < 1e-8 else
            "SMALL_NET_DENOMINATOR" if abs(net_profit) < starting_capital * 0.01 else
            "NEGATIVE_NET_PROFIT_DENOMINATOR" if net_profit < 0 else "POSITIVE_NET_PROFIT_DENOMINATOR")


def run_metrics(trades: pd.DataFrame, equity: pd.DataFrame,
                starting_capital: float = STARTING_CAPITAL) -> dict:
    """Common portfolio statistics used for baseline/rerun comparisons."""
    closed = trades.loc[trades.status.eq("CLOSED")].copy() if not trades.empty else trades.copy()
    active = trades.loc[trades.status.isin(["CLOSED", "OPEN_AT_END"])] if not trades.empty else trades
    pnl = pd.to_numeric(closed.get("realized_net_pnl", pd.Series(dtype=float)), errors="coerce").fillna(0.0)
    wins, losses = pnl[pnl > 0], pnl[pnl < 0]
    gross_loss = abs(float(losses.sum()))
    final_equity = float(equity.iloc[-1].equity) if not equity.empty else starting_capital
    drawdown = (float(pd.to_numeric(equity.drawdown_pct, errors="coerce").min())
                if not equity.empty else 0.0)
    notionals = (pd.to_numeric(closed.get("entry_fill_price", pd.Series(dtype=float)), errors="coerce") *
                 pd.to_numeric(closed.get("shares", pd.Series(dtype=float)), errors="coerce"))
    trade_returns = 100.0 * pnl / notionals.replace(0, np.nan)
    fees = pd.to_numeric(active.get("transaction_costs_paid", pd.Series(dtype=float)), errors="coerce").fillna(0.0)
    slippage = pd.to_numeric(active.get("slippage_costs", pd.Series(dtype=float)), errors="coerce").fillna(0.0)
    executed_entries = int(len(active))
    return {
        "starting_capital_inr": float(starting_capital), "ending_equity_inr": final_equity,
        "net_profit_inr": final_equity - starting_capital,
        "net_return_pct": 100.0 * (final_equity / starting_capital - 1.0),
        "max_drawdown_pct": drawdown, "executed_entries": executed_entries,
        "closed_trades": int(len(closed)), "win_rate_pct": 100.0 * float((pnl > 0).mean()) if len(pnl) else 0.0,
        "expectancy_inr": float(pnl.mean()) if len(pnl) else 0.0,
        "profit_factor": float(wins.sum() / gross_loss) if gross_loss else (float("inf") if len(wins) else 0.0),
        "average_trade_return_pct": float(trade_returns.mean()) if len(trade_returns) else np.nan,
        "median_trade_return_pct": float(trade_returns.median()) if len(trade_returns) else np.nan,
        "transaction_costs_inr": float(fees.sum()), "slippage_costs_inr": float(slippage.sum()),
        "traded_stocks": int(active.symbol.nunique()) if not active.empty else 0,
    }


def _sector_rows(scope: str, strategy: str, atr: float, trades: pd.DataFrame,
                 equity: pd.DataFrame, mappings: dict[str, str],
                 statuses: dict[str, str], starting_capital: float) -> list[dict]:
    active = trades.loc[trades.status.isin(["CLOSED", "OPEN_AT_END"])].copy()
    if active.empty:
        active = pd.DataFrame(columns=["symbol", "status", "realized_net_pnl", "unrealized_pnl"])
    active["industry"] = active.symbol.map(mappings).fillna("UNAVAILABLE_OR_AMBIGUOUS")
    active["classification_status"] = active.symbol.map(statuses).fillna("NO_UNIVERSE_MATCH")
    active["realized_pnl_inr"] = pd.to_numeric(active.realized_net_pnl, errors="coerce").fillna(0.0)
    active["unrealized_pnl_inr"] = pd.to_numeric(active.unrealized_pnl, errors="coerce").fillna(0.0)
    active["closed_flag"] = active.status.eq("CLOSED").astype(int)
    active["open_flag"] = active.status.eq("OPEN_AT_END").astype(int)
    active["win_flag"] = (active.status.eq("CLOSED") & active.realized_pnl_inr.gt(0)).astype(int)
    active["loss_flag"] = (active.status.eq("CLOSED") & active.realized_pnl_inr.lt(0)).astype(int)
    active["absolute_loss"] = (-active.realized_pnl_inr).where(active.realized_pnl_inr.lt(0), 0.0)
    by_industry = active.groupby("industry", dropna=False).agg(
        realized_pnl_inr=("realized_pnl_inr", "sum"),
        unrealized_pnl_inr=("unrealized_pnl_inr", "sum"),
        closed_trades=("closed_flag", "sum"), winning_trades=("win_flag", "sum"),
        losing_trades=("loss_flag", "sum"), gross_losses_inr=("absolute_loss", "sum"),
        open_positions=("open_flag", "sum"),
        mapped_symbols=("symbol", "nunique"),
        classification_status=("classification_status", lambda s: ";".join(sorted(set(s)))),
    ).reset_index()
    by_industry["industry_pnl_inr"] = by_industry.realized_pnl_inr + by_industry.unrealized_pnl_inr
    all_positive = float(by_industry.industry_pnl_inr.clip(lower=0).sum())
    net_profit = (float(equity.iloc[-1].equity) - starting_capital) if not equity.empty else 0.0
    net_status = _net_profit_status(net_profit, starting_capital)
    largest_idx = by_industry.industry_pnl_inr.idxmax() if not by_industry.empty else None
    largest = float(by_industry.loc[largest_idx, "industry_pnl_inr"]) if largest_idx is not None else 0.0
    largest_industry = str(by_industry.loc[largest_idx, "industry"]) if largest_idx is not None else ""
    if all_positive > 0:
        best_positive = by_industry.loc[by_industry.industry_pnl_inr.idxmax()]
        share_positive = 100.0 * max(0.0, float(best_positive.industry_pnl_inr)) / all_positive
    else:
        share_positive = np.nan
    net_ratio = 100.0 * largest / net_profit if abs(net_profit) > 1e-8 else np.nan
    rows = []
    for row in by_industry.sort_values("industry_pnl_inr", ascending=False).itertuples(index=False):
        rows.append({
            "row_type": "INDUSTRY", "scope": scope, "strategy": strategy, "atr_multiplier": atr,
            "industry": row.industry, "classification_source": INDUSTRY_SOURCE,
            "classification_source_status": INDUSTRY_SOURCE_STATUS,
            "classification_status": row.classification_status,
            "realized_pnl_inr": float(row.realized_pnl_inr),
            "ending_unrealized_pnl_inr": float(row.unrealized_pnl_inr),
            "industry_total_pnl_inr": float(row.industry_pnl_inr),
            "closed_trades": int(row.closed_trades), "winning_trades": int(row.winning_trades),
            "losing_trades": int(row.losing_trades),
            "win_rate_pct": 100.0 * row.winning_trades / row.closed_trades if row.closed_trades else np.nan,
            "expectancy_inr": float(row.realized_pnl_inr / row.closed_trades) if row.closed_trades else np.nan,
            "profit_factor": (float((row.realized_pnl_inr + row.gross_losses_inr) / row.gross_losses_inr)
                              if row.gross_losses_inr else np.nan),
            "trade_frequency_pct": (100.0 * row.closed_trades / max(1, int(by_industry.closed_trades.sum()))),
            "traded_symbols": int(row.mapped_symbols), "net_portfolio_profit_inr": net_profit,
            "largest_industry": largest_industry,
            "largest_industry_share_total_positive_industry_pnl_pct": share_positive,
            "largest_industry_contribution_pct_net_profit": net_ratio,
            "net_profit_denominator_status": net_status,
            "total_positive_industry_pnl_inr": all_positive,
        })
    rows.append({
        "row_type": "CONCENTRATION_SUMMARY", "scope": scope, "strategy": strategy,
        "atr_multiplier": atr, "industry": "", "classification_source": INDUSTRY_SOURCE,
        "classification_source_status": INDUSTRY_SOURCE_STATUS, "classification_status": "",
        "realized_pnl_inr": float(active.realized_pnl_inr.sum()) if not active.empty else 0.0,
        "ending_unrealized_pnl_inr": float(active.unrealized_pnl_inr.sum()) if not active.empty else 0.0,
        "industry_total_pnl_inr": float(active.realized_pnl_inr.sum() + active.unrealized_pnl_inr.sum()) if not active.empty else 0.0,
        "closed_trades": int(active.closed_flag.sum()) if not active.empty else 0,
        "winning_trades": int(active.win_flag.sum()) if not active.empty else 0,
        "losing_trades": int(active.loss_flag.sum()) if not active.empty else 0,
        "win_rate_pct": 100.0 * int(active.win_flag.sum()) / int(active.closed_flag.sum()) if not active.empty and active.closed_flag.sum() else 0.0,
        "expectancy_inr": float(active.loc[active.closed_flag.eq(1), "realized_pnl_inr"].mean()) if not active.empty and active.closed_flag.sum() else 0.0,
        "profit_factor": np.nan, "trade_frequency_pct": 100.0,
        "traded_symbols": int(active.symbol.nunique()) if not active.empty else 0,
        "net_portfolio_profit_inr": net_profit, "largest_industry": largest_industry,
        "largest_industry_share_total_positive_industry_pnl_pct": share_positive,
        "largest_industry_contribution_pct_net_profit": net_ratio,
        "net_profit_denominator_status": net_status,
        "total_positive_industry_pnl_inr": all_positive,
    })
    return rows


def _stock_rows(scope: str, strategy: str, atr: float, trades: pd.DataFrame,
                net_profit: float, mappings: dict[str, str],
                basis: str = "REALIZED_PLUS_ENDING_UNREALIZED") -> list[dict]:
    stocks = stock_contributions(trades)
    rows = []
    for rank, item in enumerate(stocks.itertuples(index=False), start=1):
        rows.append({
            "row_type": "STOCK_CONTRIBUTION", "scope": scope, "strategy": strategy,
            "atr_multiplier": atr, "basis": basis, "symbol": item.symbol,
            "industry": mappings.get(str(item.symbol), "UNAVAILABLE_OR_AMBIGUOUS"),
            "rank": rank, "stock_pnl_inr": float(item.stock_pnl_inr),
            "realized_pnl_inr": float(item.realized_pnl_inr),
            "ending_unrealized_pnl_inr": float(item.unrealized_pnl_inr),
            "contribution_pct_net_profit": 100.0 * float(item.stock_pnl_inr) / net_profit if abs(net_profit) > 1e-8 else np.nan,
            "closed_trades": int(item.closed_trades), "open_positions": int(item.open_positions),
            "net_profit_denominator_status": _net_profit_status(net_profit, STARTING_CAPITAL),
            "top5_contributor": rank <= 5, "top10_contributor": rank <= 10,
        })
    return rows


def _calendar_year_stock_rows(scope: str, strategy: str, atr: float,
                               trades: pd.DataFrame, mappings: dict[str, str]) -> list[dict]:
    """Annual contributor ranks use realized P&L by exit year only."""
    closed = trades.loc[trades.status.eq("CLOSED")].copy()
    if closed.empty:
        return []
    closed["exit_date"] = pd.to_datetime(closed.exit_date, errors="coerce")
    closed["realized_net_pnl"] = pd.to_numeric(closed.realized_net_pnl, errors="coerce").fillna(0.0)
    rows = []
    annual_closed = closed.loc[closed.exit_date.notna()]
    for year, frame in annual_closed.groupby(annual_closed.exit_date.dt.year):
        by_stock = frame.groupby("symbol", as_index=False).agg(
            realized_pnl_inr=("realized_net_pnl", "sum"), closed_trades=("trade_id", "count"))
        by_stock = by_stock.sort_values(["realized_pnl_inr", "symbol"], ascending=[False, True])
        annual_total = float(by_stock.realized_pnl_inr.sum())
        for rank, item in enumerate(by_stock.itertuples(index=False), start=1):
            rows.append({
                "row_type": "CALENDAR_YEAR_REALIZED_STOCK", "scope": scope,
                "strategy": strategy, "atr_multiplier": atr, "year": int(year),
                "basis": "REALIZED_PNL_BY_EXIT_YEAR_ONLY", "symbol": item.symbol,
                "industry": mappings.get(str(item.symbol), "UNAVAILABLE_OR_AMBIGUOUS"),
                "rank": rank, "stock_pnl_inr": float(item.realized_pnl_inr),
                "realized_pnl_inr": float(item.realized_pnl_inr),
                "ending_unrealized_pnl_inr": np.nan,
                "contribution_pct_net_profit": 100.0 * float(item.realized_pnl_inr) / annual_total if abs(annual_total) > 1e-8 else np.nan,
                "closed_trades": int(item.closed_trades), "open_positions": 0,
                "net_profit_denominator_status": _net_profit_status(annual_total, STARTING_CAPITAL),
                "top5_contributor": rank <= 5, "top10_contributor": rank <= 10,
            })
    return rows


def _regime_rows(scope: str, strategy: str, atr: float, trades: pd.DataFrame,
                 equity: pd.DataFrame, regimes: pd.DataFrame) -> list[dict]:
    regime_map = regimes.set_index("Date").market_regime.to_dict()
    ordered_dates = pd.DatetimeIndex(regimes.Date)

    def prior_close_regime(date):
        stamp = pd.Timestamp(date).normalize()
        pos = ordered_dates.searchsorted(stamp, side="left") - 1
        if pos < 0:
            return "UNCLASSIFIED_WARMUP"
        return str(regimes.iloc[pos].market_regime)

    rows: list[dict] = []
    if not equity.empty:
        daily = equity.copy()
        daily["date"] = pd.to_datetime(daily.date, errors="coerce").dt.normalize()
        daily["market_regime"] = daily.date.map(regime_map).fillna("UNCLASSIFIED_WARMUP")
        daily["equity"] = pd.to_numeric(daily.equity, errors="coerce")
        daily["daily_marked_pnl_change_inr"] = daily.equity.diff()
        daily.loc[daily.index[0], "daily_marked_pnl_change_inr"] = float(daily.iloc[0].equity) - STARTING_CAPITAL
        daily["market_value"] = pd.to_numeric(daily.market_value, errors="coerce").fillna(0.0)
        daily["open_positions"] = pd.to_numeric(daily.open_positions, errors="coerce").fillna(0)
        for regime, part in daily.groupby("market_regime", sort=True):
            rows.append({
                "row_type": "DAILY_HOLDING_REGIME", "scope": scope, "strategy": strategy,
                "atr_multiplier": atr, "regime": regime, "regime_rule": REGIME_RULE,
                "sessions": int(len(part)), "daily_marked_pnl_change_inr": float(part.daily_marked_pnl_change_inr.sum()),
                "average_invested_capital_inr": float(part.market_value.mean()),
                "sessions_with_open_positions_pct": 100.0 * float(part.open_positions.gt(0).mean()),
                "average_open_positions": float(part.open_positions.mean()),
            })

    if not trades.empty:
        executed = trades.loc[trades.status.isin(["CLOSED", "OPEN_AT_END"])].copy()
        if not executed.empty:
            executed["entry_regime"] = executed.entry_date.map(prior_close_regime)
            executed["realized_net_pnl"] = pd.to_numeric(executed.realized_net_pnl, errors="coerce").fillna(0.0)
            executed["unrealized_pnl"] = pd.to_numeric(executed.unrealized_pnl, errors="coerce").fillna(0.0)
            executed["is_closed"] = executed.status.eq("CLOSED")
            executed["is_win"] = executed.is_closed & executed.realized_net_pnl.gt(0)
            executed["is_loss"] = executed.is_closed & executed.realized_net_pnl.lt(0)
            executed["loss_abs"] = (-executed.realized_net_pnl).where(executed.realized_net_pnl.lt(0), 0.0)
            for regime, part in executed.groupby("entry_regime", sort=True):
                closed = part.loc[part.is_closed]
                wins = float(closed.loc[closed.is_win, "realized_net_pnl"].sum())
                losses = float(closed.loc[closed.is_loss, "loss_abs"].sum())
                notional = (pd.to_numeric(closed.entry_fill_price, errors="coerce") *
                            pd.to_numeric(closed.shares, errors="coerce"))
                returns = 100.0 * closed.realized_net_pnl / notional.replace(0, np.nan)
                rows.append({
                    "row_type": "ENTRY_DATE_REGIME", "scope": scope, "strategy": strategy,
                    "atr_multiplier": atr, "regime": regime, "regime_rule": REGIME_RULE,
                    "executed_entries": int(len(part)), "closed_trades": int(len(closed)),
                    "winning_trades": int(closed.is_win.sum()), "losing_trades": int(closed.is_loss.sum()),
                    "win_rate_pct": 100.0 * float(closed.is_win.mean()) if len(closed) else 0.0,
                    "realized_pnl_inr": float(closed.realized_net_pnl.sum()),
                    "ending_unrealized_pnl_inr": float(part.unrealized_pnl.sum()),
                    "expectancy_inr": float(closed.realized_net_pnl.mean()) if len(closed) else np.nan,
                    "profit_factor": wins / losses if losses else (float("inf") if wins else np.nan),
                    "average_trade_return_pct": float(returns.mean()) if len(returns.dropna()) else np.nan,
                    "median_trade_return_pct": float(returns.median()) if len(returns.dropna()) else np.nan,
                })
    return rows


def _excluded_scenario(scope: str, strategy: str, atr: float, k: int,
                       excluded: list[str], baseline_trades: pd.DataFrame,
                       baseline_equity: pd.DataFrame, signals: pd.DataFrame,
                       prepared: dict, raw_rows: dict, calendar: list[pd.Timestamp],
                       period: EvaluationPeriod | None,
                       exclusions, warnings) -> dict:
    filtered = signals.loc[~signals.symbol.astype(str).isin(excluded)].copy()
    if period is not None:
        filtered = signals_in_period(filtered, period)
    candidate_symbols = set(filtered.symbol.astype(str)) if not filtered.empty else set()
    candidate_prepared = {s: frame for s, frame in prepared.items() if s in candidate_symbols}
    candidate_raw = {s: rows for s, rows in raw_rows.items() if s in candidate_symbols}
    if period is None:
        rerun_trades, rerun_equity = simulate_portfolio(
            strategy, filtered, candidate_prepared, candidate_raw, calendar, atr, DEFAULT_CONFIG,
            exclusions, warnings,
        )
    else:
        _, rerun_trades, rerun_equity = simulate_period(
            strategy, filtered, candidate_prepared, candidate_raw, calendar, period, atr,
            DEFAULT_CONFIG, exclusions, warnings,
        )
    executed = rerun_trades.loc[rerun_trades.status.isin(["CLOSED", "OPEN_AT_END", "OPEN"])].copy()
    unexpected = sorted(set(executed.symbol.astype(str)) & set(excluded)) if not executed.empty else []
    if unexpected:
        raise AssertionError(f"Excluded symbols entered rerun {scope}/{strategy}/{atr}: {unexpected}")
    if repr(DEFAULT_CONFIG) != _DEFAULT_CONFIG_SIGNATURE or DEFAULT_CONFIG.atr_multipliers != (1.5, 2.0, 2.5):
        raise AssertionError("Exclusion rerun must use unchanged default backtest configuration")
    base = run_metrics(baseline_trades, baseline_equity)
    rerun = run_metrics(rerun_trades, rerun_equity)
    return {
        "row_type": "EXCLUSION_RERUN", "scope": scope, "strategy": strategy,
        "atr_multiplier": atr, "excluded_top_k": k, "excluded_symbols": ";".join(excluded),
        "excluded_symbol_count": len(excluded), "verified_excluded_symbols_never_entered": not unexpected,
        "unexpected_entered_symbols": ";".join(unexpected),
        "configuration_preserved": True,
        "risk_per_trade_pct": 100.0 * DEFAULT_CONFIG.risk_per_trade,
        "maximum_simultaneous_positions": DEFAULT_CONFIG.max_simultaneous_positions,
        "cash_reserve_pct": 100.0 * DEFAULT_CONFIG.cash_reserve_fraction,
        "maximum_holding_sessions": DEFAULT_CONFIG.max_holding_sessions,
        "slippage_bps_per_side": DEFAULT_CONFIG.slippage_bps_per_side,
        "cost_schedule": "DEFAULT_CONFIG illustrative uniform historical proxy",
        "starting_capital_inr": base["starting_capital_inr"],
        "baseline_executed_entries": base["executed_entries"],
        "rerun_executed_entries": rerun["executed_entries"],
        "baseline_closed_trades": base["closed_trades"], "rerun_closed_trades": rerun["closed_trades"],
        "baseline_net_profit_inr": base["net_profit_inr"], "rerun_net_profit_inr": rerun["net_profit_inr"],
        "baseline_return_pct": base["net_return_pct"], "rerun_return_pct": rerun["net_return_pct"],
        "baseline_max_drawdown_pct": base["max_drawdown_pct"],
        "rerun_max_drawdown_pct": rerun["max_drawdown_pct"],
        "baseline_transaction_costs_inr": base["transaction_costs_inr"],
        "rerun_transaction_costs_inr": rerun["transaction_costs_inr"],
        "baseline_slippage_costs_inr": base["slippage_costs_inr"],
        "rerun_slippage_costs_inr": rerun["slippage_costs_inr"],
        "subtraction_only_profit_inr": base["net_profit_inr"] -
            float(stock_contributions(baseline_trades).loc[
                stock_contributions(baseline_trades).symbol.isin(excluded), "stock_pnl_inr"].sum()),
        "rerun_profit_change_inr": rerun["net_profit_inr"] - base["net_profit_inr"],
    }


def _append_stock_rerun_rows(stock_rows: list[dict], scenario: dict):
    stock_rows.append({
        "row_type": "EXCLUSION_RERUN", "scope": scenario["scope"],
        "strategy": scenario["strategy"], "atr_multiplier": scenario["atr_multiplier"],
        "basis": f"FULL_PORTFOLIO_RERUN_EX_TOP{scenario['excluded_top_k']}",
        "symbol": "", "industry": "", "rank": np.nan,
        "stock_pnl_inr": scenario["rerun_net_profit_inr"],
        "realized_pnl_inr": np.nan, "ending_unrealized_pnl_inr": np.nan,
        "contribution_pct_net_profit": scenario["rerun_return_pct"],
        "net_profit_denominator_status": _net_profit_status(
            scenario["rerun_net_profit_inr"], scenario["starting_capital_inr"]),
        "closed_trades": scenario["rerun_closed_trades"], "open_positions": np.nan,
        "top5_contributor": False, "top10_contributor": False,
        **{k: v for k, v in scenario.items() if k not in {"row_type", "scope", "strategy", "atr_multiplier"}},
    })


def _risk_row(scope: str, strategy: str, atr: float, metrics: dict,
              session_count: int) -> dict:
    return {
        "scope": scope, "strategy": strategy, "atr_multiplier": atr,
        "sessions": int(session_count), "closed_trades": metrics["closed_trades"],
        "trades_per_252_sessions": 252.0 * metrics["closed_trades"] / session_count if session_count else np.nan,
        "win_rate_pct": metrics["win_rate_pct"], "expectancy_inr": metrics["expectancy_inr"],
        "profit_factor": metrics["profit_factor"], "max_drawdown_pct": metrics["max_drawdown_pct"],
        "average_trade_return_pct": metrics["average_trade_return_pct"],
        "median_trade_return_pct": metrics["median_trade_return_pct"],
        "net_return_pct": metrics["net_return_pct"],
    }


def _add_stock_denominator_status(stocks: pd.DataFrame) -> pd.DataFrame:
    result = stocks.copy()
    if "net_profit_denominator_status" not in result:
        result["net_profit_denominator_status"] = pd.NA
    for (scope, strategy, atr), idx in result.loc[
            result.row_type.eq("STOCK_CONTRIBUTION")].groupby(
                ["scope", "strategy", "atr_multiplier"]).groups.items():
        group = result.loc[idx]
        net = float(pd.to_numeric(group.stock_pnl_inr, errors="coerce").fillna(0).sum())
        result.loc[idx, "net_profit_denominator_status"] = _net_profit_status(net, STARTING_CAPITAL)
    annual = result.loc[result.row_type.eq("CALENDAR_YEAR_REALIZED_STOCK")]
    annual_keys = ["scope", "strategy", "atr_multiplier", "year"]
    if not annual.empty and all(key in annual.columns for key in annual_keys):
        for (scope, strategy, atr, year), idx in annual.groupby(annual_keys).groups.items():
            group = result.loc[idx]
            total = float(pd.to_numeric(group.realized_pnl_inr, errors="coerce").fillna(0).sum())
            result.loc[idx, "net_profit_denominator_status"] = _net_profit_status(total, STARTING_CAPITAL)
    rerun = result.row_type.eq("EXCLUSION_RERUN")
    config_fields = {
        "risk_per_trade_pct": 100.0 * DEFAULT_CONFIG.risk_per_trade,
        "maximum_simultaneous_positions": DEFAULT_CONFIG.max_simultaneous_positions,
        "cash_reserve_pct": 100.0 * DEFAULT_CONFIG.cash_reserve_fraction,
        "maximum_holding_sessions": DEFAULT_CONFIG.max_holding_sessions,
        "slippage_bps_per_side": DEFAULT_CONFIG.slippage_bps_per_side,
        "cost_schedule": "DEFAULT_CONFIG illustrative uniform historical proxy",
    }
    for field, value in config_fields.items():
        if field not in result:
            result[field] = pd.NA
        result.loc[rerun, field] = value
    for idx in result.index[rerun]:
        value = result.at[idx, "rerun_net_profit_inr"] if "rerun_net_profit_inr" in result else result.at[idx, "stock_pnl_inr"]
        result.at[idx, "net_profit_denominator_status"] = _net_profit_status(float(value), STARTING_CAPITAL)
    return result


def _risk_summary_from_reports(report_dir: Path, processed_dir: Path) -> pd.DataFrame:
    calendar = pd.read_csv(Path(processed_dir) / "nse_trading_calendar.csv")
    calendar["Date"] = pd.to_datetime(calendar.Date, errors="coerce").dt.normalize()
    all_sessions = int(calendar.Date.notna().sum())
    rows = []
    comparison = pd.read_csv(report_dir / "strategy_comparison.csv")
    for item in comparison.itertuples(index=False):
        rows.append({
            "scope": "FULL_PERIOD", "strategy": item.strategy,
            "atr_multiplier": item.atr_multiplier, "sessions": all_sessions,
            "closed_trades": item.total_trades,
            "trades_per_252_sessions": 252.0 * item.total_trades / all_sessions,
            "win_rate_pct": item.win_rate_pct,
            "expectancy_inr": item.average_profit_loss_per_trade,
            "profit_factor": item.profit_factor,
            "max_drawdown_pct": item.max_drawdown_pct,
            "net_return_pct": item.return_pct,
        })
    walk = pd.read_csv(report_dir / "walk_forward_results.csv")
    periods = walk.loc[walk.row_type.eq("PERIOD")]
    for item in periods.itertuples(index=False):
        start, end = pd.Timestamp(item.period_start), pd.Timestamp(item.period_end)
        sessions = int(calendar.Date.between(start, end).sum())
        scope = {"development": "DEVELOPMENT", "validation": "VALIDATION",
                 "retrospective_holdout": "RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED"}[item.period]
        rows.append({
            "scope": scope, "strategy": item.strategy, "atr_multiplier": item.atr_multiplier,
            "sessions": sessions, "closed_trades": item.closed_trades,
            "trades_per_252_sessions": 252.0 * item.closed_trades / sessions if sessions else np.nan,
            "win_rate_pct": item.win_rate_pct, "expectancy_inr": item.expectancy_inr,
            "profit_factor": item.profit_factor, "max_drawdown_pct": item.max_drawdown_pct,
            "net_return_pct": item.net_return_pct,
        })
    return pd.DataFrame(rows)


def refresh_phase34_summary(report_dir=REPORT_DIR, processed_dir=PROCESSED_DIR,
                            universe_file=UNIVERSE_FILE) -> dict:
    """Refresh display-only stock denominator flags and Markdown from saved outputs."""
    report_dir = Path(report_dir)
    stocks = _add_stock_denominator_status(pd.read_csv(report_dir / "stock_concentration.csv"))
    stocks.to_csv(report_dir / "stock_concentration.csv", index=False)
    sectors = pd.read_csv(report_dir / "sector_attribution.csv")
    regimes = pd.read_csv(report_dir / "market_regime_analysis.csv")
    reruns = stocks.loc[stocks.row_type.eq("EXCLUSION_RERUN")]
    mapping, statuses = industry_map(pd.read_csv(universe_file))
    index = load_normalized_history(Path(processed_dir) / "NIFTY50.csv",
                                   completed_through=pd.to_datetime(
                                       pd.read_csv(Path(processed_dir) / "NIFTY50.csv").Date).max())
    cutoff = pd.to_datetime(index.Date).max()
    risk = _risk_summary_from_reports(report_dir, Path(processed_dir))
    report = _format_summary(sectors, stocks, regimes, reruns, mapping, statuses,
                             cutoff, risk)
    (report_dir / "robustness_phase_3_4.md").write_text(report, encoding="utf-8")
    return audit_phase34_outputs(report_dir)


def audit_phase34_outputs(report_dir=REPORT_DIR) -> dict:
    """Reconcile generated industry, stock, exposure, and rerun outputs."""
    report_dir = Path(report_dir)
    sectors = pd.read_csv(report_dir / "sector_attribution.csv")
    stocks = pd.read_csv(report_dir / "stock_concentration.csv")
    regimes = pd.read_csv(report_dir / "market_regime_analysis.csv")
    reruns = stocks.loc[stocks.row_type.eq("EXCLUSION_RERUN")]
    sector_summary = sectors.loc[sectors.row_type.eq("CONCENTRATION_SUMMARY")]
    industries = sectors.loc[sectors.row_type.eq("INDUSTRY")]
    stock_contrib = stocks.loc[stocks.row_type.eq("STOCK_CONTRIBUTION")]
    daily = regimes.loc[regimes.row_type.eq("DAILY_HOLDING_REGIME")]
    entry = regimes.loc[regimes.row_type.eq("ENTRY_DATE_REGIME")]
    if len(sector_summary) != 24:
        raise AssertionError(f"Expected 24 industry scope/config summaries, found {len(sector_summary)}")
    if len(reruns) != 48 or not reruns.verified_excluded_symbols_never_entered.astype(bool).all():
        raise AssertionError("Expected 48 passing full-portfolio top-five/top-ten exclusion reruns")
    if not reruns.configuration_preserved.astype(bool).all() or not np.allclose(
            pd.to_numeric(reruns.starting_capital_inr), STARTING_CAPITAL):
        raise AssertionError("Exclusion reruns changed default capital or configuration")
    config_expectations = {
        "risk_per_trade_pct": 100.0 * DEFAULT_CONFIG.risk_per_trade,
        "maximum_simultaneous_positions": DEFAULT_CONFIG.max_simultaneous_positions,
        "cash_reserve_pct": 100.0 * DEFAULT_CONFIG.cash_reserve_fraction,
        "maximum_holding_sessions": DEFAULT_CONFIG.max_holding_sessions,
        "slippage_bps_per_side": DEFAULT_CONFIG.slippage_bps_per_side,
    }
    for field, value in config_expectations.items():
        if field not in reruns or not np.allclose(pd.to_numeric(reruns[field]), value):
            raise AssertionError(f"Exclusion reruns do not preserve {field}")
    for row in sector_summary.itertuples(index=False):
        key = (row.scope, row.strategy, float(row.atr_multiplier))
        sec = industries.loc[(industries.scope == key[0]) & (industries.strategy == key[1]) &
                             (industries.atr_multiplier == key[2])]
        stk = stock_contrib.loc[(stock_contrib.scope == key[0]) & (stock_contrib.strategy == key[1]) &
                                (stock_contrib.atr_multiplier == key[2])]
        day = daily.loc[(daily.scope == key[0]) & (daily.strategy == key[1]) &
                        (daily.atr_multiplier == key[2])]
        if abs(float(sec.industry_total_pnl_inr.sum()) - float(row.net_portfolio_profit_inr)) > 0.03:
            raise AssertionError(f"Industry P&L does not reconcile for {key}")
        if abs(float(stk.stock_pnl_inr.sum()) - float(row.net_portfolio_profit_inr)) > 0.03:
            raise AssertionError(f"Stock P&L does not reconcile for {key}")
        if abs(float(day.daily_marked_pnl_change_inr.sum()) - float(row.net_portfolio_profit_inr)) > 0.03:
            raise AssertionError(f"Daily regime P&L does not reconcile for {key}")
        positive_sum = float(sec.industry_total_pnl_inr.clip(lower=0).sum())
        max_industry = float(sec.industry_total_pnl_inr.max()) if len(sec) else 0.0
        expected_share = 100.0 * max(0.0, max_industry) / positive_sum if positive_sum else np.nan
        expected_net_pct = 100.0 * max_industry / float(row.net_portfolio_profit_inr) if abs(row.net_portfolio_profit_inr) > 1e-8 else np.nan
        for field, expected in (("largest_industry_share_total_positive_industry_pnl_pct", expected_share),
                                ("largest_industry_contribution_pct_net_profit", expected_net_pct)):
            actual = float(getattr(row, field)) if pd.notna(getattr(row, field)) else np.nan
            if pd.isna(expected) != pd.isna(actual) or (pd.notna(expected) and abs(actual - expected) > 1e-8):
                raise AssertionError(f"Industry concentration denominator mismatch for {key}/{field}")
    if len(entry) and entry.executed_entries.isna().any():
        raise AssertionError("Entry-date regime rows have missing executed-entry counts")
    walk = pd.read_csv(report_dir / "walk_forward_results.csv")
    comparison = pd.read_csv(report_dir / "strategy_comparison.csv")
    for row in sector_summary.itertuples(index=False):
        key = (row.scope, row.strategy, float(row.atr_multiplier))
        entry_rows = entry.loc[(entry.scope == key[0]) & (entry.strategy == key[1]) &
                               (entry.atr_multiplier == key[2])]
        if key[0] == "FULL_PERIOD":
            tag = f"{key[2]:g}".replace(".", "_")
            trades = pd.read_csv(report_dir / f"{key[1].lower()}_atr_{tag}_trades.csv")
            executed_count = int(trades.status.isin(["CLOSED", "OPEN_AT_END"]).sum())
            closed_count = int(trades.status.eq("CLOSED").sum())
            reference = comparison.loc[comparison.strategy.eq(key[1]) &
                                      comparison.atr_multiplier.eq(key[2])].iloc[0]
            reference_return = float(reference.return_pct)
            reference_dd = float(reference.max_drawdown_pct)
        else:
            period_name = {"DEVELOPMENT": "development", "VALIDATION": "validation",
                           "RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED": "retrospective_holdout"}[key[0]]
            reference = walk.loc[walk.row_type.eq("PERIOD") & walk.period.eq(period_name) &
                                 walk.strategy.eq(key[1]) & walk.atr_multiplier.eq(key[2])].iloc[0]
            executed_count = int(reference.trades)
            closed_count = int(reference.closed_trades)
            reference_return = float(reference.net_return_pct)
            reference_dd = float(reference.max_drawdown_pct)
        if int(entry_rows.executed_entries.sum()) != executed_count:
            raise AssertionError(f"Entry-date regime count mismatch for {key}")
        matches = reruns.loc[reruns.scope.eq(key[0]) & reruns.strategy.eq(key[1]) &
                             reruns.atr_multiplier.eq(key[2])]
        if len(matches) != 2:
            raise AssertionError(f"Expected two top-K reruns for {key}")
        for rerun in matches.itertuples(index=False):
            if (int(rerun.baseline_executed_entries) != executed_count or
                    int(rerun.baseline_closed_trades) != closed_count or
                    abs(float(rerun.baseline_return_pct) - reference_return) > 0.011 or
                    abs(float(rerun.baseline_max_drawdown_pct) - reference_dd) > 0.011):
                raise AssertionError(f"Rerun baseline fields do not match source reports for {key}")
    return {"industry_scope_summaries": len(sector_summary),
            "stock_contribution_rows": len(stock_contrib),
            "daily_regime_rows": len(daily), "entry_regime_rows": len(entry),
            "validated_exclusion_reruns": len(reruns),
            "unmapped_industry_scope_rows": int(industries.industry.eq("UNAVAILABLE_OR_AMBIGUOUS").sum())}


def run_phase34(processed_dir=PROCESSED_DIR, report_dir=REPORT_DIR,
                universe_file=UNIVERSE_FILE, progress=print) -> dict[str, pd.DataFrame]:
    """Generate Phase 3.4 attribution reports without writing baseline outputs."""
    report_dir = Path(report_dir)
    progress("Phase 3.4: verifying saved signals and loading normalized execution histories...")
    calendar, prepared, raw_rows, signal_parts, exclusions, warnings, cutoff, nifty = _load_replay_inputs(
        processed_dir, report_dir, universe_file)
    progress(f"Phase 3.4: loaded {len(calendar)} sessions and {len(prepared)} signal-bearing symbols through {cutoff.date()}.")
    universe = pd.read_csv(universe_file)
    mappings, classification_status = industry_map(universe)
    regimes = classify_market_regime(nifty)
    signals_by_strategy = signal_parts

    sector_rows: list[dict] = []
    stock_rows: list[dict] = []
    regime_rows: list[dict] = []
    rerun_rows: list[dict] = []
    risk_rows: list[dict] = []
    repetition: dict[str, dict] = {}
    period_lookup = {p.name: EvaluationPeriod(p.name, p.start, min(p.end, max(calendar)), p.label)
                     for p in PERIODS}
    prior_walk = pd.read_csv(report_dir / "walk_forward_results.csv")
    for strategy in ("BREAKOUT", "PULLBACK"):
        signals = signals_by_strategy[strategy]
        for atr in DEFAULT_CONFIG.atr_multipliers:
            progress(f"Phase 3.4: {strategy} ATR {atr:g}x full-period and walk-forward analysis...")
            full_symbols = set(signals.symbol.astype(str)) if not signals.empty else set()
            strategy_prepared = {s: frame for s, frame in prepared.items() if s in full_symbols}
            strategy_raw = {s: rows for s, rows in raw_rows.items() if s in full_symbols}
            tag = f"{atr:g}".replace(".", "_")
            base_stem = f"{strategy.lower()}_atr_{tag}"
            base_trades = pd.read_csv(report_dir / f"{base_stem}_trades.csv")
            base_equity = pd.read_csv(report_dir / f"{base_stem}_equity.csv")
            base_metrics = run_metrics(base_trades, base_equity)
            scope = "FULL_PERIOD"
            risk_rows.append(_risk_row(scope, strategy, atr, base_metrics, len(calendar)))
            sector_rows.extend(_sector_rows(scope, strategy, atr, base_trades, base_equity,
                                            mappings, classification_status, STARTING_CAPITAL))
            stock_rows.extend(_stock_rows(scope, strategy, atr, base_trades,
                                          base_metrics["net_profit_inr"], mappings))
            stock_rows.extend(_calendar_year_stock_rows(scope, strategy, atr, base_trades, mappings))
            regime_rows.extend(_regime_rows(scope, strategy, atr, base_trades, base_equity, regimes))
            full_stock = stock_contributions(base_trades)
            for k in (5, 10):
                removed = full_stock.head(k).symbol.astype(str).tolist()
                scenario = _excluded_scenario(
                    scope, strategy, atr, k, removed, base_trades, base_equity, signals,
                    prepared, raw_rows, calendar, None, exclusions[strategy], warnings[strategy],
                )
                rerun_rows.append(scenario)
                _append_stock_rerun_rows(stock_rows, scenario)
            ranked = full_stock
            for item in ranked.head(10).itertuples(index=False):
                entry = repetition.setdefault(str(item.symbol), {"top5_scope_appearances": 0,
                                                                 "top10_scope_appearances": 0,
                                                                 "full_period_appearances": 0,
                                                                 "walk_forward_appearances": 0})
                entry["top10_scope_appearances"] += 1
                if int(ranked.index[ranked.symbol.eq(item.symbol)][0]) < 5:
                    entry["top5_scope_appearances"] += 1
                entry["full_period_appearances"] += 1

            for p_name, period in period_lookup.items():
                period_signals = signals_in_period(signals, period)
                period_symbols = set(period_signals.symbol.astype(str)) if not period_signals.empty else set()
                period_prepared = {s: frame for s, frame in strategy_prepared.items() if s in period_symbols}
                period_raw = {s: rows for s, rows in strategy_raw.items() if s in period_symbols}
                selected, period_trades, period_equity = simulate_period(
                    strategy, period_signals, period_prepared, period_raw, calendar, period, atr,
                    DEFAULT_CONFIG, exclusions[strategy], warnings[strategy],
                )
                period_name = {"development": "DEVELOPMENT", "validation": "VALIDATION",
                               "retrospective_holdout": "RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED"}[p_name]
                summary_rows = _period_rows(period, strategy, atr, selected, period_trades,
                                            period_equity, DEFAULT_CONFIG,
                                            [d for d in calendar if period.start <= d <= period.end])
                period_metrics_row = next(row for row in summary_rows if row["row_type"] == "PERIOD")
                expected_rows = prior_walk.loc[
                    prior_walk.row_type.eq("PERIOD") & prior_walk.period.eq(p_name) &
                    prior_walk.strategy.eq(strategy) & prior_walk.atr_multiplier.eq(atr)]
                if len(expected_rows) != 1:
                    raise AssertionError(f"Expected one existing walk-forward row for {p_name}/{strategy}/{atr}")
                expected = expected_rows.iloc[0]
                for column, calc_column in (("net_profit_inr", "net_profit_inr"),
                                            ("closed_trades", "closed_trades"),
                                            ("max_drawdown_pct", "max_drawdown_pct")):
                    if abs(float(period_metrics_row[calc_column]) - float(expected[column])) > (0.02 if "profit" in column else 1e-8):
                        raise AssertionError(f"Walk-forward replay mismatch {p_name}/{strategy}/{atr}/{column}")
                pmetrics = run_metrics(period_trades, period_equity)
                period_calendar = [d for d in calendar if period.start <= d <= period.end]
                risk_rows.append(_risk_row(period_name, strategy, atr, pmetrics,
                                           len(period_calendar)))
                sector_rows.extend(_sector_rows(period_name, strategy, atr, period_trades,
                                                period_equity, mappings, classification_status,
                                                STARTING_CAPITAL))
                stock_rows.extend(_stock_rows(period_name, strategy, atr, period_trades,
                                              pmetrics["net_profit_inr"], mappings))
                stock_rows.extend(_calendar_year_stock_rows(period_name, strategy, atr,
                                                            period_trades, mappings))
                regime_rows.extend(_regime_rows(period_name, strategy, atr, period_trades,
                                                period_equity, regimes))
                period_stocks = stock_contributions(period_trades)
                for item in period_stocks.head(10).itertuples(index=False):
                    entry = repetition.setdefault(str(item.symbol), {"top5_scope_appearances": 0,
                                                                     "top10_scope_appearances": 0,
                                                                     "full_period_appearances": 0,
                                                                     "walk_forward_appearances": 0})
                    entry["top10_scope_appearances"] += 1
                    if int(period_stocks.index[period_stocks.symbol.eq(item.symbol)][0]) < 5:
                        entry["top5_scope_appearances"] += 1
                    entry["walk_forward_appearances"] += 1
                for k in (5, 10):
                    removed = period_stocks.head(k).symbol.astype(str).tolist()
                    scenario = _excluded_scenario(
                        period_name, strategy, atr, k, removed, period_trades, period_equity,
                        period_signals, period_prepared, period_raw, calendar, period,
                        exclusions[strategy], warnings[strategy],
                    )
                    rerun_rows.append(scenario)
                    _append_stock_rerun_rows(stock_rows, scenario)

    repeat_rows = []
    for symbol, values in repetition.items():
        repeat_rows.append({"row_type": "REPEATED_TOP_CONTRIBUTOR", "scope": "ALL_BASELINE_SCOPES",
                            "symbol": symbol, **values})
    stock_rows.extend(repeat_rows)
    sector_frame = pd.DataFrame(sector_rows)
    stock_frame = pd.DataFrame(stock_rows)
    regime_frame = pd.DataFrame(regime_rows)
    report_dir.mkdir(parents=True, exist_ok=True)
    sector_frame.to_csv(report_dir / "sector_attribution.csv", index=False)
    stock_frame.to_csv(report_dir / "stock_concentration.csv", index=False)
    regime_frame.to_csv(report_dir / "market_regime_analysis.csv", index=False)
    rerun_frame = pd.DataFrame(rerun_rows)
    summary = _format_summary(sector_frame, stock_frame, regime_frame, rerun_frame,
                              mappings, classification_status, cutoff,
                              pd.DataFrame(risk_rows))
    (report_dir / "robustness_phase_3_4.md").write_text(summary, encoding="utf-8")
    audit = audit_phase34_outputs(report_dir)
    progress(f"Phase 3.4 audit passed: {audit}")
    return {"sector": sector_frame, "stock": stock_frame, "regime": regime_frame,
            "reruns": rerun_frame}


def _format_summary(sectors, stocks, regimes, reruns, mappings, statuses, cutoff,
                    risk_summary) -> str:
    lines = [
        "# Phase 3.4 - Robustness and concentration analysis", "",
        "**Scope:** six unchanged baseline strategy/ATR configurations, current normalized universe, and three independent Phase 3.3 periods. The 2025-2026 retrospective holdout was previously inspected; it is not untouched out-of-sample evidence.",
        "", "## Data and classification limits", "",
        f"Industry labels use `{INDUSTRY_SOURCE}`. The repository snapshot contains {len(mappings)} mapped universe symbols and {len(set(mappings.values()))} distinct industry labels; its effective date is not recorded. Labels are held fixed over the analysis and must not be interpreted as point-in-time historical sectors. The category taxonomy is documented by [NSE Industry Classification](https://betanseapi.nseindia.com/static/products-services/industry-classification) and the [NSE Nifty 500 index page](https://betanseapi.nseindia.com/static/products-services/indices-nifty500-index). Unmatched or conflicting symbols are reported as unavailable/ambiguous.",
        "", "No dated historical constituent membership or delisted-security series exists in the inspected repository. Point-in-time Nifty 500 membership cannot be reconstructed; no historical constituents were inferred. A feasible future sensitivity is a coverage-stable subset rerun (exclude symbols whose usable history begins after the chosen start date), clearly described as a data-coverage sensitivity that still does not correct survivorship bias. Historical membership would require dated constituent files from NSE Indices or a vendor.",
        "", "## Industry concentration", "",
        "The sector CSV reports realized and ending unrealized P&L separately by industry and by full-period/walk-forward scope. The largest industry's share of positive industry P&L is its P&L divided by the sum of all positive industry P&L. The largest industry's contribution divided by net portfolio profit is a separate ratio; it is flagged as unstable when net profit is below 1% of initial capital, and as a negative denominator when net portfolio profit is negative. A small or negative net denominator can make that ratio very large, negative, or economically misleading.",
        "", "| Scope | Strategy | ATR | Largest industry | Share of positive industry P&L | Largest industry / net profit | Net denominator status |", "|---|---|---:|---|---:|---:|---|",
    ]
    summaries = sectors.loc[sectors.row_type.eq("CONCENTRATION_SUMMARY")]
    industries = sectors.loc[sectors.row_type.eq("INDUSTRY")]
    for row in summaries.itertuples(index=False):
        pct_pos = row.largest_industry_share_total_positive_industry_pnl_pct
        pct_net = row.largest_industry_contribution_pct_net_profit
        lines.append(f"| {row.scope} | {row.strategy} | {row.atr_multiplier:g}x | {row.largest_industry} | "
                     f"{pct_pos:.1f}% | {pct_net:.1f}% | {row.net_profit_denominator_status} |"
                     if pd.notna(pct_pos) and pd.notna(pct_net) else
                     f"| {row.scope} | {row.strategy} | {row.atr_multiplier:g}x | {row.largest_industry} | "
                     f"{pct_pos if pd.notna(pct_pos) else 'n/a'} | {pct_net if pd.notna(pct_net) else 'n/a'} | {row.net_profit_denominator_status} |")
    if not industries.empty:
        unknown = industries.loc[industries.industry.eq("UNAVAILABLE_OR_AMBIGUOUS"),
                                 ["scope", "strategy", "atr_multiplier", "traded_symbols"]]
        lines += ["", f"Industry attribution contains {int(unknown.traded_symbols.sum()) if not unknown.empty else 0} unmatched/ambiguous stock-scope observations (details in CSV)."]
    lines += ["", "## Stock concentration and exclusion reruns", "",
              "`stock_concentration.csv` contains full-period and walk-forward ranked contributors, calendar-year realized-only rankings, full portfolio exclusion reruns, and repeated top-contributor counts. Calendar-year rows rank realized P&L by exit year; they do not represent annual marked-equity contribution. Reruns remove all signals for the selected baseline top five or top ten symbols, then resimulate with the unchanged defaults: INR 10,00,000 starting cash, 1% equity risk, 10 positions maximum, 10% cash reserve, 80-session maximum holding, current default cost schedule and 5 bps per-side slippage. Ranking, sizing and all entry/exit rules use the existing simulator. Excluded symbols are checked against every executed position. Baseline rows remain read-only.",
              "", "| Scope | Strategy | ATR | Excluded top K | Baseline entries / closed | Rerun entries / closed | Baseline return | Rerun return | Baseline / rerun max DD | Excluded symbol check |", "|---|---|---:|---:|---:|---:|---:|---:|---:|---|"]
    for row in reruns.itertuples(index=False):
        lines.append(f"| {row.scope} | {row.strategy} | {row.atr_multiplier:g}x | {row.excluded_top_k} | "
                     f"{row.baseline_executed_entries} / {row.baseline_closed_trades} | {row.rerun_executed_entries} / {row.rerun_closed_trades} | "
                     f"{row.baseline_return_pct:.2f}% | {row.rerun_return_pct:.2f}% | "
                     f"{row.baseline_max_drawdown_pct:.2f}% / {row.rerun_max_drawdown_pct:.2f}% | "
                     f"{'PASS' if row.verified_excluded_symbols_never_entered else 'FAIL'} |")
    lines += ["", "Subtraction-only profit estimates and full-portfolio rerun results are different measures. The subtraction field is included in the CSV for each exclusion scenario; reruns can change candidate ranking, cash, position capacity, subsequent entries and compounding. These contributor exclusions are retrospective diagnostics, not out-of-sample tests.",
              "", "Repeated symbols are ranked by appearances in the top five and top ten across the full-period baseline and three period-reset baselines; see `REPEATED_TOP_CONTRIBUTOR` rows in the CSV.",
              "", "## Market regimes and exposure", "",
              f"Regime rule (fixed before inspecting results): {REGIME_RULE}",
              "", "Daily holding-regime rows classify the Nifty 50 at the same session close and report the daily marked-equity change, average invested market value and percentage of sessions with open positions. Entry-date regime rows classify each position using the latest valid Nifty close before its entry Open, then report closed-trade statistics by entry cohort. These two views answer different questions and are not combined. Early sessions without 220 valid Nifty closes are unclassified. Since both strategies also apply a short-term bullish Nifty signal filter, bearish/sideways signal or entry cohorts may be small or empty; sample counts are essential.",
              "", "| Scope | Strategy | ATR | Regime | Sessions | Daily marked P&L | Avg invested capital | Sessions with open positions |", "|---|---|---:|---|---:|---:|---:|---:|"]
    holding = regimes.loc[regimes.row_type.eq("DAILY_HOLDING_REGIME")]
    for row in holding.itertuples(index=False):
        lines.append(f"| {row.scope} | {row.strategy} | {row.atr_multiplier:g}x | {row.regime} | {row.sessions} | "
                     f"INR {row.daily_marked_pnl_change_inr:,.0f} | INR {row.average_invested_capital_inr:,.0f} | "
                     f"{row.sessions_with_open_positions_pct:.1f}% |")
    lines += ["", "Entry-cohort closed-trade counts, win rate, expectancy, profit factor, average/median trade return, realized P&L and open unrealized P&L are in `market_regime_analysis.csv` under `ENTRY_DATE_REGIME` rows.",
              "", "## Risk, weak periods and exceptional winners", "",
              "Trade frequency is closed trades per 252 actual NSE sessions. These are baseline results, not optimized comparisons.",
              "", "| Scope | Strategy | ATR | Closed trades | Trades / 252 sessions | Win rate | Expectancy | Profit factor | Max drawdown | Net return |", "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for row in risk_summary.itertuples(index=False):
        pf = "infinite" if np.isinf(row.profit_factor) else f"{row.profit_factor:.2f}"
        lines.append(f"| {row.scope} | {row.strategy} | {row.atr_multiplier:g}x | {row.closed_trades} | "
                     f"{row.trades_per_252_sessions:.1f} | {row.win_rate_pct:.1f}% | INR {row.expectancy_inr:,.0f} | "
                     f"{pf} | {row.max_drawdown_pct:.2f}% | {row.net_return_pct:.2f}% |")
    lines += ["", "### Weakest industry by scope", "",
              "The row below is the lowest total industry P&L in each baseline scope/configuration; it is a descriptive tail check and should be read with closed-trade count and win rate.",
              "", "| Scope | Strategy | ATR | Lowest industry | Industry P&L | Closed trades | Win rate | Expectancy |", "|---|---|---:|---|---:|---:|---:|---:|"]
    worst = (industries.sort_values("industry_total_pnl_inr")
             .groupby(["scope", "strategy", "atr_multiplier"], as_index=False).first())
    for row in worst.itertuples(index=False):
        win = f"{row.win_rate_pct:.1f}%" if pd.notna(row.win_rate_pct) else "n/a"
        exp = f"INR {row.expectancy_inr:,.0f}" if pd.notna(row.expectancy_inr) else "n/a"
        lines.append(f"| {row.scope} | {row.strategy} | {row.atr_multiplier:g}x | {row.industry} | "
                     f"INR {row.industry_total_pnl_inr:,.0f} | {row.closed_trades} | {win} | {exp} |")
    lines += ["", "### Largest single-stock contributors", "",
              "Stock P&L shares divide by net portfolio profit. A small or negative denominator makes the percentage unstable or counterintuitive; use the status and absolute INR P&L in those cases.",
              "", "| Scope | Strategy | ATR | Largest contributor | P&L | Share of net portfolio profit | Denominator status |", "|---|---|---:|---|---:|---:|---|"]
    top_one = stocks.loc[stocks.row_type.eq("STOCK_CONTRIBUTION")]
    for (scope_name, strategy_name, atr_value), group in top_one.groupby(["scope", "strategy", "atr_multiplier"]):
        row = group.sort_values(["rank", "symbol"]).iloc[0]
        share = f"{row.contribution_pct_net_profit:.1f}%" if pd.notna(row.contribution_pct_net_profit) else "n/a"
        lines.append(f"| {scope_name} | {strategy_name} | {atr_value:g}x | {row.symbol} | "
                     f"INR {row.stock_pnl_inr:,.0f} | {share} | {row.net_profit_denominator_status} |")
    repeated = (stocks.loc[stocks.row_type.eq("REPEATED_TOP_CONTRIBUTOR")]
                .sort_values(["top5_scope_appearances", "top10_scope_appearances", "symbol"],
                             ascending=[False, False, True]).head(12))
    lines += ["", "Repeated top-ten contributors (ranked by top-five appearances, then top-ten appearances): " +
              (", ".join(f"{row.symbol} (top 5: {int(row.top5_scope_appearances)}, top 10: {int(row.top10_scope_appearances)})"
                         for row in repeated.itertuples(index=False)) if not repeated.empty else "none"),
              "", "Top-five/top-ten reruns are selection-biased because excluded names are selected from the same period being evaluated. Annual contributor rankings are based on realized P&L by exit year only; they are not annual marked-equity attribution.",
              "", "## Limitations", "",
              "The classification snapshot is undated, applied consistently as a static industry map, and may not reflect historical business classifications. Survivorship bias remains because only the current Nifty 500 universe is available. Corporate-action adjustment history remains unverified. Missing and zero-volume sessions, stale marks, illustrative uniform historical costs and survivorship limits remain as disclosed in the existing data policy and audit. All holdout results are retrospective because the full period was inspected previously. This is research only; no broker orders are placed.", ""]
    return "\n".join(lines)


if __name__ == "__main__":
    outputs = run_phase34()
    print("Phase 3.4 reports created:")
    for key, frame in outputs.items():
        print(f"- {key}: {len(frame)} rows")
