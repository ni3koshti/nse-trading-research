"""Single-strategy portfolio simulator with explicit cash and position limits."""
from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from math import floor, isfinite

import pandas as pd

from .config import BacktestConfig
from .costs import (cost_for_session, estimated_round_trip_loss,
                    slippage_adjusted_price, transaction_costs)
from .execution import check_intraday_stop, check_open_stop


TRADE_FIELDS = [
    "record_type", "status", "exclusion_reason", "trade_id", "strategy", "symbol",
    "atr_multiplier", "signal_date", "entry_date", "exit_date", "exit_reason",
    "entry_reference_price", "entry_fill_price", "exit_reference_price", "exit_fill_price",
    "stop_price", "target_price", "reward_risk_multiple", "stop_method",
    "ATR14_signal", "RSI14_signal", "relative_volume_signal", "shares",
    "strategy_score", "gross_price_pnl", "realized_net_pnl", "unrealized_pnl",
    "entry_brokerage", "exit_brokerage", "brokerage_total", "transaction_costs_paid",
    "slippage_costs", "total_costs", "holding_sessions", "max_hold_delay_sessions",
    "max_hold_delay_flag", "technical_exit_delay_sessions", "technical_exit_delay_flag",
    "missing_stock_sessions_while_open", "zero_volume_sessions_while_open",
    "estimated_round_trip_risk", "entry_fees", "exit_fees",
]


def _truth(value):
    return value if isinstance(value, bool) else str(value).strip().lower() in {"true", "1", "yes"}


def _raw_row(raw_rows, symbol, date):
    dates = raw_rows.get(symbol, {})
    return dates.get(pd.Timestamp(date))


def _new_record(strategy, multiplier, symbol, *, status="", reason="", signal_date=""):
    return {"record_type": "SIGNAL_DECISION", "status": status,
            "exclusion_reason": reason, "trade_id": "", "strategy": strategy,
            "symbol": symbol, "atr_multiplier": multiplier,
            "signal_date": signal_date, "entry_date": "", "exit_date": "",
            "exit_reason": "", "entry_reference_price": float("nan"),
            "entry_fill_price": float("nan"), "exit_reference_price": float("nan"),
            "exit_fill_price": float("nan"), "stop_price": float("nan"),
            "target_price": float("nan"), "reward_risk_multiple": float("nan"),
            "stop_method": "",
            "ATR14_signal": float("nan"), "RSI14_signal": float("nan"),
            "relative_volume_signal": float("nan"), "shares": 0,
            "strategy_score": float("nan"), "gross_price_pnl": float("nan"),
            "realized_net_pnl": float("nan"), "unrealized_pnl": float("nan"),
            "entry_brokerage": 0.0, "exit_brokerage": 0.0, "brokerage_total": 0.0,
            "transaction_costs_paid": 0.0, "slippage_costs": 0.0,
            "total_costs": 0.0, "holding_sessions": 0,
            "max_hold_delay_sessions": 0, "max_hold_delay_flag": False,
            "technical_exit_delay_sessions": 0, "technical_exit_delay_flag": False,
            "missing_stock_sessions_while_open": 0, "zero_volume_sessions_while_open": 0,
            "estimated_round_trip_risk": float("nan"), "entry_fees": 0.0, "exit_fees": 0.0}


