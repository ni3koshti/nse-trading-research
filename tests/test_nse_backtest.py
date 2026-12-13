"""Offline execution and portfolio accounting tests for the NSE backtester."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

NSE_DIR = Path(__file__).resolve().parents[1] / "nse-trader"
if str(NSE_DIR) not in sys.path:
    sys.path.insert(0, str(NSE_DIR))
from backtest.config import BacktestConfig, CostConfig
from backtest.costs import estimated_round_trip_loss, transaction_costs
from backtest.execution import check_intraday_stop, check_open_stop
from backtest.portfolio import simulate_portfolio


ZERO_COST = CostConfig(brokerage_rate=0, brokerage_cap_per_order=0,
                       stt_buy_rate=0, stt_sell_rate=0,
                       exchange_transaction_rate=0, sebi_turnover_rate=0,
                       stamp_duty_buy_rate=0, gst_rate=0,
                       dp_sell_per_scrip_including_gst=0)


def make_market(n=8, *, opens=None, lows=None, closes=None, volumes=None,
                missing=(), zero_volume=(), rsi=None):
    dates = list(pd.bdate_range("2025-01-06", periods=n))
    rows = []
    for i, date in enumerate(dates):
        if i in missing:
            continue
        op = opens[i] if opens is not None else 100.0
        low = lows[i] if lows is not None else 99.0
        close = closes[i] if closes is not None else 100.0
        vol = volumes[i] if volumes is not None else (0 if i in zero_volume else 1000)
        rows.append({"Date": date, "Open": float(op), "High": max(float(op), float(close)) + 1,
                     "Low": float(low), "Close": float(close), "Volume": float(vol),
                     "EMA50": 50.0, "RSI14": float(rsi[i] if rsi is not None else 60),
                     "valid_price_observation": True, "valid_session_count": 300})
    frame = pd.DataFrame(rows)
    raw = {date: row for date, row in zip(frame.Date, frame.to_dict("records"))}
    return dates, frame, raw


def make_signal(symbol, date, *, rsi=60, relvol=2, atr=10):
    return {"date": date.strftime("%Y-%m-%d"), "symbol": symbol,
            "entry_reference_price": 99999.0, "ATR14": atr, "RSI14": rsi,
            "EMA20": 100.0, "EMA50": 90.0, "MACD": 1.0,
            "relative_volume": relvol, "strategy": "BREAKOUT"}


def run(signals, dates, frame, raw, *, max_hold=80, max_positions=10,
        capital=100000, risk=0.01, reserve=0.1, costs=ZERO_COST, slippage=0,
        technical_rsi=45):
    config = BacktestConfig(starting_capital=capital, risk_per_trade=risk,
                            max_simultaneous_positions=max_positions,
                            cash_reserve_fraction=reserve, max_holding_sessions=max_hold,
                            atr_multipliers=(2.0,), slippage_bps_per_side=slippage,
                            technical_exit_rsi_threshold=technical_rsi,
                            cost=costs)
    trades, equity = simulate_portfolio("BREAKOUT", pd.DataFrame(signals),
                                        {"TEST.NS": frame}, {"TEST.NS": raw},
                                        dates, 2.0, config)
    return trades, equity


class NSEBacktestTests(unittest.TestCase):
    def test_entry_uses_immediately_following_open_not_signal_close(self):
        dates, frame, raw = make_market()
        trades, _ = run([make_signal("TEST.NS", dates[0])], dates, frame, raw)
        trade = trades.iloc[0]
        self.assertEqual(trade.status, "OPEN_AT_END")
        self.assertEqual(trade.signal_date, dates[0].strftime("%Y-%m-%d"))
        self.assertEqual(trade.entry_date, dates[1].strftime("%Y-%m-%d"))
        self.assertEqual(trade.entry_reference_price, 100.0)
        self.assertEqual(trade.stop_price, 80.0)
        self.assertNotEqual(trade.entry_reference_price, 99999.0)

    def test_stop_gap_down_executes_at_open(self):
        opens = [100, 100, 70, 70, 70]
        lows = [99, 99, 65, 65, 65]
        dates, frame, raw = make_market(5, opens=opens, lows=lows)
        trades, _ = run([make_signal("TEST.NS", dates[0])], dates, frame, raw)
        trade = trades.iloc[0]
        self.assertEqual(trade.exit_reason, "STOP_GAP_OPEN")
        self.assertEqual(trade.exit_reference_price, 70.0)

    def test_intraday_stop_executes_at_stop(self):
        opens = [100, 100, 85, 85, 85]
        lows = [99, 99, 75, 80, 80]
        dates, frame, raw = make_market(5, opens=opens, lows=lows)
        trades, _ = run([make_signal("TEST.NS", dates[0])], dates, frame, raw)
        trade = trades.iloc[0]
        self.assertEqual(trade.exit_reason, "STOP_INTRADAY")
        self.assertEqual(trade.exit_reference_price, trade.stop_price)

    def test_technical_exit_at_close_executes_next_open(self):
        rsi = [60, 60, 40, 60, 60]
        opens = [100, 100, 100, 92, 92]
        dates, frame, raw = make_market(5, opens=opens, rsi=rsi)
        trades, _ = run([make_signal("TEST.NS", dates[0])], dates, frame, raw)
        trade = trades.iloc[0]
        self.assertEqual(trade.exit_reason, "TECHNICAL_EXIT_NEXT_OPEN")
        self.assertEqual(trade.exit_date, dates[3].strftime("%Y-%m-%d"))
        self.assertEqual(trade.exit_reference_price, 92.0)

    def test_maximum_holding_period_counts_nse_sessions(self):
        dates, frame, raw = make_market(83)
        trades, _ = run([make_signal("TEST.NS", dates[0])], dates, frame, raw,
                        max_hold=80)
        trade = trades.iloc[0]
        self.assertEqual(trade.exit_reason, "MAX_HOLD_CLOSE")
        self.assertEqual(trade.exit_date, dates[80].strftime("%Y-%m-%d"))
        self.assertEqual(trade.holding_sessions, 80)

    def test_missing_expiry_bar_delays_to_first_valid_open_and_flags_delay(self):
        dates, frame, raw = make_market(83, missing=(80,))
        trades, _ = run([make_signal("TEST.NS", dates[0])], dates, frame, raw,
                        max_hold=80)
        trade = trades.iloc[0]
        self.assertEqual(trade.exit_reason, "MAX_HOLD_DELAYED_NEXT_VALID_OPEN")
        self.assertEqual(trade.exit_date, dates[81].strftime("%Y-%m-%d"))
        self.assertTrue(trade.max_hold_delay_flag)
        self.assertEqual(trade.max_hold_delay_sessions, 1)

    def test_position_size_respects_round_trip_risk_budget_after_costs(self):
        dates, frame, raw = make_market()
        costs = CostConfig(stt_buy_rate=.001, stt_sell_rate=.001,
                           exchange_transaction_rate=.0000307,
                           sebi_turnover_rate=.000001, stamp_duty_buy_rate=.00015,
                           gst_rate=.18, dp_sell_per_scrip_including_gst=15.34)
        trades, _ = run([make_signal("TEST.NS", dates[0])], dates, frame, raw,
                        costs=costs, slippage=5)
        trade = trades.iloc[0]
        self.assertLessEqual(trade.estimated_round_trip_risk, 1000.0 + 1e-8)
        self.assertGreater(trade.total_costs, 0)

    def test_cash_reserve_limits_position_value(self):
        opens = [1000] * 8
        lows = [999] * 8
        dates, frame, raw = make_market(8, opens=opens, lows=lows)
        trades, _ = run([make_signal("TEST.NS", dates[0], atr=1)], dates, frame, raw,
                        capital=10000, risk=.1, reserve=.1)
        trade = trades.iloc[0]
        self.assertEqual(trade.status, "OPEN_AT_END")
        self.assertLessEqual(trade.shares * trade.entry_fill_price, 9000)

    def test_maximum_positions_and_deterministic_ranking(self):
        dates, frame_a, raw_a = make_market()
        _, frame_b, raw_b = make_market()
        frame_b["Close"] += 1
        raw_b = {d: row for d, row in zip(frame_b.Date, frame_b.to_dict("records"))}
        signals = [make_signal("TEST.NS", dates[0], rsi=58),
                   make_signal("AAA.NS", dates[0], rsi=70)]
        config = BacktestConfig(starting_capital=100000, risk_per_trade=.01,
                                max_simultaneous_positions=1, cash_reserve_fraction=.1,
                                max_holding_sessions=80, atr_multipliers=(2,), cost=ZERO_COST)
        trades, _ = simulate_portfolio("BREAKOUT", pd.DataFrame(signals),
                                       {"TEST.NS": frame_a, "AAA.NS": frame_b},
                                       {"TEST.NS": raw_a, "AAA.NS": raw_b},
                                       dates, 2, config)
        aaa = trades.loc[trades.symbol == "AAA.NS"].iloc[0]
        test = trades.loc[trades.symbol == "TEST.NS"].iloc[0]
        self.assertIn(aaa.status, {"OPEN_AT_END", "CLOSED"})
        self.assertEqual(test.status, "EXCLUDED")
        self.assertEqual(test.exclusion_reason, "MAX_SIMULTANEOUS_POSITIONS")

    def test_duplicate_simultaneous_stock_position_is_excluded(self):
        dates, frame, raw = make_market(10)
        signals = [make_signal("TEST.NS", dates[0]), make_signal("TEST.NS", dates[1])]
        trades, _ = run(signals, dates, frame, raw)
        excluded = trades.loc[trades.status == "EXCLUDED"]
        self.assertEqual(len(excluded), 1)
        self.assertEqual(excluded.iloc[0].exclusion_reason, "DUPLICATE_SIMULTANEOUS_POSITION")

    def test_missing_or_zero_volume_immediate_entry_bar_is_skipped(self):
        dates, frame, raw = make_market(7, missing=(1,))
        trades, _ = run([make_signal("TEST.NS", dates[0])], dates, frame, raw)
        self.assertEqual(trades.iloc[0].exclusion_reason,
                         "MISSING_STOCK_BAR_ON_IMMEDIATE_NEXT_NSE_SESSION")
        dates, frame, raw = make_market(7, zero_volume=(1,))
        trades, _ = run([make_signal("TEST.NS", dates[0])], dates, frame, raw)
        self.assertEqual(trades.iloc[0].exclusion_reason,
                         "ZERO_OR_MISSING_VOLUME_ON_IMMEDIATE_NEXT_NSE_SESSION")

    def test_zero_volume_signal_session_is_rejected(self):
        dates, frame, raw = make_market(7, zero_volume=(0,))
        trades, _ = run([make_signal("TEST.NS", dates[0])], dates, frame, raw)
        self.assertEqual(trades.iloc[0].status, "EXCLUDED")
        self.assertEqual(trades.iloc[0].exclusion_reason,
                         "ZERO_OR_MISSING_VOLUME_ON_SIGNAL_SESSION")

    def test_technical_exit_waits_for_executable_bar(self):
        dates, frame, raw = make_market(7, rsi=[60, 60, 40, 60, 60, 60, 60], zero_volume=(3,))
        trades, _ = run([make_signal("TEST.NS", dates[0])], dates, frame, raw)
        trade = trades.iloc[0]
        self.assertEqual(trade.exit_date, dates[4].strftime("%Y-%m-%d"))
        self.assertEqual(trade.exit_reason, "TECHNICAL_EXIT_NEXT_OPEN")
        self.assertTrue(trade.technical_exit_delay_flag)
        self.assertEqual(trade.technical_exit_delay_sessions, 1)

    def test_technical_exit_threshold_is_configurable(self):
        dates, frame, raw = make_market(6)
        trades, _ = run([make_signal("TEST.NS", dates[0])], dates, frame, raw,
                        technical_rsi=65)
        self.assertEqual(trades.iloc[0].exit_reason, "TECHNICAL_EXIT_NEXT_OPEN")

    def test_round_trip_costs_and_dp_gst_treatment(self):
        costs = CostConfig(brokerage_fixed_per_order=5, brokerage_rate=.001, brokerage_cap_per_order=20,
                           stt_buy_rate=.001, stt_sell_rate=.001,
                           exchange_transaction_rate=.0000307,
                           sebi_turnover_rate=.000001, stamp_duty_buy_rate=.00015,
                           gst_rate=.18, dp_sell_per_scrip_including_gst=15.34)
        sell = transaction_costs("sell", 10, 100, costs)
        expected_tax_base = sell["brokerage"] + sell["exchange_transaction"] + sell["sebi_turnover"]
        self.assertAlmostEqual(sell["gst"], expected_tax_base * .18)
        self.assertEqual(sell["dp_charge"], 15.34)
        self.assertGreaterEqual(sell["brokerage"], 5.0)
        self.assertAlmostEqual(sell["total"], sum(v for k, v in sell.items() if k != "total"))
        self.assertGreater(estimated_round_trip_loss(10, 100, 80, 5, costs), 200)

    def test_equity_marks_unrealized_pnl_and_drawdown(self):
        closes = [100, 100, 90, 90, 90]
        dates, frame, raw = make_market(5, closes=closes)
        trades, equity = run([make_signal("TEST.NS", dates[0])], dates, frame, raw)
        row = equity.loc[equity.date == dates[2].strftime("%Y-%m-%d")].iloc[0]
        self.assertLess(row.unrealized_pnl, 0)
        self.assertLess(row.drawdown_pct, 0)
        self.assertEqual(row.realized_pnl_cumulative, 0)
        self.assertEqual(trades.iloc[0].status, "OPEN_AT_END")

    def test_open_exit_prioritizes_gap_stop_before_scheduled_technical_exit(self):
        dates, frame, raw = make_market(6, opens=[100, 100, 100, 70, 70, 70],
                                         lows=[99, 99, 99, 65, 65, 65],
                                         rsi=[60, 60, 40, 40, 60, 60])
        trades, _ = run([make_signal("TEST.NS", dates[0])], dates, frame, raw)
        self.assertEqual(trades.iloc[0].exit_reason, "STOP_GAP_OPEN")
        self.assertEqual(trades.iloc[0].exit_reference_price, 70)

    def test_nonfinite_signal_values_are_excluded_with_explicit_reason(self):
        dates, frame, raw = make_market()
        for field, value in (("entry_reference_price", np.inf),
                             ("ATR14", np.nan), ("RSI14", -np.inf),
                             ("relative_volume", np.inf)):
            with self.subTest(field=field):
                signal = make_signal("TEST.NS", dates[0])
                signal[field] = value
                trades, _ = run([signal], dates, frame, raw)
                self.assertEqual(trades.iloc[0].status, "EXCLUDED")
                self.assertEqual(
                    trades.iloc[0].exclusion_reason,
                    f"NONFINITE_SIGNAL_FIELD:{field}",
                )

    def test_overflowed_stop_and_invalid_entry_open_are_excluded(self):
        dates, frame, raw = make_market()
        signal = make_signal("TEST.NS", dates[0], atr=1e308)
        trades, _ = run([signal], dates, frame, raw)
        self.assertEqual(trades.iloc[0].status, "EXCLUDED")
        self.assertEqual(trades.iloc[0].exclusion_reason, "INVALID_STOP_LOSS")

        dates, frame, raw = make_market()
        raw[dates[1]]["Open"] = np.inf
        trades, _ = run([make_signal("TEST.NS", dates[0])], dates, frame, raw)
        self.assertEqual(trades.iloc[0].status, "EXCLUDED")
        self.assertEqual(
            trades.iloc[0].exclusion_reason,
            "INVALID_OPEN_ON_IMMEDIATE_NEXT_NSE_SESSION",
        )

    def test_nonfinite_entry_fill_is_excluded(self):
        dates, frame, raw = make_market()
        frame.loc[1, ["Open", "High"]] = 1e308
        raw[dates[1]]["Open"] = 1e308
        raw[dates[1]]["High"] = 1e308

        trades, _ = run(
            [make_signal("TEST.NS", dates[0])], dates, frame, raw,
            slippage=1e308)

        self.assertEqual(trades.iloc[0].status, "EXCLUDED")
        self.assertEqual(trades.iloc[0].exclusion_reason, "INVALID_ENTRY_FILL")


if __name__ == "__main__":
    unittest.main()
