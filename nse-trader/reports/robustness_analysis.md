# Phase 3.2 - Performance attribution and robustness

## Scope and calculation definitions

Calculated from six unchanged baseline trade histories/equity curves and full-portfolio exclusion reruns through 2026-12-04 using existing simulation functions and unchanged DEFAULT_CONFIG. No engine or historical dataset was edited. Only this report and performance_attribution.csv are added.

- Net profit is final marked equity minus INR 10,00,000. Per-symbol P&L includes closed realized and open unrealized P&L.
- Top contributors are ranked by cumulative symbol P&L; contributions can exceed 100% of net profit when other names lose. Positive-stock percentage uses traded symbols only (at least one executed closed/open position).
- Trade return is closed-trade net realized P&L / entry fill notional, equal weighted per trade. Expectancy is mean net realized INR per closed trade. Win/loss ratio is average winning P&L divided by absolute average losing P&L.
- Annual equity return is year end vs prior year end; 2021 starts at initial capital and 2026 is through 2026-12-04. Annual trade statistics group by exit year.

## Baseline attribution

| Strategy | ATR | Net profit | Top 5 contribution | Top 10 contribution | Positive stocks | Ex-top-5 net | Avg / median return | Expectancy | Avg W/L |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| BREAKOUT | 1.5x | INR 507,501 | INR 630,759 (124.3%) | INR 914,175 (180.1%) | 29.0% (58/200) | INR -123,259 | -0.34% / -4.86% | INR 2,046 | 4.18 |
| BREAKOUT | 2x | INR 935,330 | INR 859,925 (91.9%) | INR 1,266,230 (135.4%) | 35.9% (65/181) | INR 75,405 | 2.70% / -5.27% | INR 4,211 | 3.61 |
| BREAKOUT | 2.5x | INR 1,276,620 | INR 841,243 (65.9%) | INR 1,207,146 (94.6%) | 42.7% (67/157) | INR 435,376 | 4.47% / -3.54% | INR 6,720 | 3.08 |
| PULLBACK | 1.5x | INR 464,479 | INR 548,927 (118.2%) | INR 821,264 (176.8%) | 29.1% (46/158) | INR -84,448 | 1.74% / -3.67% | INR 2,301 | 3.75 |
| PULLBACK | 2x | INR 880,737 | INR 635,815 (72.2%) | INR 1,009,960 (114.7%) | 29.7% (49/165) | INR 244,922 | 2.60% / -3.19% | INR 4,228 | 4.28 |
| PULLBACK | 2.5x | INR 1,153,955 | INR 620,479 (53.8%) | INR 982,631 (85.2%) | 37.5% (63/168) | INR 533,475 | 3.68% / -2.74% | INR 5,540 | 4.31 |

Top five and top ten symbol identities and contributions are listed in the CSV. Removing the top five turns both ATR 1.5x net profits negative; Breakout ATR 2x remains only modestly positive. Returns are concentrated in a small number of stocks.

## Annual results

See `performance_attribution.csv`, rows `scope=ANNUAL`, for annual ending equity, equity return, realized P&L, closed trades, win rate, average/median trade return, expectancy, and profit factor for all six runs. The annual paths vary by stop multiplier and year. Corrected annual equity returns for ATR 2x are:

| Year | Breakout ATR 2x | Pullback ATR 2x |
|---:|---:|---:|
| 2022 | +2.68% | -6.19% |
| 2023 | +41.12% | +57.62% |
| 2024 | +15.20% | +13.35% |
| 2025 | +13.76% | +16.34% |
| 2026 (partial through 2026-12-04) | +1.92% | -3.54% |

The 2026 figures are partial-year returns and are not annualized. This is descriptive, not a separate market-regime study.

## Full-portfolio exclusion reruns

