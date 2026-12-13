"""Phase 4 trade-plan and execution-plan tests."""
from __future__ import annotations

from datetime import date
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NSE_DIR = ROOT / "nse-trader"
if str(NSE_DIR) not in sys.path:
    sys.path.insert(0, str(NSE_DIR))

from backtest.config import BacktestConfig, CostConfig, EffectiveCostSchedule
from backtest.costs import cost_for_session
from backtest.portfolio import calculate_affordable_quantity
from trade_planning import (
    TradePlanConfig,
    calculate_position_size,
    calculate_trade_plan,
)


class TradePlanningTests(unittest.TestCase):
    def test_atr_stop_and_target_calculation(self):
        plan = calculate_trade_plan(
            symbol="TEST.NS",
            strategy="MOMENTUM_BREAKOUT",
            entry_reference=100.0,
            atr=5.0,
            config=TradePlanConfig(
                stop_method="ATR",
                atr_multiplier=1.5,
                reward_risk_multiple=2.0,
            ),
        )
        self.assertTrue(plan.is_valid())
        self.assertEqual(plan.stop_price, 92.5)
        self.assertEqual(plan.initial_r, 7.5)
        self.assertEqual(plan.target_price, 115.0)

    def test_invalid_stop_is_rejected(self):
        plan = calculate_trade_plan(
            symbol="TEST.NS",
            strategy="EMA20_PULLBACK",
            entry_reference=100.0,
            atr=5.0,
            config=TradePlanConfig(stop_method="EMA20"),
            ema20=101.0,
        )
        self.assertFalse(plan.is_valid())
        self.assertEqual(plan.reason, "INVALID_STOP_LOSS")

    def test_swing_low_stop_and_targets_are_configurable(self):
        for multiple in (1.5, 2.0, 2.5):
            plan = calculate_trade_plan(
                symbol="TEST.NS",
                strategy="EMA20_PULLBACK",
                entry_reference=100.0,
                atr=4.0,
                swing_low=94.0,
                config=TradePlanConfig(
                    stop_method="SWING_LOW",
                    reward_risk_multiple=multiple,
                ),
            )
            self.assertTrue(plan.is_valid())
            self.assertEqual(plan.stop_price, 94.0)
            self.assertAlmostEqual(plan.target_price, 100.0 + 6.0 * multiple)

    def test_position_size_is_integer_and_respects_risk(self):
        plan = calculate_trade_plan(
            symbol="TEST.NS",
            strategy="MOMENTUM_BREAKOUT",
            entry_reference=100.0,
            atr=5.0,
        )
        config = BacktestConfig(
            starting_capital=100000.0,
            risk_per_trade=0.01,
            cash_reserve_fraction=0.10,
        )
        sized = calculate_position_size(
            plan,
            capital=100000.0,
            risk_per_trade=0.01,
            cash=100000.0,
            backtest_config=config,
        )
        self.assertGreater(sized.quantity, 0)
        self.assertEqual(sized.quantity, int(sized.quantity))
        self.assertLessEqual(sized.position_value, 90000.0)

    def test_max_sector_and_stock_limits_reject(self):
        plan = calculate_trade_plan(
            symbol="TEST.NS",
            strategy="MOMENTUM_BREAKOUT",
            entry_reference=100.0,
            atr=5.0,
        )
        config = BacktestConfig(
            starting_capital=100000.0,
            risk_per_trade=0.01,
            max_single_stock_allocation_pct=5.0,
        )
        sized = calculate_position_size(
            plan,
            capital=100000.0,
            risk_per_trade=0.01,
            cash=100000.0,
            backtest_config=config,
            sector="Technology",
        )
        self.assertLessEqual(sized.position_value, 5000.0)

    def test_effective_cost_schedule_selects_latest_applicable_rate(self):
        base = CostConfig(brokerage_rate=0.0)
        old = CostConfig(brokerage_rate=0.001)
        new = CostConfig(brokerage_rate=0.002)
        schedules = (
            EffectiveCostSchedule("2024-01-01", old, "2024-12-31"),
            EffectiveCostSchedule("2025-01-01", new),
        )
        self.assertEqual(
            cost_for_session(base, "2024-06-01", schedules).brokerage_rate,
            0.001,
        )
        self.assertEqual(
            cost_for_session(base, "2025-06-01", schedules).brokerage_rate,
            0.002,
        )

    def test_existing_public_quantity_wrapper(self):
        config = BacktestConfig(
            starting_capital=100000.0,
            risk_per_trade=0.01,
            cash_reserve_fraction=0.10,
        )
        quantity, risk = calculate_affordable_quantity(
            100.0, 92.5, 1000.0, 90000.0, config
        )
        self.assertGreater(quantity, 0)
        self.assertGreater(risk, 0)


if __name__ == "__main__":
    unittest.main()
