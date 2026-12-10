# Phase 3.1 — Independent backtest audit

**Scope:** Read-only review of the Phase 3 source, generated six-run reports, normalized-data validation, and existing tests. No existing file or historical data was changed. The only artifact from this audit is this report.

**Overall: WARNING.** The timing, sizing, and core ledger mechanics are internally coherent and the targeted tests pass. The historical performance figures remain provisional: adjusted-price history is not independently verified, missing-bar exits can be delayed, there is notable stock concentration, and the backtest does not report average trade return. No profitability conclusion is supported by this audit.

## Audit status

| Area | Status | Finding |
|---|---|---|
| Look-ahead and signal timing | **PASS / WARNING** | Indicators and signal dates are causal in the code inspected; yfinance back-adjusted prices cannot be independently verified and may embed later corporate actions. |
| Execution | **PASS / WARNING** | Next-session entry and the configured stop/exit ordering are implemented and tested. Missing/zero-volume bars prevent fills and can delay exits. |
| Position sizing | **PASS / WARNING** | Integer sizing includes estimated round-trip costs and slippage, risk, available cash, reserve, and position limits. Realized gap losses can exceed the planned risk. |
| Portfolio accounting | **PASS** | Cash plus marked holdings equals reported equity for all six runs; realized and unrealized P&L reconcile exactly. |
| Transaction costs | **PASS / WARNING** | The configured statutory/broker proxy components and ₹15.34 DP treatment are applied as specified; this is a uniform illustrative schedule, not historical rates. |
| Performance metrics | **PASS / WARNING** | CAGR, win rate, profit factor, drawdown, exposure, and cash utilization calculations are internally consistent. Average trade return percentage is absent. |
| Report reconciliation | **PASS** | Six trade ledgers reconcile to their equity curves within CSV precision. |
| Robustness | **WARNING** | Results differ by stop width and year; realized P&L is concentrated in a few names. Market-regime testing is limited to calendar-year Nifty comparison. |
| Data-quality impact | **WARNING** | Ten symbols are excluded for insufficient history and four symbols carry significant-gap review flags. One flagged symbol, FORCEMOT.NS, contributes substantial simulated profits in some runs. |

## 1. Look-ahead bias

**Status: PASS for code timing; WARNING for price-history provenance.**

- `strategies/common.py:86-125` calculates EMA, RSI, MACD, relative volume, ATR, and the prior high on observations through the row being signaled. The 20-session high uses `High.shift(1).rolling(...)` (`common.py:124-125`), so the signal day's high is excluded. Relative volume compares today's volume with a rolling average shifted to prior sessions (`common.py:110-112`). ATR uses the current completed bar's high/low and prior close (`common.py:114-123`), which is available at that day's close.
- `strategies/breakout.py:11-20` and `strategies/pullback.py:11-19` evaluate the completed signal-session candle. The Nifty filter joins by exact date without filling missing index dates (`common.py:138-148`). `backtest/engine.py:47-105` loads the processed dataset and calls the Phase 2 signal engines; it does not use raw history as a signal source.
- `backtest/portfolio.py:84-117` chooses the immediately following NSE calendar date for execution. `portfolio.py:119-121` ranks by RSI descending, relative volume descending, then symbol ascending; the code documents that Phase 2 supplies no strategy score.
- The adjusted OHLC provenance is a material unresolved issue. The normalized files say `auto_adjust_requested_unverified`, and `nse_data_policy.md` and `backtest_summary.md` state that adjustment history is not independently verified. Back-adjusting old bars for later splits/dividends can change historical signal, stop, and fill values. The stored files do not provide raw close, adjustment factors, or a corporate-action ledger to independently test this. This is not proof of a code-level future-data leak, but it prevents claiming that all historical input prices were known/usable as represented at each past date. Reported returns may be materially affected; the size and direction cannot be established from these files alone.

**Recommendation:** obtain an auditable raw-price and corporate-action series (or point-in-time adjusted series), retain adjustment factors/actions, then rerun all signal and execution calculations. Keep this limitation prominent until then.

## 2. Execution and missing sessions

**Status: PASS / WARNING.**

