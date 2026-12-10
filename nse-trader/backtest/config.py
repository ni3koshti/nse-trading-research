"""Backtest and transaction-cost configuration."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class CostConfig:
    """Illustrative current delivery-cost proxy; applied uniformly over history."""
    brokerage_fixed_per_order: float = 0.0
    brokerage_rate: float = 0.0
    brokerage_cap_per_order: float = 0.0
    stt_buy_rate: float = 0.001
    stt_sell_rate: float = 0.001
    exchange_transaction_rate: float = 0.0000307
    sebi_turnover_rate: float = 0.000001
    stamp_duty_buy_rate: float = 0.00015
    gst_rate: float = 0.18
    dp_sell_per_scrip_including_gst: float = 15.34

    def __post_init__(self):
        for field_name, value in self.__dict__.items():
            if value < 0:
                raise ValueError(f"{field_name} cannot be negative")


@dataclass(frozen=True)
class BacktestConfig:
    starting_capital: float = 1_000_000.0
    risk_per_trade: float = 0.01
    max_simultaneous_positions: int = 10
    cash_reserve_fraction: float = 0.10
    max_holding_sessions: int = 80
    technical_exit_rsi_threshold: float = 45.0
    atr_multipliers: tuple[float, ...] = (1.5, 2.0, 2.5)
    slippage_bps_per_side: float = 5.0
    cost: CostConfig = field(default_factory=CostConfig)

    def __post_init__(self):
        if self.starting_capital <= 0:
            raise ValueError("starting_capital must be positive")
        if not 0 < self.risk_per_trade <= 1:
            raise ValueError("risk_per_trade must be in (0, 1]")
        if self.max_simultaneous_positions < 1 or self.max_holding_sessions < 1:
            raise ValueError("position and holding limits must be positive")
        if not 0 <= self.cash_reserve_fraction < 1:
            raise ValueError("cash_reserve_fraction must be in [0, 1)")
        if self.slippage_bps_per_side < 0:
            raise ValueError("slippage cannot be negative")
        if not 0 <= self.technical_exit_rsi_threshold <= 100:
            raise ValueError("technical_exit_rsi_threshold must be between 0 and 100")
        if not self.atr_multipliers or any(mult <= 0 for mult in self.atr_multipliers):
            raise ValueError("ATR multipliers must be positive")


DEFAULT_CONFIG = BacktestConfig()