| Scenario | Strategy | ATR | Baseline net | Rerun net | Change | Trades | Win rate | PF | Max DD |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| EXCLUDE_FORCEMOT | BREAKOUT | 1.5x | INR 507,501 | INR 509,764 | INR +2,264 (+0.4%) | 244 | 26.6% | 1.52 | -21.75% |
| EXCLUDE_FORCEMOT | BREAKOUT | 2x | INR 935,330 | INR 1,245,143 | INR +309,813 (+33.1%) | 212 | 34.9% | 2.06 | -13.05% |
| EXCLUDE_FORCEMOT | BREAKOUT | 2.5x | INR 1,276,620 | INR 1,295,313 | INR +18,694 (+1.5%) | 177 | 42.4% | 2.23 | -12.43% |
| EXCLUDE_FORCEMOT | PULLBACK | 1.5x | INR 464,479 | INR 464,479 | INR +0 (+0.0%) | 195 | 28.2% | 1.47 | -17.54% |
| EXCLUDE_FORCEMOT | PULLBACK | 2x | INR 880,737 | INR 698,714 | INR -182,023 (-20.7%) | 214 | 29.9% | 1.73 | -9.23% |
| EXCLUDE_FORCEMOT | PULLBACK | 2.5x | INR 1,153,955 | INR 996,742 | INR -157,213 (-13.6%) | 207 | 32.9% | 2.15 | -8.67% |
| EXCLUDE_ALL_SIGNIFICANT_GAPS | BREAKOUT | 1.5x | INR 507,501 | INR 460,435 | INR -47,066 (-9.3%) | 255 | 26.3% | 1.45 | -21.75% |
| EXCLUDE_ALL_SIGNIFICANT_GAPS | BREAKOUT | 2x | INR 935,330 | INR 1,229,002 | INR +293,672 (+31.4%) | 212 | 35.4% | 2.03 | -13.05% |
| EXCLUDE_ALL_SIGNIFICANT_GAPS | BREAKOUT | 2.5x | INR 1,276,620 | INR 1,288,402 | INR +11,782 (+0.9%) | 178 | 42.1% | 2.22 | -12.43% |
| EXCLUDE_ALL_SIGNIFICANT_GAPS | PULLBACK | 1.5x | INR 464,479 | INR 449,976 | INR -14,503 (-3.1%) | 197 | 27.4% | 1.46 | -17.54% |
| EXCLUDE_ALL_SIGNIFICANT_GAPS | PULLBACK | 2x | INR 880,737 | INR 676,908 | INR -203,829 (-23.1%) | 214 | 29.4% | 1.70 | -9.23% |
| EXCLUDE_ALL_SIGNIFICANT_GAPS | PULLBACK | 2.5x | INR 1,153,955 | INR 966,388 | INR -187,566 (-16.3%) | 214 | 31.8% | 2.07 | -8.67% |

Excluding FORCEMOT.NS does not always lower net profit because the portfolio is rerun: cash, rankings, capacity, subsequent entries, sizing, and compounding change. Breakout ATR 2x improves without the ticker even though its baseline ticker P&L is negative; Pullback ATR 2x/2.5x decline because it had been a large contributor. Removing all four significant-gap stocks lowers net profit in four reruns but raises it for Breakout ATR 2x and 2.5x; all six reruns remain net positive. This does not cure gaps in retained stocks or adjusted-price uncertainty.

## Missing-session delayed exits

Across baseline runs, 13-17 closed trades per configuration record at least one missing stock session while open (21-23 missing stock-session observations summed). The eventual P&L of these trades is INR 331,676-INR 608,072; it is descriptive and not a causal missing-data impact because most were not exited during the absent session.

Exactly one closed trade carries an explicit exit-delay flag: Pullback ATR 2.5x, 360ONE.NS, trade PULLBACK-2.5-000054. It records two missing stock sessions, a one-session technical-exit delay, and eventual net P&L INR 28,849. The other five runs record zero delayed technical/max-hold exits. No max-hold exit was delayed. The counterfactual fill and P&L cannot be computed without the missing session OHLCV. See the CSV `MISSING_SESSION_DIAGNOSTIC` rows.

## Proposed chronological walk-forward

Keep the existing signal and execution rules. Treat the six already-defined strategy/ATR combinations as the only candidate set; record choices before examining each holdout.

1. **Development, 2021-12 to 2023-12:** compare the fixed candidates and select a candidate using a prespecified metric and risk constraint. Record all comparisons and do not introduce untracked parameter searches.
2. **Validation, 2024:** use prior history for indicator warm-up but score only the validation interval under a prespecified boundary convention. Use this interval as a gate or a single candidate selection step; avoid repeated threshold tuning to fit the year. Freeze parameters and assumptions before OOS.
3. **Out-of-sample, 2025-01 to latest available 2026 session (2026-12-04):** evaluate the frozen model once. Keep pre-2025 bars only for indicator warm-up; do not optimize strategy parameters, ATR, ranking, costs, or universe policy using OOS results. Any subsequent change starts a new model version requiring a future untouched test period.

Report both reset segment returns and a continuous account path with cash/positions carried over segment boundaries. Tag trades by signal/entry cohort and identify positions crossing the boundary. Keep the OOS results sealed from model selection.

## Limitations

These exclusion scenarios are sensitivity reruns, not corrected history. They retain current-universe survivorship bias, unverified auto_adjust=True provenance, proxy costs/slippage, and missing-bar exit behavior. No real orders are placed and historical simulation does not establish future profitability.

## Phase 3.2.2 audit correction

The previous annual-results paragraph labelled a sequence from the ATR 1.5x curves as ATR 2x. That labelling was incorrect; the table above gives the ATR 2x annual equity returns reconciled to the unchanged daily equity curves. No simulation result, trade history, equity curve, strategy or parameter was changed.