- Entry preflight resolves the next date in the NSE calendar and rejects a missing, invalid, or zero-volume stock bar on that exact date; it never defers entry (`backtest/portfolio.py:84-117`). Entries fill at that session's Open with adverse configured slippage (`portfolio.py:285-305`).
- The event order is gap-stop at Open, scheduled technical exit at Open, pending delayed time exit, then intraday stop (`portfolio.py:245-283`, `358-375`). Gap stops execute using the worse Open (`backtest/execution.py:15-19`); intraday touches execute at the stop (`execution.py:22-25`). A technical condition at Close schedules the next session (`portfolio.py:377-407`). Stop-before-technical priority is tested.
- The 80-session counter starts with the entry session as session one (`portfolio.py:329-332`). If expiry has no executable stock bar, the position remains pending until a subsequent executable Open and the delay is recorded (`portfolio.py:253-267`, `279-283`, `377-399`).
- Missing and zero-volume dates are counted but do not generate fills (`portfolio.py:252-267`, `358-366`). The equity curve carries the prior close through missing dates and reports stale marks (documented at `backtest_summary.md`, execution assumptions). Consequently, a stop or technical exit that would have occurred during a missing bar is unobservable. The exit can be delayed; stale marks can temporarily understate volatility and drawdown. Four significant-gap warnings appear in each run, including FORCEMOT.NS with 45 missing calendar sessions within its file coverage (`normalized_data_validation.csv`).
- A zero-volume bar can still be used for a valid price mark or close-time technical check per the report's stated policy, while it cannot be used for execution. That distinction is explicit, but means a technical exit generated on a zero-volume day may only execute on a later executable date.

**Recommendation:** keep delayed-exit and stale-mark counts visible in primary results, and perform a sensitivity run that excludes significant-gap symbols. Do not infer what happened inside absent bars.

## 3. Position sizing and limits

**Status: PASS / WARNING.**

- Risk budget is 1% of marked equity at the entry Open (`portfolio.py:309-313`). Round-trip sizing tests integer quantities and checks expected stop loss plus both-side slippage and estimated fees (`portfolio.py:125-153`; `backtest/costs.py:40-46`). Cash budget is actual cash less 10% of current marked equity (`portfolio.py:311`); buy fees are included before the cash limit is accepted (`portfolio.py:138-142`, `321-327`).
- Maximum 10 positions and same-stock duplicate prevention are applied before sizing (`portfolio.py:287-295`). The six outputs show maximum exposure between 91.3% and 92.9%, consistent with the reserve constraint in this simulation; this ratio is marked market value/equity, while the report separately defines cash utilization as market value/initial capital.
- Quantities are converted to integers in the binary search and stored as integer shares (`portfolio.py:132-153`, `332-336`). Targeted tests cover risk after costs, cash reserve, maximum positions, ranking, duplicates, and entry timing.
- The 1% amount is an estimated stop risk, not a guaranteed maximum loss. A gap below the stop fills at the Open, potentially far below the stop, and actual liquidity/market impact is not modeled. Thus realized losses can exceed 1% of equity.

**Recommendation:** label 1% as planned stop risk. Add stress tests for gap-loss distributions and realistic liquidity/market impact before using results for sizing decisions.

## 4. Portfolio accounting and reconciliation

**Status: PASS.**

Independent recomputation from all six `*_trades.csv` and `*_equity.csv` files found zero difference (within six-decimal output precision) for both identities:

1. Final equity = final cash + final market value.
2. Final equity = initial ₹10,00,000 + closed-trade realized net P&L + open-position unrealized P&L.

| Run | Final equity | Realized P&L | Unrealized P&L | Open positions |
|---|---:|---:|---:|---:|
| Breakout 1.5× | ₹15,07,501 | ₹4,99,299 | ₹8,202 | 8 |
| Breakout 2× | ₹19,35,330 | ₹9,22,106 | ₹13,224 | 10 |
| Breakout 2.5× | ₹22,76,620 | ₹12,16,268 | ₹60,351 | 10 |
| Pullback 1.5× | ₹14,64,479 | ₹4,48,725 | ₹15,753 | 3 |
| Pullback 2× | ₹18,80,737 | ₹8,66,828 | ₹13,910 | 3 |
| Pullback 2.5× | ₹21,53,955 | ₹11,41,144 | ₹12,811 | 3 |

