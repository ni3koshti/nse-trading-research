"""Swing-trade planning and portfolio-risk helpers.

This module proposes entry, stop and target research values. It does not place
orders or submit brokerage tickets.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Iterable

from backtest.config import BacktestConfig
from backtest.costs import estimated_round_trip_loss, transaction_costs


@dataclass(frozen=True)
class TradePlanConfig:
    stop_method: str = "ATR"
    atr_multiplier: float = 1.5
    reward_risk_multiple: float = 2.0
    slippage_bps_per_side: float = 5.0

    def __post_init__(self) -> None:
        if self.stop_method not in {"ATR", "SWING_LOW", "EMA20", "BREAKOUT_LEVEL"}:
            raise ValueError("Unsupported stop_method")
        if self.atr_multiplier <= 0 or self.reward_risk_multiple <= 0:
            raise ValueError("ATR multiplier and reward/risk multiple must be positive")
        if self.slippage_bps_per_side < 0:
            raise ValueError("Slippage cannot be negative")


@dataclass(frozen=True)
class TradePlan:
    symbol: str
    strategy: str
    entry_reference: float
    stop_price: float
    target_price: float
    initial_r: float
    reward_risk_multiple: float
    stop_method: str
    quantity: int = 0
    position_value: float = 0.0
    estimated_risk: float = 0.0
    reason: str = ""

    def is_valid(self) -> bool:
        return (
            math.isfinite(self.entry_reference)
            and math.isfinite(self.stop_price)
            and math.isfinite(self.target_price)
            and math.isfinite(self.initial_r)
            and self.entry_reference > 0
            and self.stop_price > 0
            and self.stop_price < self.entry_reference
            and self.target_price > self.entry_reference
            and self.initial_r > 0
        )


def _finite(value) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Non-finite trade value")
    return number


def calculate_trade_plan(
    *,
    symbol: str,
    strategy: str,
    entry_reference,
    atr,
    config: TradePlanConfig = TradePlanConfig(),
    swing_low=None,
    ema20=None,
    breakout_level=None,
) -> TradePlan:
    """Create a proposed long trade plan without generating a broker order."""
    entry = _finite(entry_reference)
    atr_value = _finite(atr)
    if entry <= 0 or atr_value <= 0:
        raise ValueError("Entry and ATR must be positive")

    if config.stop_method == "ATR":
        stop = entry - atr_value * config.atr_multiplier
    elif config.stop_method == "SWING_LOW":
        if swing_low is None:
            raise ValueError("SWING_LOW stop requires swing_low")
        stop = _finite(swing_low)
    elif config.stop_method == "EMA20":
        if ema20 is None:
            raise ValueError("EMA20 stop requires ema20")
        stop = _finite(ema20)
    else:
        if breakout_level is None:
            raise ValueError("BREAKOUT_LEVEL stop requires breakout_level")
        stop = _finite(breakout_level)

    if not math.isfinite(stop) or stop <= 0 or stop >= entry:
        return TradePlan(
            symbol=symbol,
            strategy=strategy,
            entry_reference=entry,
            stop_price=stop,
            target_price=entry,
            initial_r=entry - stop,
            reward_risk_multiple=config.reward_risk_multiple,
            stop_method=config.stop_method,
            reason="INVALID_STOP_LOSS",
        )
    risk = entry - stop
    target = entry + risk * config.reward_risk_multiple
    if not math.isfinite(target) or target <= entry:
        return TradePlan(
            symbol=symbol,
            strategy=strategy,
            entry_reference=entry,
            stop_price=stop,
            target_price=target,
            initial_r=risk,
            reward_risk_multiple=config.reward_risk_multiple,
            stop_method=config.stop_method,
            reason="INVALID_TARGET",
        )
    return TradePlan(
        symbol=symbol,
        strategy=strategy,
        entry_reference=entry,
        stop_price=stop,
        target_price=target,
        initial_r=risk,
        reward_risk_multiple=config.reward_risk_multiple,
        stop_method=config.stop_method,
    )


def calculate_position_size(
    plan: TradePlan,
    *,
    capital,
    risk_per_trade,
    cash,
    backtest_config: BacktestConfig,
    existing_positions: Iterable[dict] | None = None,
    sector: str = "",
) -> TradePlan:
    """Reuse the existing Indian cost model to cap a trade plan."""
    if not plan.is_valid():
        return plan
    capital = _finite(capital)
    cash = _finite(cash)
    risk_per_trade = _finite(risk_per_trade)
    if capital <= 0 or cash <= 0 or not 0 < risk_per_trade <= 1:
        return TradePlan(
            symbol=plan.symbol, strategy=plan.strategy,
            entry_reference=plan.entry_reference, stop_price=plan.stop_price,
            target_price=plan.target_price, initial_r=plan.initial_r,
            reward_risk_multiple=plan.reward_risk_multiple,
            stop_method=plan.stop_method, reason="INVALID_PORTFOLIO_RISK_INPUT",
        )

    risk_budget = capital * risk_per_trade
    cash_budget = max(
        0.0,
        cash - capital * backtest_config.cash_reserve_fraction,
    )
    upper = int(cash_budget // plan.entry_reference)
    best_quantity = 0
    best_risk = 0.0
    for quantity in range(1, upper + 1):
        buy_cost = transaction_costs(
            "buy", quantity, plan.entry_reference, backtest_config.cost
        )
        spend = quantity * plan.entry_reference + buy_cost["total"]
        estimated_risk = estimated_round_trip_loss(
            quantity,
            plan.entry_reference,
            plan.stop_price,
            backtest_config.slippage_bps_per_side,
            backtest_config.cost,
        )
        if spend <= cash_budget + 1e-8 and estimated_risk <= risk_budget + 1e-8:
            best_quantity = quantity
            best_risk = estimated_risk
        else:
            break

    position_value = best_quantity * plan.entry_reference
    if position_value > capital * backtest_config.max_single_stock_allocation_pct / 100:
        best_quantity = int(
            (capital * backtest_config.max_single_stock_allocation_pct / 100)
            // plan.entry_reference
        )
        position_value = best_quantity * plan.entry_reference

    existing_positions = list(existing_positions or [])
    existing_sector_value = sum(
        float(position.get("position_value", 0))
        for position in existing_positions
        if sector and position.get("sector") == sector
    )
    if existing_sector_value + position_value > (
        capital * backtest_config.max_sector_exposure_pct / 100
    ):
        best_quantity = 0
        position_value = 0.0
        reason = "MAX_SECTOR_EXPOSURE"
    else:
        reason = "" if best_quantity > 0 else "RISK_BUDGET_TOO_SMALL"

    existing_open_risk = sum(
        float(position.get("estimated_risk", 0))
        for position in existing_positions
    )
    if existing_open_risk + best_risk > (
        capital * backtest_config.max_total_open_risk_pct / 100
    ):
        best_quantity = 0
        position_value = 0.0
        reason = "MAX_TOTAL_OPEN_RISK"

    return TradePlan(
        symbol=plan.symbol,
        strategy=plan.strategy,
        entry_reference=plan.entry_reference,
        stop_price=plan.stop_price,
        target_price=plan.target_price,
        initial_r=plan.initial_r,
        reward_risk_multiple=plan.reward_risk_multiple,
        stop_method=plan.stop_method,
        quantity=best_quantity,
        position_value=position_value,
        estimated_risk=best_risk,
        reason=reason,
    )


def plan_from_swing_result(
    result: dict,
    *,
    atr: float | None = None,
    config: TradePlanConfig = TradePlanConfig(),
) -> TradePlan:
    """Convert one Phase 3 swing result into a proposed long trade plan."""
    entry = result.get("current_close")
    if entry is None:
        return TradePlan(
            symbol=str(result.get("symbol", "")),
            strategy=str(result.get("strategy", "")),
            entry_reference=0.0,
            stop_price=0.0,
            target_price=0.0,
            initial_r=0.0,
            reward_risk_multiple=config.reward_risk_multiple,
            stop_method=config.stop_method,
            reason="MISSING_ENTRY_REFERENCE",
        )
    return calculate_trade_plan(
        symbol=str(result.get("symbol", "")),
        strategy=str(result.get("strategy", "")),
        entry_reference=entry,
        atr=atr if atr is not None else result.get("atr"),
        config=config,
        swing_low=result.get("swing_low"),
        ema20=result.get("ema20"),
        breakout_level=result.get("breakout_level"),
    )