def _prepare_candidates(strategy, signals, multiplier, calendar, raw_rows):
    prepared, exclusions = [], []
    for signal in signals.to_dict("records"):
        symbol = signal.get("symbol", "")
        try:
            signal_date = pd.Timestamp(signal["date"]).normalize()
        except (KeyError, TypeError, ValueError, OverflowError):
            signal_date = pd.NaT
        if pd.isna(signal_date):
            record = _new_record(strategy, multiplier, symbol, status="EXCLUDED",
                                 reason="INVALID_SIGNAL_DATE")
            exclusions.append(record)
            continue
        record = _new_record(strategy, multiplier, symbol, signal_date=signal_date.strftime("%Y-%m-%d"))
        numeric_fields = ("entry_reference_price", "ATR14", "RSI14", "relative_volume")
        numeric = {}
        invalid_reason = None
        for field in numeric_fields:
            try:
                value = float(signal[field])
            except (KeyError, TypeError, ValueError, OverflowError):
                invalid_reason = f"MISSING_OR_INVALID_SIGNAL_FIELD:{field}"
                break
            if not isfinite(value):
                invalid_reason = f"NONFINITE_SIGNAL_FIELD:{field}"
                break
            numeric[field] = value
        if invalid_reason is None:
            for field in ("entry_reference_price", "ATR14", "relative_volume"):
                if numeric[field] <= 0:
                    invalid_reason = f"NONPOSITIVE_SIGNAL_FIELD:{field}"
                    break
        if invalid_reason is None and not 0 <= numeric["RSI14"] <= 100:
            invalid_reason = "OUT_OF_RANGE_SIGNAL_FIELD:RSI14"
        if invalid_reason:
            record.update(status="EXCLUDED", exclusion_reason=invalid_reason)
            exclusions.append(record)
            continue
        signal = dict(signal)
        signal.update(numeric)
        record.update({"entry_reference_price": numeric["entry_reference_price"],
                       "ATR14_signal": numeric["ATR14"], "RSI14_signal": numeric["RSI14"],
                       "relative_volume_signal": numeric["relative_volume"]})
        if not any(d == signal_date for d in calendar):
            record.update(status="EXCLUDED", exclusion_reason="SIGNAL_DATE_NOT_IN_NSE_CALENDAR")
            exclusions.append(record)
            continue
        signal_bar = _raw_row(raw_rows, symbol, signal_date)
        if signal_bar is None or not _truth(signal_bar.get("valid_price_observation", False)):
            record.update(status="EXCLUDED", exclusion_reason="INVALID_OR_MISSING_STOCK_BAR_ON_SIGNAL_SESSION")
            exclusions.append(record)
            continue
        try:
            signal_volume = float(signal_bar.get("Volume"))
        except (TypeError, ValueError, OverflowError):
            signal_volume = float("nan")
        if not isfinite(signal_volume) or signal_volume <= 0:
            record.update(status="EXCLUDED", exclusion_reason="ZERO_OR_MISSING_VOLUME_ON_SIGNAL_SESSION")
            exclusions.append(record)
            continue
        next_idx = bisect_right(calendar, signal_date)
        if next_idx >= len(calendar):
            record.update(status="EXCLUDED", exclusion_reason="NO_FOLLOWING_NSE_SESSION_IN_TEST_WINDOW")
            exclusions.append(record)
            continue
        entry_date = calendar[next_idx]
        record["entry_date"] = entry_date.strftime("%Y-%m-%d")
        raw = _raw_row(raw_rows, symbol, entry_date)
        if raw is None:
            record.update(status="EXCLUDED", exclusion_reason="MISSING_STOCK_BAR_ON_IMMEDIATE_NEXT_NSE_SESSION")
            exclusions.append(record)
            continue
        if not _truth(raw.get("valid_price_observation", False)):
            record.update(status="EXCLUDED", exclusion_reason="INVALID_STOCK_BAR_ON_IMMEDIATE_NEXT_NSE_SESSION")
            exclusions.append(record)
            continue
        try:
            volume = float(raw.get("Volume"))
            open_price = float(raw.get("Open"))
        except (TypeError, ValueError, OverflowError):
            volume, open_price = float("nan"), float("nan")
        if not isfinite(volume) or volume <= 0:
            record.update(status="EXCLUDED", exclusion_reason="ZERO_OR_MISSING_VOLUME_ON_IMMEDIATE_NEXT_NSE_SESSION")
            exclusions.append(record)
            continue
        if not isfinite(open_price) or open_price <= 0:
            record.update(status="EXCLUDED", exclusion_reason="INVALID_OPEN_ON_IMMEDIATE_NEXT_NSE_SESSION")
            exclusions.append(record)
            continue
        record["entry_reference_price"] = open_price
        # No strategy-score column exists in Phase 2; ranking uses the two
        # signal metrics then symbol, as approved.
        record["strategy_score"] = float("nan")
        prepared.append({"record": record, "signal": signal, "entry_date": entry_date,
                         "entry_index": next_idx})
    prepared.sort(key=lambda c: (c["entry_date"], -float(c["signal"]["RSI14"]),
                                -float(c["signal"]["relative_volume"]),
                                str(c["signal"]["symbol"])))
    return prepared, exclusions


