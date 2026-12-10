# Phase 3.4 - Robustness and concentration analysis

**Scope:** six unchanged baseline strategy/ATR configurations, current normalized universe, and three independent Phase 3.3 periods. The 2025-2026 retrospective holdout was previously inspected; it is not untouched out-of-sample evidence.

## Data and classification limits

Industry labels use `data/nifty500_constituents.csv:Industry (via data/nifty500_universe.csv)`. The repository snapshot contains 495 mapped universe symbols and 20 distinct industry labels; its effective date is not recorded. Labels are held fixed over the analysis and must not be interpreted as point-in-time historical sectors. The category taxonomy is documented by [NSE Industry Classification](https://betanseapi.nseindia.com/static/products-services/industry-classification) and the [NSE Nifty 500 index page](https://betanseapi.nseindia.com/static/products-services/indices-nifty500-index). Unmatched or conflicting symbols are reported as unavailable/ambiguous.

No dated historical constituent membership or delisted-security series exists in the inspected repository. Point-in-time Nifty 500 membership cannot be reconstructed; no historical constituents were inferred. A feasible future sensitivity is a coverage-stable subset rerun (exclude symbols whose usable history begins after the chosen start date), clearly described as a data-coverage sensitivity that still does not correct survivorship bias. Historical membership would require dated constituent files from NSE Indices or a vendor.

## Industry concentration

The sector CSV reports realized and ending unrealized P&L separately by industry and by full-period/walk-forward scope. The largest industry's share of positive industry P&L is its P&L divided by the sum of all positive industry P&L. The largest industry's contribution divided by net portfolio profit is a separate ratio; it is flagged as unstable when net profit is below 1% of initial capital, and as a negative denominator when net portfolio profit is negative. A small or negative net denominator can make that ratio very large, negative, or economically misleading.

| Scope | Strategy | ATR | Largest industry | Share of positive industry P&L | Largest industry / net profit | Net denominator status |
|---|---|---:|---|---:|---:|---|
| FULL_PERIOD | BREAKOUT | 1.5x | Fast Moving Consumer Goods | 28.0% | 46.1% | POSITIVE_NET_PROFIT_DENOMINATOR |
| DEVELOPMENT | BREAKOUT | 1.5x | Telecommunication | 62.1% | -176.0% | NEGATIVE_NET_PROFIT_DENOMINATOR |
| VALIDATION | BREAKOUT | 1.5x | Metals & Mining | 25.4% | 34.3% | POSITIVE_NET_PROFIT_DENOMINATOR |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 1.5x | Fast Moving Consumer Goods | 51.1% | 73.5% | POSITIVE_NET_PROFIT_DENOMINATOR |
| FULL_PERIOD | BREAKOUT | 2x | Fast Moving Consumer Goods | 21.8% | 27.6% | POSITIVE_NET_PROFIT_DENOMINATOR |
| DEVELOPMENT | BREAKOUT | 2x | Capital Goods | 28.9% | 33.7% | POSITIVE_NET_PROFIT_DENOMINATOR |
| VALIDATION | BREAKOUT | 2x | Fast Moving Consumer Goods | 29.1% | 37.0% | POSITIVE_NET_PROFIT_DENOMINATOR |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 2x | Fast Moving Consumer Goods | 34.1% | 45.3% | POSITIVE_NET_PROFIT_DENOMINATOR |
| FULL_PERIOD | BREAKOUT | 2.5x | Financial Services | 21.9% | 24.9% | POSITIVE_NET_PROFIT_DENOMINATOR |
| DEVELOPMENT | BREAKOUT | 2.5x | Automobile and Auto Components | 30.1% | 33.3% | POSITIVE_NET_PROFIT_DENOMINATOR |
| VALIDATION | BREAKOUT | 2.5x | Automobile and Auto Components | 34.6% | 52.9% | POSITIVE_NET_PROFIT_DENOMINATOR |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 2.5x | Fast Moving Consumer Goods | 28.9% | 43.0% | POSITIVE_NET_PROFIT_DENOMINATOR |
| FULL_PERIOD | PULLBACK | 1.5x | Capital Goods | 36.6% | 60.8% | POSITIVE_NET_PROFIT_DENOMINATOR |
| DEVELOPMENT | PULLBACK | 1.5x | Consumer Durables | 51.2% | 82.2% | POSITIVE_NET_PROFIT_DENOMINATOR |
| VALIDATION | PULLBACK | 1.5x | Consumer Durables | 49.7% | -4999.1% | SMALL_NET_DENOMINATOR |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 1.5x | Capital Goods | 47.1% | 90.6% | POSITIVE_NET_PROFIT_DENOMINATOR |
| FULL_PERIOD | PULLBACK | 2x | Consumer Durables | 27.3% | 34.4% | POSITIVE_NET_PROFIT_DENOMINATOR |
| DEVELOPMENT | PULLBACK | 2x | Consumer Durables | 33.7% | 43.6% | POSITIVE_NET_PROFIT_DENOMINATOR |
| VALIDATION | PULLBACK | 2x | Automobile and Auto Components | 38.4% | 88.6% | POSITIVE_NET_PROFIT_DENOMINATOR |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 2x | Capital Goods | 40.4% | 74.9% | POSITIVE_NET_PROFIT_DENOMINATOR |
| FULL_PERIOD | PULLBACK | 2.5x | Capital Goods | 26.1% | 29.3% | POSITIVE_NET_PROFIT_DENOMINATOR |
| DEVELOPMENT | PULLBACK | 2.5x | Consumer Durables | 25.1% | 30.1% | POSITIVE_NET_PROFIT_DENOMINATOR |
| VALIDATION | PULLBACK | 2.5x | Automobile and Auto Components | 41.5% | 66.0% | POSITIVE_NET_PROFIT_DENOMINATOR |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 2.5x | Capital Goods | 47.2% | 68.0% | POSITIVE_NET_PROFIT_DENOMINATOR |

Industry attribution contains 0 unmatched/ambiguous stock-scope observations (details in CSV).

## Stock concentration and exclusion reruns

`stock_concentration.csv` contains full-period and walk-forward ranked contributors, calendar-year realized-only rankings, full portfolio exclusion reruns, and repeated top-contributor counts. Calendar-year rows rank realized P&L by exit year; they do not represent annual marked-equity contribution. Reruns remove all signals for the selected baseline top five or top ten symbols, then resimulate with the unchanged defaults: INR 10,00,000 starting cash, 1% equity risk, 10 positions maximum, 10% cash reserve, 80-session maximum holding, current default cost schedule and 5 bps per-side slippage. Ranking, sizing and all entry/exit rules use the existing simulator. Excluded symbols are checked against every executed position. Baseline rows remain read-only.

| Scope | Strategy | ATR | Excluded top K | Baseline entries / closed | Rerun entries / closed | Baseline return | Rerun return | Baseline / rerun max DD | Excluded symbol check |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| FULL_PERIOD | BREAKOUT | 1.5x | 5.0 | 252.0 / 244.0 | 283.0 / 273.0 | 50.75% | -10.69% | -21.75% / -25.12% | PASS |
| FULL_PERIOD | BREAKOUT | 1.5x | 10.0 | 252.0 / 244.0 | 306.0 / 297.0 | 50.75% | -20.47% | -21.75% / -27.57% | PASS |
| DEVELOPMENT | BREAKOUT | 1.5x | 5.0 | 96.0 / 86.0 | 103.0 / 93.0 | -6.46% | -8.68% | -21.75% / -21.55% | PASS |
| DEVELOPMENT | BREAKOUT | 1.5x | 10.0 | 96.0 / 86.0 | 96.0 / 87.0 | -6.46% | -9.29% | -21.75% / -22.62% | PASS |
| VALIDATION | BREAKOUT | 1.5x | 5.0 | 83.0 / 82.0 | 94.0 / 94.0 | 31.62% | -10.27% | -14.19% / -21.98% | PASS |
| VALIDATION | BREAKOUT | 1.5x | 10.0 | 83.0 / 82.0 | 93.0 / 93.0 | 31.62% | -10.07% | -14.19% / -18.03% | PASS |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 1.5x | 5.0 | 98.0 / 90.0 | 116.0 / 107.0 | 24.46% | -9.34% | -10.13% / -21.48% | PASS |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 1.5x | 10.0 | 98.0 / 90.0 | 119.0 / 110.0 | 24.46% | -6.87% | -10.13% / -22.24% | PASS |
| FULL_PERIOD | BREAKOUT | 2x | 5.0 | 229.0 / 219.0 | 234.0 / 224.0 | 93.53% | 37.41% | -13.90% / -13.05% | PASS |
| FULL_PERIOD | BREAKOUT | 2x | 10.0 | 229.0 / 219.0 | 244.0 / 234.0 | 93.53% | 6.92% | -13.90% / -18.25% | PASS |
| DEVELOPMENT | BREAKOUT | 2x | 5.0 | 78.0 / 68.0 | 81.0 / 71.0 | 44.90% | 5.26% | -13.05% / -18.25% | PASS |
| DEVELOPMENT | BREAKOUT | 2x | 10.0 | 78.0 / 68.0 | 76.0 / 66.0 | 44.90% | 6.91% | -13.05% / -18.27% | PASS |
| VALIDATION | BREAKOUT | 2x | 5.0 | 71.0 / 70.0 | 80.0 / 80.0 | 26.15% | -10.79% | -10.85% / -16.81% | PASS |
| VALIDATION | BREAKOUT | 2x | 10.0 | 71.0 / 70.0 | 90.0 / 90.0 | 26.15% | -15.27% | -10.85% / -20.80% | PASS |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 2x | 5.0 | 88.0 / 78.0 | 89.0 / 79.0 | 25.53% | 4.70% | -11.07% / -9.84% | PASS |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 2x | 10.0 | 88.0 / 78.0 | 96.0 / 86.0 | 25.53% | -9.53% | -11.07% / -19.50% | PASS |
| FULL_PERIOD | BREAKOUT | 2.5x | 5.0 | 191.0 / 181.0 | 199.0 / 189.0 | 127.66% | 56.55% | -12.43% / -17.08% | PASS |
| FULL_PERIOD | BREAKOUT | 2.5x | 10.0 | 191.0 / 181.0 | 215.0 / 205.0 | 127.66% | 22.73% | -12.43% / -22.15% | PASS |
| DEVELOPMENT | BREAKOUT | 2.5x | 5.0 | 69.0 / 59.0 | 71.0 / 62.0 | 42.14% | 18.70% | -12.43% / -16.98% | PASS |
| DEVELOPMENT | BREAKOUT | 2.5x | 10.0 | 69.0 / 59.0 | 74.0 / 64.0 | 42.14% | 9.13% | -12.43% / -16.89% | PASS |
| VALIDATION | BREAKOUT | 2.5x | 5.0 | 65.0 / 64.0 | 71.0 / 70.0 | 12.43% | 3.03% | -10.67% / -11.77% | PASS |
| VALIDATION | BREAKOUT | 2.5x | 10.0 | 65.0 / 64.0 | 72.0 / 72.0 | 12.43% | -13.48% | -10.67% / -18.30% | PASS |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 2.5x | 5.0 | 75.0 / 65.0 | 84.0 / 74.0 | 19.88% | -6.08% | -9.33% / -18.38% | PASS |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 2.5x | 10.0 | 75.0 / 65.0 | 84.0 / 75.0 | 19.88% | -0.64% | -9.33% / -13.73% | PASS |
| FULL_PERIOD | PULLBACK | 1.5x | 5.0 | 198.0 / 195.0 | 212.0 / 209.0 | 46.45% | -4.98% | -17.54% / -23.70% | PASS |
| FULL_PERIOD | PULLBACK | 1.5x | 10.0 | 198.0 / 195.0 | 212.0 / 209.0 | 46.45% | -17.80% | -17.54% / -24.55% | PASS |
| DEVELOPMENT | PULLBACK | 1.5x | 5.0 | 57.0 / 47.0 | 61.0 / 53.0 | 28.34% | -6.06% | -11.70% / -14.98% | PASS |
| DEVELOPMENT | PULLBACK | 1.5x | 10.0 | 57.0 / 47.0 | 60.0 / 53.0 | 28.34% | -5.15% | -11.70% / -18.46% | PASS |
| VALIDATION | PULLBACK | 1.5x | 5.0 | 72.0 / 72.0 | 85.0 / 85.0 | -0.21% | -0.98% | -9.37% / -21.07% | PASS |
| VALIDATION | PULLBACK | 1.5x | 10.0 | 72.0 / 72.0 | 88.0 / 88.0 | -0.21% | 10.31% | -9.37% / -15.67% | PASS |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 1.5x | 5.0 | 73.0 / 70.0 | 80.0 / 77.0 | 13.33% | -3.71% | -9.67% / -12.78% | PASS |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 1.5x | 10.0 | 73.0 / 70.0 | 76.0 / 74.0 | 13.33% | -8.94% | -9.67% / -15.14% | PASS |
| FULL_PERIOD | PULLBACK | 2x | 5.0 | 208.0 / 205.0 | 226.0 / 223.0 | 88.07% | 23.17% | -9.23% / -12.35% | PASS |
| FULL_PERIOD | PULLBACK | 2x | 10.0 | 208.0 / 205.0 | 230.0 / 227.0 | 88.07% | 0.38% | -9.23% / -18.06% | PASS |
| DEVELOPMENT | PULLBACK | 2x | 5.0 | 59.0 / 50.0 | 66.0 / 57.0 | 47.86% | 8.08% | -9.23% / -11.05% | PASS |
| DEVELOPMENT | PULLBACK | 2x | 10.0 | 59.0 / 50.0 | 66.0 / 58.0 | 47.86% | -1.45% | -9.23% / -11.59% | PASS |
| VALIDATION | PULLBACK | 2x | 5.0 | 70.0 / 70.0 | 86.0 / 86.0 | 15.08% | -12.83% | -10.21% / -20.60% | PASS |
| VALIDATION | PULLBACK | 2x | 10.0 | 70.0 / 70.0 | 96.0 / 96.0 | 15.08% | -16.02% | -10.21% / -18.52% | PASS |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 2x | 5.0 | 81.0 / 78.0 | 85.0 / 82.0 | 11.71% | -6.47% | -7.80% / -15.57% | PASS |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 2x | 10.0 | 81.0 / 78.0 | 89.0 / 86.0 | 11.71% | -17.02% | -7.80% / -21.45% | PASS |
| FULL_PERIOD | PULLBACK | 2.5x | 5.0 | 209.0 / 206.0 | 217.0 / 214.0 | 115.40% | 44.50% | -8.67% / -10.44% | PASS |
| FULL_PERIOD | PULLBACK | 2.5x | 10.0 | 209.0 / 206.0 | 233.0 / 230.0 | 115.40% | 25.16% | -8.67% / -11.03% | PASS |
| DEVELOPMENT | PULLBACK | 2.5x | 5.0 | 64.0 / 54.0 | 69.0 / 59.0 | 55.92% | 23.50% | -8.67% / -9.30% | PASS |
| DEVELOPMENT | PULLBACK | 2.5x | 10.0 | 64.0 / 54.0 | 70.0 / 60.0 | 55.92% | -1.92% | -8.67% / -11.03% | PASS |
| VALIDATION | PULLBACK | 2.5x | 5.0 | 69.0 / 69.0 | 83.0 / 83.0 | 24.40% | -5.16% | -8.17% / -13.94% | PASS |
| VALIDATION | PULLBACK | 2.5x | 10.0 | 69.0 / 69.0 | 83.0 / 83.0 | 24.40% | -4.42% | -8.17% / -12.77% | PASS |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 2.5x | 5.0 | 79.0 / 76.0 | 94.0 / 91.0 | 14.58% | -2.70% | -7.90% / -11.49% | PASS |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 2.5x | 10.0 | 79.0 / 76.0 | 102.0 / 99.0 | 14.58% | -11.40% | -7.90% / -14.36% | PASS |

Subtraction-only profit estimates and full-portfolio rerun results are different measures. The subtraction field is included in the CSV for each exclusion scenario; reruns can change candidate ranking, cash, position capacity, subsequent entries and compounding. These contributor exclusions are retrospective diagnostics, not out-of-sample tests.

Repeated symbols are ranked by appearances in the top five and top ten across the full-period baseline and three period-reset baselines; see `REPEATED_TOP_CONTRIBUTOR` rows in the CSV.

## Market regimes and exposure

Regime rule (fixed before inspecting results): At close t: bullish if NIFTY50 Close > trailing 200-session EMA and EMA200(t) > EMA200(t-20); bearish if both inequalities reverse; otherwise sideways. Requires 220 valid closes. Entry regime is the prior valid NIFTY close known at the entry Open.

Daily holding-regime rows classify the Nifty 50 at the same session close and report the daily marked-equity change, average invested market value and percentage of sessions with open positions. Entry-date regime rows classify each position using the latest valid Nifty close before its entry Open, then report closed-trade statistics by entry cohort. These two views answer different questions and are not combined. Early sessions without 220 valid Nifty closes are unclassified. Since both strategies also apply a short-term bullish Nifty signal filter, bearish/sideways signal or entry cohorts may be small or empty; sample counts are essential.

| Scope | Strategy | ATR | Regime | Sessions | Daily marked P&L | Avg invested capital | Sessions with open positions |
|---|---|---:|---|---:|---:|---:|---:|
| FULL_PERIOD | BREAKOUT | 1.5x | BEARISH | 213.0 | INR 19,342 | INR 322,383 | 37.1% |
| FULL_PERIOD | BREAKOUT | 1.5x | BULLISH | 720.0 | INR 472,317 | INR 755,807 | 94.9% |
| FULL_PERIOD | BREAKOUT | 1.5x | SIDEWAYS | 83.0 | INR 15,841 | INR 421,295 | 57.8% |
| FULL_PERIOD | BREAKOUT | 1.5x | UNCLASSIFIED_WARMUP | 223.0 | INR 0 | INR 11,088 | 1.8% |
| DEVELOPMENT | BREAKOUT | 1.5x | BEARISH | 14.0 | INR -27 | INR 47 | 64.3% |
| DEVELOPMENT | BREAKOUT | 1.5x | BULLISH | 255.0 | INR -54,361 | INR 540,883 | 87.1% |
| DEVELOPMENT | BREAKOUT | 1.5x | SIDEWAYS | 25.0 | INR -10,169 | INR 23,874 | 48.0% |
| DEVELOPMENT | BREAKOUT | 1.5x | UNCLASSIFIED_WARMUP | 220.0 | INR 0 | INR 920 | 0.5% |
| VALIDATION | BREAKOUT | 1.5x | BULLISH | 240.0 | INR 321,461 | INR 926,942 | 99.6% |
| VALIDATION | BREAKOUT | 1.5x | SIDEWAYS | 6.0 | INR -5,236 | INR 363,845 | 100.0% |
| VALIDATION | BREAKOUT | 1.5x | UNCLASSIFIED_WARMUP | 2.0 | INR 0 | INR 1,069,177 | 100.0% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 1.5x | BEARISH | 199.0 | INR 15,854 | INR 284,808 | 35.2% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 1.5x | BULLISH | 225.0 | INR 191,782 | INR 816,456 | 95.1% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 1.5x | SIDEWAYS | 52.0 | INR 36,975 | INR 512,385 | 55.8% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 1.5x | UNCLASSIFIED_WARMUP | 1.0 | INR 0 | INR 365,040 | 100.0% |
| FULL_PERIOD | BREAKOUT | 2x | BEARISH | 213.0 | INR -52,456 | INR 421,885 | 40.4% |
| FULL_PERIOD | BREAKOUT | 2x | BULLISH | 720.0 | INR 1,006,128 | INR 1,091,411 | 95.4% |
| FULL_PERIOD | BREAKOUT | 2x | SIDEWAYS | 83.0 | INR -18,342 | INR 591,913 | 71.1% |
| FULL_PERIOD | BREAKOUT | 2x | UNCLASSIFIED_WARMUP | 223.0 | INR 0 | INR 14,640 | 1.8% |
| DEVELOPMENT | BREAKOUT | 2x | BEARISH | 14.0 | INR -27 | INR 47 | 64.3% |
| DEVELOPMENT | BREAKOUT | 2x | BULLISH | 255.0 | INR 458,581 | INR 753,217 | 87.1% |
| DEVELOPMENT | BREAKOUT | 2x | SIDEWAYS | 25.0 | INR -9,534 | INR 32,930 | 48.0% |
| DEVELOPMENT | BREAKOUT | 2x | UNCLASSIFIED_WARMUP | 220.0 | INR 0 | INR 977 | 0.5% |
| VALIDATION | BREAKOUT | 2x | BULLISH | 240.0 | INR 254,897 | INR 908,175 | 99.6% |
| VALIDATION | BREAKOUT | 2x | SIDEWAYS | 6.0 | INR 6,601 | INR 273,665 | 100.0% |
| VALIDATION | BREAKOUT | 2x | UNCLASSIFIED_WARMUP | 2.0 | INR 0 | INR 1,010,153 | 100.0% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 2x | BEARISH | 199.0 | INR -32,641 | INR 291,792 | 38.7% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 2x | BULLISH | 225.0 | INR 256,132 | INR 824,143 | 98.2% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 2x | SIDEWAYS | 52.0 | INR 31,845 | INR 555,637 | 69.2% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 2x | UNCLASSIFIED_WARMUP | 1.0 | INR 0 | INR 276,120 | 100.0% |
| FULL_PERIOD | BREAKOUT | 2.5x | BEARISH | 213.0 | INR -62,836 | INR 426,652 | 33.3% |
| FULL_PERIOD | BREAKOUT | 2.5x | BULLISH | 720.0 | INR 1,346,087 | INR 1,205,538 | 95.4% |
| FULL_PERIOD | BREAKOUT | 2.5x | SIDEWAYS | 83.0 | INR -6,631 | INR 624,000 | 66.3% |
| FULL_PERIOD | BREAKOUT | 2.5x | UNCLASSIFIED_WARMUP | 223.0 | INR 0 | INR 15,533 | 1.8% |
| DEVELOPMENT | BREAKOUT | 2.5x | BEARISH | 14.0 | INR -6,506 | INR 4,851 | 7.1% |
| DEVELOPMENT | BREAKOUT | 2.5x | BULLISH | 255.0 | INR 445,807 | INR 754,889 | 87.1% |
| DEVELOPMENT | BREAKOUT | 2.5x | SIDEWAYS | 25.0 | INR -17,910 | INR 85,062 | 48.0% |
| DEVELOPMENT | BREAKOUT | 2.5x | UNCLASSIFIED_WARMUP | 220.0 | INR 0 | INR 42 | 0.5% |
| VALIDATION | BREAKOUT | 2.5x | BULLISH | 240.0 | INR 121,670 | INR 840,641 | 99.6% |
| VALIDATION | BREAKOUT | 2.5x | SIDEWAYS | 6.0 | INR 2,657 | INR 140,503 | 100.0% |
| VALIDATION | BREAKOUT | 2.5x | UNCLASSIFIED_WARMUP | 2.0 | INR 0 | INR 985,233 | 100.0% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 2.5x | BEARISH | 199.0 | INR -29,727 | INR 240,414 | 35.2% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 2.5x | BULLISH | 225.0 | INR 205,879 | INR 792,761 | 98.2% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 2.5x | SIDEWAYS | 52.0 | INR 22,659 | INR 477,744 | 61.5% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 2.5x | UNCLASSIFIED_WARMUP | 1.0 | INR 0 | INR 212,940 | 100.0% |
| FULL_PERIOD | PULLBACK | 1.5x | BEARISH | 213.0 | INR -117,386 | INR 185,343 | 32.4% |
| FULL_PERIOD | PULLBACK | 1.5x | BULLISH | 720.0 | INR 578,452 | INR 829,503 | 83.9% |
| FULL_PERIOD | PULLBACK | 1.5x | SIDEWAYS | 83.0 | INR 3,414 | INR 304,990 | 36.1% |
| FULL_PERIOD | PULLBACK | 1.5x | UNCLASSIFIED_WARMUP | 223.0 | INR 0 | INR 13,050 | 1.8% |
| DEVELOPMENT | PULLBACK | 1.5x | BEARISH | 14.0 | INR 0 | INR 0 | 0.0% |
| DEVELOPMENT | PULLBACK | 1.5x | BULLISH | 255.0 | INR 283,388 | INR 595,237 | 73.3% |
| DEVELOPMENT | PULLBACK | 1.5x | SIDEWAYS | 25.0 | INR 0 | INR 0 | 0.0% |
| DEVELOPMENT | PULLBACK | 1.5x | UNCLASSIFIED_WARMUP | 220.0 | INR 0 | INR 843 | 0.5% |
| VALIDATION | PULLBACK | 1.5x | BULLISH | 240.0 | INR -2,099 | INR 684,163 | 82.1% |
| VALIDATION | PULLBACK | 1.5x | SIDEWAYS | 6.0 | INR 0 | INR 0 | 0.0% |
| VALIDATION | PULLBACK | 1.5x | UNCLASSIFIED_WARMUP | 2.0 | INR 0 | INR 839,610 | 100.0% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 1.5x | BEARISH | 199.0 | INR -87,047 | INR 156,136 | 34.7% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 1.5x | BULLISH | 225.0 | INR 217,159 | INR 729,256 | 96.9% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 1.5x | SIDEWAYS | 52.0 | INR 3,219 | INR 376,893 | 57.7% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 1.5x | UNCLASSIFIED_WARMUP | 1.0 | INR 0 | INR 73,005 | 100.0% |
| FULL_PERIOD | PULLBACK | 2x | BEARISH | 213.0 | INR -79,836 | INR 253,683 | 32.9% |
| FULL_PERIOD | PULLBACK | 2x | BULLISH | 720.0 | INR 954,498 | INR 961,880 | 88.5% |
| FULL_PERIOD | PULLBACK | 2x | SIDEWAYS | 83.0 | INR 6,075 | INR 391,692 | 49.4% |
| FULL_PERIOD | PULLBACK | 2x | UNCLASSIFIED_WARMUP | 223.0 | INR 0 | INR 13,672 | 1.8% |
| DEVELOPMENT | PULLBACK | 2x | BEARISH | 14.0 | INR 749 | INR 0 | 0.0% |
| DEVELOPMENT | PULLBACK | 2x | BULLISH | 255.0 | INR 488,453 | INR 634,316 | 86.3% |
| DEVELOPMENT | PULLBACK | 2x | SIDEWAYS | 25.0 | INR -10,581 | INR 80,827 | 44.0% |
| DEVELOPMENT | PULLBACK | 2x | UNCLASSIFIED_WARMUP | 220.0 | INR 0 | INR 1,567 | 0.5% |
| VALIDATION | PULLBACK | 2x | BULLISH | 240.0 | INR 150,796 | INR 775,721 | 82.1% |
| VALIDATION | PULLBACK | 2x | SIDEWAYS | 6.0 | INR 0 | INR 0 | 0.0% |
| VALIDATION | PULLBACK | 2x | UNCLASSIFIED_WARMUP | 2.0 | INR 0 | INR 868,530 | 100.0% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 2x | BEARISH | 199.0 | INR -50,084 | INR 159,724 | 35.2% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 2x | BULLISH | 225.0 | INR 157,671 | INR 679,333 | 96.9% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 2x | SIDEWAYS | 52.0 | INR 9,533 | INR 347,911 | 57.7% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 2x | UNCLASSIFIED_WARMUP | 1.0 | INR 0 | INR 48,670 | 100.0% |
| FULL_PERIOD | PULLBACK | 2.5x | BEARISH | 213.0 | INR -30,007 | INR 317,619 | 32.9% |
| FULL_PERIOD | PULLBACK | 2.5x | BULLISH | 720.0 | INR 1,163,321 | INR 1,026,827 | 88.5% |
| FULL_PERIOD | PULLBACK | 2.5x | SIDEWAYS | 83.0 | INR 20,640 | INR 426,926 | 49.4% |
| FULL_PERIOD | PULLBACK | 2.5x | UNCLASSIFIED_WARMUP | 223.0 | INR 0 | INR 15,849 | 1.8% |
| DEVELOPMENT | PULLBACK | 2.5x | BEARISH | 14.0 | INR 601 | INR 0 | 0.0% |
| DEVELOPMENT | PULLBACK | 2.5x | BULLISH | 255.0 | INR 567,128 | INR 652,019 | 86.3% |
| DEVELOPMENT | PULLBACK | 2.5x | SIDEWAYS | 25.0 | INR -8,541 | INR 65,244 | 44.0% |
| DEVELOPMENT | PULLBACK | 2.5x | UNCLASSIFIED_WARMUP | 220.0 | INR 0 | INR 1,363 | 0.5% |
| VALIDATION | PULLBACK | 2.5x | BULLISH | 240.0 | INR 243,971 | INR 816,211 | 82.1% |
| VALIDATION | PULLBACK | 2.5x | SIDEWAYS | 6.0 | INR 0 | INR 0 | 0.0% |
| VALIDATION | PULLBACK | 2.5x | UNCLASSIFIED_WARMUP | 2.0 | INR 0 | INR 851,702 | 100.0% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 2.5x | BEARISH | 199.0 | INR -16,205 | INR 180,796 | 35.2% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 2.5x | BULLISH | 225.0 | INR 143,521 | INR 650,504 | 88.4% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 2.5x | SIDEWAYS | 52.0 | INR 18,494 | INR 335,873 | 57.7% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 2.5x | UNCLASSIFIED_WARMUP | 1.0 | INR 0 | INR 194,680 | 100.0% |

Entry-cohort closed-trade counts, win rate, expectancy, profit factor, average/median trade return, realized P&L and open unrealized P&L are in `market_regime_analysis.csv` under `ENTRY_DATE_REGIME` rows.

## Risk, weak periods and exceptional winners

Trade frequency is closed trades per 252 actual NSE sessions. These are baseline results, not optimized comparisons.

| Scope | Strategy | ATR | Closed trades | Trades / 252 sessions | Win rate | Expectancy | Profit factor | Max drawdown | Net return |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| FULL_PERIOD | BREAKOUT | 1.5x | 244.0 | 49.6 | 26.6% | INR 2,046 | 1.52 | -21.75% | 50.75% |
| FULL_PERIOD | BREAKOUT | 2x | 219.0 | 44.5 | 32.9% | INR 4,211 | 1.77 | -13.90% | 93.53% |
| FULL_PERIOD | BREAKOUT | 2.5x | 181.0 | 36.8 | 42.0% | INR 6,720 | 2.23 | -12.43% | 127.66% |
| FULL_PERIOD | PULLBACK | 1.5x | 195.0 | 39.7 | 28.2% | INR 2,301 | 1.47 | -17.54% | 46.45% |
| FULL_PERIOD | PULLBACK | 2x | 205.0 | 41.7 | 30.7% | INR 4,228 | 1.90 | -9.23% | 88.07% |
| FULL_PERIOD | PULLBACK | 2.5x | 206.0 | 41.9 | 35.0% | INR 5,540 | 2.31 | -8.67% | 115.40% |
| DEVELOPMENT | BREAKOUT | 1.5x | 86.0 | 42.2 | 19.8% | INR -2,684 | 0.43 | -21.75% | -6.46% |
| DEVELOPMENT | BREAKOUT | 2x | 68.0 | 33.3 | 25.0% | INR 3,558 | 1.69 | -13.05% | 44.90% |
| DEVELOPMENT | BREAKOUT | 2.5x | 59.0 | 28.9 | 30.5% | INR 4,604 | 1.97 | -12.43% | 42.14% |
| DEVELOPMENT | PULLBACK | 1.5x | 47.0 | 23.0 | 14.9% | INR 4,248 | 1.74 | -11.70% | 28.34% |
| DEVELOPMENT | PULLBACK | 2x | 50.0 | 24.5 | 28.0% | INR 5,018 | 2.11 | -9.23% | 47.86% |
| DEVELOPMENT | PULLBACK | 2.5x | 54.0 | 26.5 | 24.1% | INR 5,593 | 2.49 | -8.67% | 55.92% |
| VALIDATION | BREAKOUT | 1.5x | 82.0 | 83.3 | 29.3% | INR 2,766 | 1.76 | -14.19% | 31.62% |
| VALIDATION | BREAKOUT | 2x | 70.0 | 71.1 | 37.1% | INR 2,990 | 1.80 | -10.85% | 26.15% |
| VALIDATION | BREAKOUT | 2.5x | 64.0 | 65.0 | 42.2% | INR 1,604 | 1.41 | -10.67% | 12.43% |
| VALIDATION | PULLBACK | 1.5x | 72.0 | 73.2 | 16.7% | INR -29 | 0.99 | -9.37% | -0.21% |
| VALIDATION | PULLBACK | 2x | 70.0 | 71.1 | 24.3% | INR 2,154 | 1.51 | -10.21% | 15.08% |
| VALIDATION | PULLBACK | 2.5x | 69.0 | 70.1 | 27.5% | INR 3,536 | 1.97 | -8.17% | 24.40% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 1.5x | 90.0 | 47.5 | 22.2% | INR 2,644 | 1.73 | -10.13% | 24.46% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 2x | 78.0 | 41.2 | 37.2% | INR 3,160 | 1.99 | -11.07% | 25.53% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 2.5x | 65.0 | 34.3 | 41.5% | INR 2,549 | 1.72 | -9.33% | 19.88% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 1.5x | 70.0 | 37.0 | 32.9% | INR 1,731 | 1.50 | -9.67% | 13.33% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 2x | 78.0 | 41.2 | 32.1% | INR 1,396 | 1.46 | -7.80% | 11.71% |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 2.5x | 76.0 | 40.2 | 35.5% | INR 1,829 | 1.73 | -7.90% | 14.58% |

### Weakest industry by scope

The row below is the lowest total industry P&L in each baseline scope/configuration; it is a descriptive tail check and should be read with closed-trade count and win rate.

| Scope | Strategy | ATR | Lowest industry | Industry P&L | Closed trades | Win rate | Expectancy |
|---|---|---:|---|---:|---:|---:|---:|
| DEVELOPMENT | BREAKOUT | 1.5x | Financial Services | INR -83,262 | 25 | 16.0% | INR -4,341 |
| DEVELOPMENT | BREAKOUT | 2x | Information Technology | INR -24,053 | 3 | 0.0% | INR -8,018 |
| DEVELOPMENT | BREAKOUT | 2.5x | Consumer Services | INR -13,279 | 1 | 0.0% | INR -13,279 |
| DEVELOPMENT | PULLBACK | 1.5x | Fast Moving Consumer Goods | INR -34,302 | 4 | 0.0% | INR -8,576 |
| DEVELOPMENT | PULLBACK | 2x | Healthcare | INR -33,116 | 6 | 16.7% | INR -5,521 |
| DEVELOPMENT | PULLBACK | 2.5x | Healthcare | INR -35,180 | 6 | 0.0% | INR -5,863 |
| FULL_PERIOD | BREAKOUT | 1.5x | Capital Goods | INR -78,123 | 33 | 18.2% | INR -2,367 |
| FULL_PERIOD | BREAKOUT | 2x | Information Technology | INR -76,538 | 11 | 9.1% | INR -6,958 |
| FULL_PERIOD | BREAKOUT | 2.5x | Information Technology | INR -50,417 | 5 | 20.0% | INR -10,083 |
| FULL_PERIOD | PULLBACK | 1.5x | Automobile and Auto Components | INR -115,004 | 15 | 20.0% | INR -7,601 |
| FULL_PERIOD | PULLBACK | 2x | Construction | INR -34,707 | 5 | 0.0% | INR -6,941 |
| FULL_PERIOD | PULLBACK | 2.5x | Oil Gas & Consumable Fuels | INR -31,407 | 6 | 16.7% | INR -5,235 |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 1.5x | Realty | INR -34,025 | 4 | 0.0% | INR -8,506 |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 2x | Realty | INR -24,158 | 2 | 0.0% | INR -12,079 |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 2.5x | Capital Goods | INR -25,578 | 6 | 33.3% | INR -4,263 |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 1.5x | Automobile and Auto Components | INR -57,225 | 7 | 14.3% | INR -8,066 |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 2x | Automobile and Auto Components | INR -45,581 | 9 | 22.2% | INR -5,001 |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 2.5x | Automobile and Auto Components | INR -17,834 | 7 | 28.6% | INR -2,480 |
| VALIDATION | BREAKOUT | 1.5x | Power | INR -29,453 | 3 | 0.0% | INR -9,818 |
| VALIDATION | BREAKOUT | 2x | Financial Services | INR -30,528 | 8 | 25.0% | INR -3,816 |
| VALIDATION | BREAKOUT | 2.5x | Healthcare | INR -16,494 | 10 | 30.0% | INR -1,649 |
| VALIDATION | PULLBACK | 1.5x | Fast Moving Consumer Goods | INR -45,601 | 5 | 0.0% | INR -9,120 |
| VALIDATION | PULLBACK | 2x | Fast Moving Consumer Goods | INR -47,371 | 6 | 0.0% | INR -7,895 |
| VALIDATION | PULLBACK | 2.5x | Chemicals | INR -47,475 | 10 | 0.0% | INR -4,748 |

### Largest single-stock contributors

Stock P&L shares divide by net portfolio profit. A small or negative denominator makes the percentage unstable or counterintuitive; use the status and absolute INR P&L in those cases.

| Scope | Strategy | ATR | Largest contributor | P&L | Share of net portfolio profit | Denominator status |
|---|---|---:|---|---:|---:|---|
| DEVELOPMENT | BREAKOUT | 1.5x | ITI.NS | INR 113,649 | -176.0% | NEGATIVE_NET_PROFIT_DENOMINATOR |
| DEVELOPMENT | BREAKOUT | 2x | ANANDRATHI.NS | INR 135,497 | 30.2% | POSITIVE_NET_PROFIT_DENOMINATOR |
| DEVELOPMENT | BREAKOUT | 2.5x | ANANDRATHI.NS | INR 140,559 | 33.4% | POSITIVE_NET_PROFIT_DENOMINATOR |
| DEVELOPMENT | PULLBACK | 1.5x | THANGAMAYL.NS | INR 232,904 | 82.2% | POSITIVE_NET_PROFIT_DENOMINATOR |
| DEVELOPMENT | PULLBACK | 2x | THANGAMAYL.NS | INR 208,857 | 43.6% | POSITIVE_NET_PROFIT_DENOMINATOR |
| DEVELOPMENT | PULLBACK | 2.5x | THANGAMAYL.NS | INR 168,319 | 30.1% | POSITIVE_NET_PROFIT_DENOMINATOR |
| FULL_PERIOD | BREAKOUT | 1.5x | CUPID.NS | INR 234,369 | 46.2% | POSITIVE_NET_PROFIT_DENOMINATOR |
| FULL_PERIOD | BREAKOUT | 2x | CUPID.NS | INR 293,487 | 31.4% | POSITIVE_NET_PROFIT_DENOMINATOR |
| FULL_PERIOD | BREAKOUT | 2.5x | CUPID.NS | INR 294,016 | 23.0% | POSITIVE_NET_PROFIT_DENOMINATOR |
| FULL_PERIOD | PULLBACK | 1.5x | THANGAMAYL.NS | INR 232,904 | 50.1% | POSITIVE_NET_PROFIT_DENOMINATOR |
| FULL_PERIOD | PULLBACK | 2x | THANGAMAYL.NS | INR 208,857 | 23.7% | POSITIVE_NET_PROFIT_DENOMINATOR |
| FULL_PERIOD | PULLBACK | 2.5x | THANGAMAYL.NS | INR 168,319 | 14.6% | POSITIVE_NET_PROFIT_DENOMINATOR |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 1.5x | CUPID.NS | INR 204,782 | 83.7% | POSITIVE_NET_PROFIT_DENOMINATOR |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 2x | CUPID.NS | INR 137,939 | 54.0% | POSITIVE_NET_PROFIT_DENOMINATOR |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | BREAKOUT | 2.5x | CUPID.NS | INR 114,351 | 57.5% | POSITIVE_NET_PROFIT_DENOMINATOR |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 1.5x | APLAPOLLO.NS | INR 76,071 | 57.1% | POSITIVE_NET_PROFIT_DENOMINATOR |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 2x | APLAPOLLO.NS | INR 56,253 | 48.0% | POSITIVE_NET_PROFIT_DENOMINATOR |
| RETROSPECTIVE_HOLDOUT_PREVIOUSLY_INSPECTED | PULLBACK | 2.5x | PTCIL.NS | INR 48,581 | 33.3% | POSITIVE_NET_PROFIT_DENOMINATOR |
| VALIDATION | BREAKOUT | 1.5x | GRAVITA.NS | INR 110,947 | 35.1% | POSITIVE_NET_PROFIT_DENOMINATOR |
| VALIDATION | BREAKOUT | 2x | CUPID.NS | INR 79,017 | 30.2% | POSITIVE_NET_PROFIT_DENOMINATOR |
| VALIDATION | BREAKOUT | 2.5x | CUPID.NS | INR 63,587 | 51.1% | POSITIVE_NET_PROFIT_DENOMINATOR |
| VALIDATION | PULLBACK | 1.5x | HAVELLS.NS | INR 90,186 | -4297.4% | SMALL_NET_DENOMINATOR |
| VALIDATION | PULLBACK | 2x | FORCEMOT.NS | INR 149,467 | 99.1% | POSITIVE_NET_PROFIT_DENOMINATOR |
| VALIDATION | PULLBACK | 2.5x | FORCEMOT.NS | INR 157,547 | 64.6% | POSITIVE_NET_PROFIT_DENOMINATOR |

Repeated top-ten contributors (ranked by top-five appearances, then top-ten appearances): CUPID.NS (top 5: 9, top 10: 9), FORCEMOT.NS (top 5: 6, top 10: 7), THANGAMAYL.NS (top 5: 6, top 10: 6), HINDZINC.NS (top 5: 5, top 10: 7), LAURUSLABS.NS (top 5: 5, top 10: 7), APLAPOLLO.NS (top 5: 5, top 10: 6), HAVELLS.NS (top 5: 5, top 10: 6), EXIDEIND.NS (top 5: 4, top 10: 7), ANANDRATHI.NS (top 5: 4, top 10: 4), ITI.NS (top 5: 4, top 10: 4), GLENMARK.NS (top 5: 3, top 10: 7), PRIVISCL.NS (top 5: 3, top 10: 6)

Top-five/top-ten reruns are selection-biased because excluded names are selected from the same period being evaluated. Annual contributor rankings are based on realized P&L by exit year only; they are not annual marked-equity attribution.

## Limitations

The classification snapshot is undated, applied consistently as a static industry map, and may not reflect historical business classifications. Survivorship bias remains because only the current Nifty 500 universe is available. Corporate-action adjustment history remains unverified. Missing and zero-volume sessions, stale marks, illustrative uniform historical costs and survivorship limits remain as disclosed in the existing data policy and audit. All holdout results are retrospective because the full period was inspected previously. This is research only; no broker orders are placed.