The difference between realized profit and marked equity is the open-position unrealized P&L, not a reconciliation error. Open trades remain marked at the last available close and final equity does not deduct hypothetical future exit costs; that policy is disclosed in `backtest_summary.md`. This may slightly overstate liquidatable end equity, especially if the price is stale or the position incurs selling costs.

`portfolio.py:203-239` deducts sell proceeds' fees and computes realized net P&L including entry/exit slippage and costs. Daily equity is cash plus market value, with cumulative realized and unrealized columns and peak-to-trough drawdown (`portfolio.py:409-465`). Independently, all six final equity identities reconcile to the trade ledgers exactly.

## 5. Transaction costs

**Status: PASS / WARNING.**

`backtest/costs.py:15-37` applies brokerage, STT, exchange transaction charges, SEBI fee, buy stamp duty, GST on brokerage/exchange/SEBI, and a per-scrip selling-day DP charge. `config.py:10-19` sets default brokerage to zero, STT 0.10% each side, exchange 0.00307% each side, SEBI ₹10/crore each side, buy stamp duty 0.015%, GST 18%, and DP ₹15.34 per selling scrip/day including GST. GST is not applied again to DP. The cost test covering DP/GST treatment passes.

The report correctly labels the schedule as a current illustrative proxy applied uniformly over 2021–2026 (`backtest_summary.md`, “Cost model”). Total transaction charges reported range from about ₹61,201 to ₹77,252; reported brokerage is ₹0 and slippage cost ranges from about ₹26,239 to ₹33,316. Fees therefore lower results, but the historical cost schedule and slippage are not reconstructed point-in-time. Brokerage of zero matches the configured delivery proxy; different brokers/products or charges over time would change results. Slippage is a fixed 5 basis points per side and does not model market impact, liquidity, partial fills, or price bands.

**Recommendation:** preserve this as an assumption, not a historical fee fact. Add sensitivity cases for higher slippage and alternate broker fees; avoid presenting the current schedule as a verified broker statement.

## 6. Performance metric review

**Status: PASS / WARNING.**

- CAGR uses elapsed calendar days from the first to last equity observation and annualizes the initial-to-final marked equity (`backtest/reporting.py:18-22`). Net return uses final marked equity (`reporting.py:29-35`).
- Win rate and profit factor use closed trades' realized net P&L (`reporting.py:11-17`, `36-42`); open positions are excluded from win/loss counts. Maximum drawdown is the minimum daily drawdown field (`reporting.py:27`, `43`). Exposure and cash utilization are averages of daily equity-curve fields (`reporting.py:47-49`). These definitions are internally consistent with the output.
- **Requested average trade return is missing.** The output gives average P&L in rupees but no average or distribution of return per trade (`reporting.py:39-42`). P&L-weighted comparison alone can obscure differences in capital committed and holding duration.
- Drawdown uses marked daily equity; during missing stock sessions the last close is carried. This is a valid disclosed convention but may suppress interim drawdowns through gaps. Ending open-position equity also excludes hypothetical exit fees.

**Recommendation:** add per-trade net return on a clearly defined denominator (entry notional or allocated risk), plus median and percentile returns. Keep the rupee average and state the denominator explicitly.

## 7. Robustness and concentration

**Status: WARNING.**

The generated `strategy_comparison.csv` shows positive full-period marked returns in all six runs, but results vary substantially with stop width: breakout return ranges from 50.75% at 1.5× ATR to 127.66% at 2.5×; pullback ranges from 46.45% to 115.40%. Maximum drawdown ranges from −21.75% to −12.43% for breakout and −17.54% to −8.67% for pullback. These are in-sample historical outputs and do not establish future profitability.

Independent calendar-year return estimates from the equity curves and processed NIFTY50 index are below. 2021 is the initial partial period (backtest starts 6 Dec); 2026 ends 4 Dec and is year-to-date. Year figures are not a substitute for a dedicated market-regime study.

| Calendar year | Nifty 50 price return | Breakout 2× equity return | Pullback 2× equity return |
|---|---:|---:|---:|
| 2022 | +4.3% | +2.7% | −6.2% |
| 2023 | +20.0% | +41.1% | +57.6% |
| 2024 | +8.8% | +15.2% | +13.4% |
| 2025 | +10.5% | +13.8% | +16.3% |
| 2026 to 4 Dec | −1.6% | +1.9% | −3.5% |

