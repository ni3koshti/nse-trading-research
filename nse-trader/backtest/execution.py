"""Pure execution-price and stop-condition helpers."""
from __future__ import annotations

from dataclasses import dataclass

from .costs import slippage_adjusted_price


@dataclass(frozen=True)
class StopDecision:
    exit_reference_price: float
    reason: str


def check_open_stop(open_price: float, stop_price: float) -> StopDecision | None:
    """Opening gap below a long stop exits at the worse opening price."""
    if open_price < stop_price:
        return StopDecision(float(open_price), "STOP_GAP_OPEN")
    return None


def check_intraday_stop(low_price: float, stop_price: float) -> StopDecision | None:
    """If the low touches the stop after the open, fill at the stop level."""
    if low_price <= stop_price:
        return StopDecision(float(stop_price), "STOP_INTRADAY")
    return None


def execution_fill(reference_price: float, side: str, slippage_bps: float) -> float:
    return slippage_adjusted_price(reference_price, side, slippage_bps)
