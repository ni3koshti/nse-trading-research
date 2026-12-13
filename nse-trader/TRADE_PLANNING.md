# Phase 4 Trade Planning and Realistic Backtesting

## Existing engines reused

Phase 4 reuses:

- `backtest/portfolio.py` for D+1 execution and portfolio simulation.
- `backtest/execution.py` for stop and fill helpers.
- `backtest/costs.py` for Indian delivery-cost estimates.
- `backtest/walk_forward.py` for development, validation and holdout periods.
- `backtest/reporting.py` for trade and equity reports.

No new trading engine or order-placement interface was added.

## Trade-plan model

`trade_planning.py` creates a proposed long-only trade plan:

- Entry reference: next NSE Open in backtests.
- Stop:
  - `ATR`: entry minus ATR × multiplier.
  - `SWING_LOW`: the configured recent swing low.
  - `EMA20`: EMA20.
  - `BREAKOUT_LEVEL`: prior breakout level.
- Target:
  - entry plus initial R × 1.5, 2 or 2.5.
- Position size:
  - integer shares.
  - bounded by cash, cash reserve, 1% default risk, maximum position,
    sector exposure and open-risk controls.

Trade plans are not orders.

## Execution assumptions

The existing simulator:

- Generates signals from completed sessions.
- Executes only at the immediately following valid NSE session Open.
- Never fills at the signal candle close.
- Rejects missing, invalid or zero-volume execution bars.
- Fills opening gaps below a stop at the worse Open.
- Fills opening gaps through target at the target gap Open.
- Marks same-day stop/target ambiguity as `STOP_TARGET_AMBIGUOUS` and exits at
  the stop conservatively.
- Never forward-fills missing OHLCV observations.

## Transaction costs

The existing cost proxy remains backward compatible:

- Brokerage.
- STT.
- Exchange transaction charge.
- SEBI turnover charge.
- Stamp duty.
- GST.
- Sell-side DP charge.
- Slippage.

`EffectiveCostSchedule` and `cost_for_session()` are available for future
effective-dated rate changes. No historical rate was silently changed or
invented. The existing uniform cost configuration remains the default.

## Reports

Existing trade-history CSVs and equity CSVs continue to be emitted. New target
and stop-model fields are available in trade records:

- `target_price`
- `reward_risk_multiple`
- `stop_method`

## Temporary performance check

An existing-engine check was run into a temporary directory only:

- 6 strategy/ATR run summaries.
- 2506 closed trades across those summaries.
- Latest included session: 2026-12-04.

The temporary directory was removed. No repository reports or production data
were overwritten.
