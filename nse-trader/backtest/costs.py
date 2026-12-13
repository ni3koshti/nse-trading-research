"""Configurable NSE cash-delivery fee and slippage calculations."""
from __future__ import annotations

from .config import CostConfig


def cost_for_session(base_cost: CostConfig, session_date,
                     effective_cost_schedules=()) -> CostConfig:
    """Return the applicable cost configuration for an NSE session date."""
    if not effective_cost_schedules:
        return base_cost
    try:
        from datetime import date
        session = date.fromisoformat(session_date) if isinstance(session_date, str) else session_date
    except (TypeError, ValueError):
        return base_cost
    matching = None
    for schedule in effective_cost_schedules:
        start = date.fromisoformat(schedule.effective_from)
        end = date.fromisoformat(schedule.effective_to) if schedule.effective_to else None
        if start <= session and (end is None or session <= end):
            if matching is None or start > date.fromisoformat(matching.effective_from):
                matching = schedule
    return matching.cost if matching is not None else base_cost


def slippage_adjusted_price(reference_price: float, side: str, bps_per_side: float) -> float:
    """Buy fills are worsened up; sell fills are worsened down."""
    if side not in {"buy", "sell"}:
        raise ValueError("side must be 'buy' or 'sell'")
    factor = bps_per_side / 10_000.0
    return reference_price * (1 + factor if side == "buy" else 1 - factor)


def transaction_costs(side: str, quantity: int, price: float,
                      config: CostConfig, *, include_dp=True) -> dict[str, float]:
    """Return a detailed cash-equity delivery charge breakdown.

    DP charge is already GST-inclusive and is deliberately excluded from the
    GST base. Brokerage is a rate with an optional per-order cap.
    """
    if side not in {"buy", "sell"}:
        raise ValueError("side must be 'buy' or 'sell'")
    turnover = max(0, quantity) * max(0.0, price)
    variable_brokerage = turnover * config.brokerage_rate
    if config.brokerage_cap_per_order > 0:
        variable_brokerage = min(variable_brokerage, config.brokerage_cap_per_order)
    brokerage = config.brokerage_fixed_per_order + variable_brokerage
    stt = turnover * (config.stt_buy_rate if side == "buy" else config.stt_sell_rate)
    exchange = turnover * config.exchange_transaction_rate
    sebi = turnover * config.sebi_turnover_rate
    stamp = turnover * config.stamp_duty_buy_rate if side == "buy" else 0.0
    gst = (brokerage + exchange + sebi) * config.gst_rate
    dp = config.dp_sell_per_scrip_including_gst if side == "sell" and include_dp and quantity > 0 else 0.0
    return {"brokerage": brokerage, "stt": stt, "exchange_transaction": exchange,
            "sebi_turnover": sebi, "stamp_duty": stamp, "gst": gst,
            "dp_charge": dp, "total": brokerage + stt + exchange + sebi + stamp + gst + dp}


def estimated_round_trip_loss(quantity: int, entry_fill: float, stop_price: float,
                              slippage_bps: float, cost_config: CostConfig) -> float:
    """Estimated loss at stop, including both-side slippage and fees."""
    stop_fill = slippage_adjusted_price(stop_price, "sell", slippage_bps)
    buy_cost = transaction_costs("buy", quantity, entry_fill, cost_config)
    sell_cost = transaction_costs("sell", quantity, stop_fill, cost_config)
    return quantity * (entry_fill - stop_fill) + buy_cost["total"] + sell_cost["total"]