Concentration in closed-trade realized P&L is substantial. For ATR 2×, breakout's top five contributors are CUPID.NS, HINDZINC.NS, ANANDRATHI.NS, MAZDOCK.NS, and ITI.NS; together they contribute approximately 93% of net realized P&L, with CUPID alone about 32%. Pullback's top five are THANGAMAYL.NS, FORCEMOT.NS, HAVELLS.NS, APLAPOLLO.NS, and JSL.NS; together about 73%, with THANGAMAYL about 24%. At ATR 1.5×, the top stock contributes about 47% of breakout realized net P&L and about 52% of pullback realized net P&L. Contributions over 100% of net P&L mean other trades offset some of those gains.

**Recommendation:** report per-year and per-symbol attribution for every run, and test historical constituents, different market periods, and leave-one-stock-out results. Current-universe survivorship bias is disclosed in `backtest_summary.md`; it can make the reported historical results optimistic.

## 8. Data exclusions and their potential impact

**Status: WARNING.**

- Each run records ten symbols with fewer than 252 valid observations as data exclusions: BHARATCOAL.NS (216), CLEANMAX.NS (187), CMPDI.NS (169), FRACTAL.NS (197), ICICIAMC.NS (235), MEESHO.NS (242), VAML.NS (119), VEDPOWER.NS (119), VISL.NS (119), and VOGL.NS (119). They are correctly barred from signals under the minimum-history policy. Their dates and row counts are in `normalized_data_validation.csv`; recent listings explain much of this, but the report does not separately prove listing date versus source coverage for each name.
- Significant-gap warnings: AEGISLOG.NS (5 missing calendar sessions), FORCEMOT.NS (45), PVRINOX.NS (5), and RRKABEL.NS (6), based on `normalized_data_validation.csv`. These are warnings, not automatic exclusions. Their trades remain eligible if signal/entry bars are valid; during a position, absent sessions can delay exits and use stale marks.
- This distinction is material: FORCEMOT.NS contributes approximately ₹1.33 lakh realized in pullback ATR 2× (about 15% of that run's net realized P&L), and ₹1.62 lakh in pullback ATR 2.5× (about 14%). It loses about ₹13,932 in breakout ATR 2× but contributes about ₹77,372 in breakout ATR 2.5×. Thus a symbol with 45 missing in-coverage sessions contributes materially to some results. PVRINOX and RRKABEL contributions are smaller in the runs reviewed. The net effect of excluding these names cannot be inferred without rerunning the simulation; because absent data may change both exits and subsequent cash/position availability, simply subtracting their P&L is not a valid counterfactual.
- The trade ledgers preserve explicit `DATA_EXCLUSION`, `DATA_QUALITY_WARNING`, and rejected-signal records. The reports show 10 data exclusions and four warnings per run; no evidence was found that these categories were silently omitted.

**Recommendation:** run an explicitly labeled sensitivity excluding all four significant-gap names and compare trade counts, ending equity, drawdown, and exposures. Resolve FORCEMOT.NS coverage before relying on the affected runs.

## 9. Test results and discovered issues

**Targeted tests: PASS.** Existing offline tests run without modification:

- `test_nse_backtest.py`: 17 passed.
- `test_strategy_signals.py`: 6 passed.
- `test_normalization.py`: 5 passed.

**Full existing suite: WARNING, 347 passed / 1 failed out of 348.** `tests/test_repo.py::Repo::test_root_matches_the_reel` expects the original US-only repository root listing and fails because `nse-trader` and `trader` are now present. This is the previously observed repository-layout incompatibility; no original US test was changed. `pytest` was unavailable in the environment (`pytest` executable and Python module absent), so the suite was run with `python -m unittest discover -s tests -v`.

### Corrections recommended before treating performance as decision-grade

1. Verify point-in-time price adjustments/corporate actions and rerun on auditable inputs.
2. Add explicit per-trade return metrics and year/stock attribution to the generated outputs.
3. Quantify robustness to significant-gap stock exclusions, particularly FORCEMOT.NS.
4. Add sensitivity for stale-price drawdowns, end-of-test exit costs, and higher slippage/market impact.
5. Keep survivorship bias, cost-proxy, gap-fill, and open-position limitations attached to every performance presentation.

No implementation changes or historical file modifications were made as part of this audit.