def _affordable_risk_quantity(entry_fill, stop_price, risk_budget, cash_budget, config):
    """Largest integer quantity satisfying both cash and round-trip risk limits."""
    if (not all(isfinite(value) for value in (entry_fill, stop_price, risk_budget, cash_budget)) or
            entry_fill <= 0 or stop_price <= 0 or stop_price >= entry_fill or
            risk_budget <= 0 or cash_budget <= 0):
        return 0, 0.0
    upper = int(cash_budget // entry_fill)
    if upper <= 0:
        return 0, 0.0
    low, high, best = 0, upper, 0
    while low <= high:
        qty = (low + high) // 2
        if qty == 0:
            low = 1
            continue
        buy_fees = transaction_costs("buy", qty, entry_fill, config.cost)
        spend = qty * entry_fill + buy_fees["total"]
        risk = estimated_round_trip_loss(qty, entry_fill, stop_price,
                                         config.slippage_bps_per_side, config.cost)
        if spend <= cash_budget + 1e-8 and risk <= risk_budget + 1e-8:
            best = qty
            low = qty + 1
        else:
            high = qty - 1
    if best == 0:
        # Report the loss implied by one share to distinguish risk from cash.
        one_share_risk = estimated_round_trip_loss(1, entry_fill, stop_price,
                                                   config.slippage_bps_per_side, config.cost)
        return 0, one_share_risk
    return best, estimated_round_trip_loss(best, entry_fill, stop_price,
                                           config.slippage_bps_per_side, config.cost)


def calculate_affordable_quantity(entry_fill, stop_price, risk_budget, cash_budget,
                                  config: BacktestConfig) -> tuple[int, float]:
    """Public wrapper around the existing integer quantity and risk calculation."""
    return _affordable_risk_quantity(
        entry_fill, stop_price, risk_budget, cash_budget, config
    )


def _equity_at_open(cash, positions, daily_bars):
    market_value = 0.0
    for symbol, position in positions.items():
        bar = daily_bars.get(symbol)
        mark = float(bar["Open"]) if bar is not None else position["last_mark_price"]
        market_value += position["shares"] * mark
    return cash + market_value


def simulate_portfolio(strategy, signals, prepared_by_symbol, raw_rows, calendar,
                       multiplier, config: BacktestConfig, data_exclusions=(), data_warnings=()):
    """Simulate one strategy/ATR pair and return detailed trades and daily equity."""
    calendar = [pd.Timestamp(d).normalize() for d in calendar]
    calendar_index = {date: idx for idx, date in enumerate(calendar)}
    candidates, exclusion_records = _prepare_candidates(strategy, signals, multiplier,
                                                         calendar, raw_rows)
    entries_by_date = defaultdict(list)
    for candidate in candidates:
        entries_by_date[candidate["entry_date"]].append(candidate)

    bars_by_symbol_date = {}
    for symbol, frame in prepared_by_symbol.items():
        rows = {}
        for row in frame.to_dict("records"):
            rows[pd.Timestamp(row["Date"]).normalize()] = row
        bars_by_symbol_date[symbol] = rows

    cash = float(config.starting_capital)
    positions = {}
    records = list(exclusion_records)
    for exclusion in data_exclusions:
        record = _new_record(strategy, multiplier, exclusion.get("symbol", ""),
                             status="EXCLUDED", reason=exclusion.get("reason", "DATA_ERROR"))
        record.update(record_type="DATA_EXCLUSION", signal_date="")
        records.append(record)
    for warning in data_warnings:
        record = _new_record(strategy, multiplier, warning.get("symbol", ""),
                             status="REVIEW", reason=warning.get("reason", "DATA_QUALITY_REVIEW"))
        record.update(record_type="DATA_QUALITY_WARNING", signal_date="")
        records.append(record)
    equity_rows = []
    dp_sold_scrip_days = set()
    cumulative_realized = 0.0
    cumulative_fees = 0.0
    cumulative_brokerage = 0.0
    trade_sequence = 0

    def close_position(symbol, position, session, session_idx, reference, reason):
        nonlocal cash, cumulative_realized, cumulative_fees, cumulative_brokerage
        record = position["record"]
        fill = slippage_adjusted_price(reference, "sell", config.slippage_bps_per_side)
        dp_key = (symbol, session)
        include_dp = dp_key not in dp_sold_scrip_days
        session_cost = cost_for_session(
            config.cost, session.strftime("%Y-%m-%d"),
            config.effective_cost_schedules,
        )
        fees = transaction_costs("sell", position["shares"], fill, session_cost,
                                 include_dp=include_dp)
        if fees["dp_charge"]:
            dp_sold_scrip_days.add(dp_key)
        cash += position["shares"] * fill - fees["total"]
        gross_reference_pnl = position["shares"] * (reference - position["entry_reference"])
        exit_slippage = position["shares"] * (reference - fill)
        total_slippage = position["entry_slippage"] + exit_slippage
        total_fees = position["entry_fees"] + fees["total"]
        net_pnl = gross_reference_pnl - total_slippage - total_fees
        cumulative_realized += net_pnl
        cumulative_fees += fees["total"]
        cumulative_brokerage += fees["brokerage"]
        record.update(status="CLOSED", exit_date=session.strftime("%Y-%m-%d"),
                      exit_reason=reason, exit_reference_price=float(reference),
                      exit_fill_price=float(fill), gross_price_pnl=float(gross_reference_pnl),
                      realized_net_pnl=float(net_pnl), unrealized_pnl=0.0,
                      exit_brokerage=float(fees["brokerage"]),
                      brokerage_total=float(position["entry_brokerage"] + fees["brokerage"]),
                      transaction_costs_paid=float(total_fees),
                      slippage_costs=float(total_slippage),
                      total_costs=float(total_fees + total_slippage),
                      exit_fees=float(fees["total"]),
                      holding_sessions=int(session_idx - position["entry_index"] + 1),
                      max_hold_delay_sessions=int(position["max_hold_delay_sessions"]),
                      max_hold_delay_flag=bool(position["max_hold_delay_sessions"] > 0),
                      technical_exit_delay_sessions=int(position["technical_exit_delay_sessions"]),
                      technical_exit_delay_flag=bool(position["technical_exit_delay_sessions"] > 0),
                      missing_stock_sessions_while_open=int(position["missing_stock_sessions"]),
                      zero_volume_sessions_while_open=int(position["zero_volume_sessions"]))
        del positions[symbol]

    for session_idx, session in enumerate(calendar):
        daily_bars = {sym: data[session] for sym, data in bars_by_symbol_date.items()
                      if session in data}

        # Open-time events: gap stop, previously queued technical exit, then a
        # deferred time exit. Intraday lows are deliberately checked afterward.
        for symbol in list(positions):
            position = positions.get(symbol)
            if position is None:
                continue
            bar = daily_bars.get(symbol)
            executable = bar is not None and float(bar.get("Volume", 0) or 0) > 0
            expiry_idx = position["expiry_index"]
            if not executable:
                if bar is None:
                    position["missing_stock_sessions"] += 1
                else:
                    position["zero_volume_sessions"] += 1
                if position["technical_exit_pending"] and session_idx >= position["technical_exit_due_index"]:
                    position["technical_exit_delay_sessions"] = max(
                        position["technical_exit_delay_sessions"],
                        session_idx - position["technical_exit_due_index"] + 1)
                if session_idx >= expiry_idx:
                    position["expiry_pending"] = True
                    position["max_hold_delay_sessions"] = max(
                        position["max_hold_delay_sessions"], session_idx - expiry_idx)
                continue
            open_price = float(bar["Open"])
            gap = check_open_stop(open_price, position["stop_price"])
            if gap is not None:
                close_position(symbol, position, session, session_idx,
                               gap.exit_reference_price, gap.reason)
            elif isfinite(position.get("target_price", float("nan"))) and open_price >= position["target_price"]:
                close_position(symbol, position, session, session_idx,
                               open_price, "TARGET_GAP_OPEN")
            elif position["technical_exit_pending"]:
                position["technical_exit_delay_sessions"] = max(
                    position["technical_exit_delay_sessions"],
                    session_idx - position["technical_exit_due_index"])
                close_position(symbol, position, session, session_idx,
                               open_price, "TECHNICAL_EXIT_NEXT_OPEN")
            elif position["expiry_pending"] and session_idx > expiry_idx:
                position["max_hold_delay_sessions"] = max(
                    position["max_hold_delay_sessions"], session_idx - expiry_idx)
                close_position(symbol, position, session, session_idx,
                               open_price, "MAX_HOLD_DELAYED_NEXT_VALID_OPEN")

        # New positions are opened only at the immediately following NSE
        # session's Open and only if that exact stock bar was executable.
        for candidate in entries_by_date.get(session, []):
            record, signal = candidate["record"], candidate["signal"]
            symbol = signal["symbol"]
            if symbol in positions:
                record.update(status="EXCLUDED", exclusion_reason="DUPLICATE_SIMULTANEOUS_POSITION")
                continue
            if len(positions) >= config.max_simultaneous_positions:
                record.update(status="EXCLUDED", exclusion_reason="MAX_SIMULTANEOUS_POSITIONS")
                continue
            bar = daily_bars.get(symbol)
            if bar is None or float(bar.get("Volume", 0) or 0) <= 0:
                # The preflight check should already have rejected these. Keep a
                # second guard so an unexpected mismatch is still auditable.
                record.update(status="EXCLUDED", exclusion_reason="ENTRY_BAR_NOT_EXECUTABLE")
                continue
            raw_open = float(bar["Open"])
            if not isfinite(raw_open) or raw_open <= 0:
                record.update(status="EXCLUDED", exclusion_reason="INVALID_ENTRY_OPEN")
                continue
            entry_fill = slippage_adjusted_price(raw_open, "buy", config.slippage_bps_per_side)
            if not isfinite(entry_fill) or entry_fill <= 0:
                record.update(status="EXCLUDED", exclusion_reason="INVALID_ENTRY_FILL")
                continue
            atr_signal = float(signal["ATR14"])
            if not isfinite(atr_signal) or atr_signal <= 0:
                record.update(status="EXCLUDED", exclusion_reason="INVALID_ATR14")
                continue
            stop_method = str(signal.get("stop_method") or config.stop_method).upper()
            if stop_method == "ATR":
                stop_price = entry_fill - atr_signal * multiplier
            elif stop_method == "SWING_LOW":
                try:
                    stop_price = float(signal["swing_low"])
                except (KeyError, TypeError, ValueError, OverflowError):
                    stop_price = float("nan")
            elif stop_method == "EMA20":
                try:
                    stop_price = float(signal["EMA20"])
                except (KeyError, TypeError, ValueError, OverflowError):
                    stop_price = float("nan")
            elif stop_method == "BREAKOUT_LEVEL":
                try:
                    stop_price = float(signal["breakout_level"])
                except (KeyError, TypeError, ValueError, OverflowError):
                    stop_price = float("nan")
            else:
                record.update(status="EXCLUDED", exclusion_reason="INVALID_STOP_METHOD")
                continue
            if not isfinite(stop_price) or stop_price <= 0 or stop_price >= entry_fill:
                record.update(status="EXCLUDED", exclusion_reason="INVALID_STOP_LOSS")
                continue
            try:
                reward_risk_multiple = float(signal.get(
                    "reward_risk_multiple", config.reward_risk_multiple))
            except (TypeError, ValueError, OverflowError):
                reward_risk_multiple = float("nan")
            if not isfinite(reward_risk_multiple) or reward_risk_multiple <= 0:
                record.update(status="EXCLUDED", exclusion_reason="INVALID_REWARD_RISK_MULTIPLE")
                continue
            risk_per_share = entry_fill - stop_price
            target_price = entry_fill + risk_per_share * reward_risk_multiple
            if not isfinite(target_price) or target_price <= entry_fill:
                record.update(status="EXCLUDED", exclusion_reason="INVALID_TARGET")
                continue
            equity_open = _equity_at_open(cash, positions, daily_bars)
            risk_budget = equity_open * config.risk_per_trade
            cash_budget = max(0.0, cash - equity_open * config.cash_reserve_fraction)
            sector = str(signal.get("sector", "") or "")
            if sector:
                sector_value = sum(
                    float(position.get("position_value", 0))
                    for position in positions.values()
                    if position.get("sector") == sector
                )
                if sector_value >= equity_open * config.max_sector_exposure_pct / 100:
                    record.update(status="EXCLUDED",
                                  exclusion_reason="MAX_SECTOR_EXPOSURE")
                    continue
            shares, estimated_risk = _affordable_risk_quantity(
                entry_fill, stop_price, risk_budget, cash_budget, config)
            if shares <= 0:
                one_share_buy = transaction_costs("buy", 1, entry_fill, config.cost)["total"]
                reason = ("CASH_RESERVE_OR_AVAILABLE_CASH" if cash_budget < entry_fill + one_share_buy
                          else "RISK_BUDGET_TOO_SMALL_AFTER_ESTIMATED_ROUND_TRIP_COSTS")
                record.update(status="EXCLUDED", exclusion_reason=reason,
                              estimated_round_trip_risk=float(estimated_risk))
                continue
            session_cost = cost_for_session(
                config.cost, session.strftime("%Y-%m-%d"),
                config.effective_cost_schedules,
            )
            entry_fees = transaction_costs("buy", shares, entry_fill, session_cost)
            entry_cost = entry_fees["total"]
            spend = shares * entry_fill + entry_cost
            if spend > cash_budget + 1e-6:
                record.update(status="EXCLUDED", exclusion_reason="CASH_RESERVE_OR_AVAILABLE_CASH")
                continue
            if spend > equity_open * config.max_single_stock_allocation_pct / 100:
                record.update(status="EXCLUDED",
                              exclusion_reason="MAX_SINGLE_STOCK_ALLOCATION")
                continue
            if sector:
                sector_value = sum(
                    float(position.get("position_value", 0))
                    for position in positions.values()
                    if position.get("sector") == sector
                )
                if sector_value + spend > equity_open * config.max_sector_exposure_pct / 100:
                    record.update(status="EXCLUDED",
                                  exclusion_reason="MAX_SECTOR_EXPOSURE")
                    continue
            existing_open_risk = sum(
                float(position.get("estimated_risk", 0))
                for position in positions.values()
            )
            if existing_open_risk + estimated_risk > (
                equity_open * config.max_total_open_risk_pct / 100
            ):
                record.update(status="EXCLUDED",
                              exclusion_reason="MAX_TOTAL_OPEN_RISK")
                continue
            cash -= spend
            trade_sequence += 1
            trade_id = f"{strategy}-{multiplier:g}-{trade_sequence:06d}"
            entry_index = session_idx
            expiry_index = entry_index + config.max_holding_sessions - 1
            record.update(status="OPEN", trade_id=trade_id,
                          entry_date=session.strftime("%Y-%m-%d"),
                          entry_reference_price=float(raw_open),
                          entry_fill_price=float(entry_fill), stop_price=float(stop_price),
                          target_price=float(target_price),
                          reward_risk_multiple=float(reward_risk_multiple),
                          stop_method=stop_method,
                          ATR14_signal=float(atr_signal), shares=int(shares),
                          estimated_round_trip_risk=float(estimated_risk),
                          entry_brokerage=float(entry_fees["brokerage"]),
                          brokerage_total=float(entry_fees["brokerage"]),
                          entry_fees=float(entry_cost), transaction_costs_paid=float(entry_cost),
                          slippage_costs=float(shares * (entry_fill - raw_open)),
                          total_costs=float(entry_cost + shares * (entry_fill - raw_open)))
            cumulative_fees += entry_cost
            cumulative_brokerage += entry_fees["brokerage"]
            positions[symbol] = {
                "record": record, "shares": int(shares), "entry_index": entry_index,
                "expiry_index": expiry_index, "entry_reference": raw_open,
                "entry_fill": entry_fill, "entry_fees": entry_cost,
                "entry_brokerage": entry_fees["brokerage"],
                "entry_slippage": shares * (entry_fill - raw_open),
                "stop_price": stop_price, "target_price": target_price,
                "reward_risk_multiple": reward_risk_multiple,
                "stop_method": stop_method,
                "estimated_risk": estimated_risk,
                "sector": str(signal.get("sector", "")),
                "position_value": float(spend),
                "last_mark_price": float(bar["Close"]),
                "technical_exit_pending": False, "technical_exit_due_index": None,
                "technical_exit_delay_sessions": 0, "missing_stock_sessions": 0,
                "zero_volume_sessions": 0, "expiry_pending": False,
                "max_hold_delay_sessions": 0,
            }

        # Intraday stop checks are after opening executions and include newly
        # opened positions. Non-executable (zero-volume) bars are not fills.
        for symbol in list(positions):
            position = positions.get(symbol)
            if position is None:
                continue
            bar = daily_bars.get(symbol)
            if bar is None or float(bar.get("Volume", 0) or 0) <= 0:
                continue
            gap = check_open_stop(float(bar["Open"]), position["stop_price"])
            if gap is not None:
                close_position(symbol, position, session, session_idx,
                               gap.exit_reference_price, gap.reason)
                continue
            target_price = position.get("target_price")
            if isfinite(target_price) and float(bar["Open"]) >= target_price:
                close_position(symbol, position, session, session_idx,
                               float(bar["Open"]), "TARGET_GAP_OPEN")
                continue
            low = float(bar["Low"])
            high = float(bar["High"])
            stop_hit = low <= position["stop_price"]
            target_hit = isfinite(target_price) and high >= target_price
            if stop_hit and target_hit:
                close_position(symbol, position, session, session_idx,
                               position["stop_price"], "STOP_TARGET_AMBIGUOUS")
                continue
            if target_hit:
                close_position(symbol, position, session, session_idx,
                               target_price, "TARGET_INTRADAY")
                continue
            decision = check_intraday_stop(float(bar["Low"]), position["stop_price"])
            if decision is not None:
                close_position(symbol, position, session, session_idx,
                               decision.exit_reference_price, decision.reason)

        # Close-time rules create next-session technical exits. The 80th NSE
        # session is a close execution if an executable bar exists; otherwise
        # expiry is carried to the first later executable Open.
        for symbol, position in list(positions.items()):
            bar = daily_bars.get(symbol)
            if bar is None:
                if session_idx >= position["expiry_index"]:
                    position["expiry_pending"] = True
                    position["max_hold_delay_sessions"] = max(
                        position["max_hold_delay_sessions"], session_idx - position["expiry_index"])
                continue
            # Price marking uses a valid OHLC observation, even if volume is
            # zero; it does not make that bar executable.
            position["last_mark_price"] = float(bar["Close"])
            age = session_idx - position["entry_index"] + 1
            if age >= config.max_holding_sessions:
                if float(bar.get("Volume", 0) or 0) > 0:
                    close_position(symbol, position, session, session_idx,
                                   float(bar["Close"]), "MAX_HOLD_CLOSE")
                else:
                    position["expiry_pending"] = True
                    position["max_hold_delay_sessions"] = max(
                        position["max_hold_delay_sessions"], session_idx - position["expiry_index"])
                continue
            target_price = position.get("target_price")
            if (isfinite(target_price) and float(bar["High"]) >= target_price
                    and float(bar["Low"]) > position["stop_price"]):
                close_position(symbol, position, session, session_idx,
                               target_price, "TARGET_CLOSE")
                continue
            rsi = pd.to_numeric(pd.Series([bar.get("RSI14")]), errors="coerce").iloc[0]
            ema50 = pd.to_numeric(pd.Series([bar.get("EMA50")]), errors="coerce").iloc[0]
            if (pd.notna(rsi) and pd.notna(ema50) and
                    (float(bar["Close"]) < ema50 or rsi < config.technical_exit_rsi_threshold)):
                position["technical_exit_pending"] = True
                if position["technical_exit_due_index"] is None:
                    position["technical_exit_due_index"] = session_idx + 1

        # End-of-session portfolio mark. Missing stock dates carry the last
        # observed close for valuation only; no OHLCV row is fabricated.
        market_value = 0.0
        unrealized_pnl = 0.0
        stale_positions = 0
        for symbol, position in positions.items():
            bar = daily_bars.get(symbol)
            if bar is None:
                mark = position["last_mark_price"]
                stale_positions += 1
            else:
                mark = float(bar["Close"])
                position["last_mark_price"] = mark
            market_value += position["shares"] * mark
            unrealized_pnl += (position["shares"] * (mark - position["entry_reference"])
                               - position["entry_slippage"] - position["entry_fees"])
        equity = cash + market_value
        prior_peak = (equity_rows[-1]["running_peak_equity"] if equity_rows else config.starting_capital)
        running_peak = max(prior_peak, equity)
        drawdown = equity / running_peak - 1 if running_peak else 0.0
        exposure_pct = market_value / equity * 100 if equity > 0 else 0.0
        cash_utilization_pct = market_value / config.starting_capital * 100
        equity_rows.append({"date": session.strftime("%Y-%m-%d"), "cash": cash,
                            "market_value": market_value, "equity": equity,
                            "realized_pnl_cumulative": cumulative_realized,
                            "unrealized_pnl": unrealized_pnl,
                            "transaction_costs_paid_cumulative": cumulative_fees,
                            "brokerage_paid_cumulative": cumulative_brokerage,
                            "open_positions": len(positions), "gross_exposure_pct": exposure_pct,
                            "cash_utilization_pct": cash_utilization_pct,
                            "running_peak_equity": running_peak, "drawdown_pct": drawdown * 100,
                            "stale_mark_positions": stale_positions})

    # Preserve all unresolved open positions, including a pending technical or
    # max-hold exit at the end of available data.
    for symbol, position in positions.items():
        mark = position["last_mark_price"]
        record = position["record"]
        record.update(status="OPEN_AT_END", exit_reason=("MAX_HOLD_PENDING_DATA_END" if position["expiry_pending"]
                                                         else "TECHNICAL_EXIT_PENDING" if position["technical_exit_pending"]
                                                         else "OPEN_AT_END"),
                      unrealized_pnl=float(position["shares"] * (mark - position["entry_reference"])
                                           - position["entry_slippage"] - position["entry_fees"]),
                      max_hold_delay_sessions=int(position["max_hold_delay_sessions"]),
                      max_hold_delay_flag=bool(position["max_hold_delay_sessions"] > 0),
                      technical_exit_delay_sessions=int(position["technical_exit_delay_sessions"]),
                      technical_exit_delay_flag=bool(position["technical_exit_delay_sessions"] > 0),
                      missing_stock_sessions_while_open=int(position["missing_stock_sessions"]),
                      zero_volume_sessions_while_open=int(position["zero_volume_sessions"]),
                      holding_sessions=int(len(calendar) - 1 - position["entry_index"] + 1))
    records.extend(candidate["record"] for candidate in candidates)
    trades = pd.DataFrame(records)
    for field in TRADE_FIELDS:
        if field not in trades:
            trades[field] = None
    trades = trades[TRADE_FIELDS]
    equity = pd.DataFrame(equity_rows)
    return trades, equity
