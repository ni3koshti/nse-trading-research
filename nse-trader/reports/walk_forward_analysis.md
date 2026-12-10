# Chronological NSE walk-forward evaluation

**Retrospective holdout evaluation:** 2025-2026 full-period results were inspected previously. The holdout below is not sealed or untouched out-of-sample evidence.

Available NSE sessions: 2021-12-06 through 2026-12-04 (1239 sessions).
Each period starts with INR 10,00,000 and no positions or pending orders. Indicator warm-up uses earlier historical bars, while only signals dated within that period are eligible. Entries require the immediately following NSE session to remain inside the same period. Open positions at the period end are marked to market; nothing is carried into the next period.

Metrics use the existing cost, slippage, ranking, position-sizing, entry, and exit rules. Trade return is realized net P&L divided by entry fill notional. Expectancy is mean realized net INR per closed trade. Top-stock P&L includes open unrealized P&L. Top-five percentages may be unusually large when period net profit is close to zero.

## Period comparison

| Period | Strategy | ATR | Signals | Trades | Closed | Win rate | Net return | Max DD | Avg / median trade return | Expectancy | Profit factor | Positive stocks | Top 5 / net | Ex-top-5 profit |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Development | BREAKOUT | 1.5x | 3125 | 96 | 86 | 19.8% | -6.46% | -21.75% | -4.60% / -5.06% | INR -2,684 | 0.43 | 27.0% (24/89) | INR 240,218 (-372.1%) | INR -304,776 |
| Development | BREAKOUT | 2x | 3125 | 78 | 68 | 25.0% | 44.90% | -13.05% | 3.06% / -6.39% | INR 3,558 | 1.69 | 36.1% (26/72) | INR 524,837 (116.9%) | INR -75,817 |
| Development | BREAKOUT | 2.5x | 3125 | 69 | 59 | 30.5% | 42.14% | -12.43% | 3.09% / -6.64% | INR 4,604 | 1.97 | 38.5% (25/65) | INR 395,241 (93.8%) | INR 26,150 |
| Development | PULLBACK | 1.5x | 203 | 57 | 47 | 14.9% | 28.34% | -11.70% | 2.35% / -4.29% | INR 4,248 | 1.74 | 26.8% (15/56) | INR 457,179 (161.3%) | INR -173,791 |
| Development | PULLBACK | 2x | 203 | 59 | 50 | 28.0% | 47.86% | -9.23% | 5.31% / -3.84% | INR 5,018 | 2.11 | 37.9% (22/58) | INR 523,897 (109.5%) | INR -45,277 |
| Development | PULLBACK | 2.5x | 203 | 64 | 54 | 24.1% | 55.92% | -8.67% | 4.75% / -3.76% | INR 5,593 | 2.49 | 34.4% (22/64) | INR 452,326 (80.9%) | INR 106,862 |
| Validation | BREAKOUT | 1.5x | 2671 | 83 | 82 | 29.3% | 31.62% | -14.19% | -0.63% / -5.15% | INR 2,766 | 1.76 | 30.4% (24/79) | INR 408,388 (129.1%) | INR -92,163 |
| Validation | BREAKOUT | 2x | 2671 | 71 | 70 | 37.1% | 26.15% | -10.85% | 1.28% / -4.72% | INR 2,990 | 1.80 | 36.8% (25/68) | INR 319,024 (122.0%) | INR -57,526 |
| Validation | BREAKOUT | 2.5x | 2671 | 65 | 64 | 42.2% | 12.43% | -10.67% | 1.11% / -5.41% | INR 1,604 | 1.41 | 42.9% (27/63) | INR 197,246 (158.7%) | INR -72,920 |
| Validation | PULLBACK | 1.5x | 238 | 72 | 72 | 16.7% | -0.21% | -9.37% | -1.38% / -4.42% | INR -29 | 0.99 | 16.7% (12/72) | INR 234,218 (-11160.5%) | INR -236,317 |
| Validation | PULLBACK | 2x | 238 | 70 | 70 | 24.3% | 15.08% | -10.21% | 1.43% / -4.22% | INR 2,154 | 1.51 | 25.0% (17/68) | INR 344,480 (228.4%) | INR -193,684 |
| Validation | PULLBACK | 2.5x | 238 | 69 | 69 | 27.5% | 24.40% | -8.17% | 1.93% / -4.18% | INR 3,536 | 1.97 | 27.9% (19/68) | INR 342,186 (140.3%) | INR -98,214 |
| Retrospective holdout (previously inspected) | BREAKOUT | 1.5x | 2302 | 98 | 90 | 22.2% | 24.46% | -10.13% | 0.54% / -4.69% | INR 2,644 | 1.73 | 27.3% (24/88) | INR 460,993 (188.5%) | INR -216,382 |
| Retrospective holdout (previously inspected) | BREAKOUT | 2x | 2302 | 88 | 78 | 37.2% | 25.53% | -11.07% | 1.96% / -4.66% | INR 3,160 | 1.99 | 43.6% (34/78) | INR 316,041 (123.8%) | INR -60,706 |
| Retrospective holdout (previously inspected) | BREAKOUT | 2.5x | 2302 | 75 | 65 | 41.5% | 19.88% | -9.33% | 3.28% / -2.11% | INR 2,549 | 1.72 | 47.8% (32/67) | INR 268,809 (135.2%) | INR -69,999 |
| Retrospective holdout (previously inspected) | PULLBACK | 1.5x | 245 | 73 | 70 | 32.9% | 13.33% | -9.67% | 1.24% / -2.99% | INR 1,731 | 1.50 | 33.8% (23/68) | INR 221,518 (166.1%) | INR -88,186 |
| Retrospective holdout (previously inspected) | PULLBACK | 2x | 245 | 81 | 78 | 32.1% | 11.71% | -7.80% | 0.97% / -2.76% | INR 1,396 | 1.46 | 31.9% (23/72) | INR 193,287 (165.0%) | INR -76,167 |
| Retrospective holdout (previously inspected) | PULLBACK | 2.5x | 245 | 79 | 76 | 35.5% | 14.58% | -7.90% | 0.70% / -2.64% | INR 1,829 | 1.73 | 36.1% (26/72) | INR 165,123 (113.2%) | INR -19,313 |

## Period accounting reconciliation

| Period | Strategy | ATR | Start capital | End cash | Open market value | Realized P&L | Unrealized P&L | Marked equity | Net return |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Development | BREAKOUT | 1.5x | INR 1,000,000 | INR 91,441 | INR 844,001 | INR -230,857 | INR 166,300 | INR 935,443 | -6.46% |
| Development | BREAKOUT | 2x | INR 1,000,000 | INR 135,281 | INR 1,313,739 | INR 241,940 | INR 207,080 | INR 1,449,020 | 44.90% |
| Development | BREAKOUT | 2.5x | INR 1,000,000 | INR 132,744 | INR 1,288,647 | INR 271,610 | INR 149,782 | INR 1,421,391 | 42.14% |
| Development | PULLBACK | 1.5x | INR 1,000,000 | INR 125,472 | INR 1,157,916 | INR 199,661 | INR 83,727 | INR 1,283,388 | 28.34% |
| Development | PULLBACK | 2x | INR 1,000,000 | INR 142,110 | INR 1,336,510 | INR 250,912 | INR 227,708 | INR 1,478,620 | 47.86% |
| Development | PULLBACK | 2.5x | INR 1,000,000 | INR 150,226 | INR 1,408,962 | INR 302,025 | INR 257,163 | INR 1,559,188 | 55.92% |
| Validation | BREAKOUT | 1.5x | INR 1,000,000 | INR 1,065,609 | INR 250,616 | INR 226,828 | INR 89,397 | INR 1,316,225 | 31.62% |
| Validation | BREAKOUT | 2x | INR 1,000,000 | INR 1,062,865 | INR 198,633 | INR 209,324 | INR 52,174 | INR 1,261,497 | 26.15% |
| Validation | BREAKOUT | 2.5x | INR 1,000,000 | INR 1,041,800 | INR 82,526 | INR 102,649 | INR 21,677 | INR 1,124,326 | 12.43% |
| Validation | PULLBACK | 1.5x | INR 1,000,000 | INR 997,901 | INR 0 | INR -2,099 | INR 0 | INR 997,901 | -0.21% |
| Validation | PULLBACK | 2x | INR 1,000,000 | INR 1,150,796 | INR 0 | INR 150,796 | INR 0 | INR 1,150,796 | 15.08% |
| Validation | PULLBACK | 2.5x | INR 1,000,000 | INR 1,243,971 | INR 0 | INR 243,971 | INR 0 | INR 1,243,971 | 24.40% |
| Retrospective holdout (previously inspected) | BREAKOUT | 1.5x | INR 1,000,000 | INR 431,969 | INR 812,642 | INR 237,957 | INR 6,654 | INR 1,244,611 | 24.46% |
| Retrospective holdout (previously inspected) | BREAKOUT | 2x | INR 1,000,000 | INR 170,788 | INR 1,084,547 | INR 246,509 | INR 8,827 | INR 1,255,335 | 25.53% |
| Retrospective holdout (previously inspected) | BREAKOUT | 2.5x | INR 1,000,000 | INR 116,269 | INR 1,082,541 | INR 165,699 | INR 33,111 | INR 1,198,810 | 19.88% |
| Retrospective holdout (previously inspected) | PULLBACK | 1.5x | INR 1,000,000 | INR 560,974 | INR 572,358 | INR 121,181 | INR 12,151 | INR 1,133,332 | 13.33% |
| Retrospective holdout (previously inspected) | PULLBACK | 2x | INR 1,000,000 | INR 663,386 | INR 453,733 | INR 108,909 | INR 8,211 | INR 1,117,120 | 11.71% |
| Retrospective holdout (previously inspected) | PULLBACK | 2.5x | INR 1,000,000 | INR 771,558 | INR 374,252 | INR 139,032 | INR 6,778 | INR 1,145,809 | 14.58% |

Cash plus open market value equals marked equity. Starting capital plus realized P&L plus unrealized P&L also equals marked equity; the exact deltas are included in the CSV.

## Annual results within each period

| Period | Year | Strategy | ATR | Signals | Entries | Closed | Win rate | Net return | Max DD | Avg / median trade return | Expectancy | Profit factor |
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Development | 2021 | BREAKOUT | 1.5x | 0 | 0 | 0 | 0.0% | 0.00% | 0.00% | nan% / nan% | INR 0 | nan |
| Development | 2022 | BREAKOUT | 1.5x | 106 | 106 | 22 | 0.0% | -14.82% | -14.82% | -17.46% / -6.50% | INR -6,580 | 0.00 |
| Development | 2023 | BREAKOUT | 1.5x | 3019 | 2992 | 64 | 26.6% | 9.83% | -14.96% | -0.19% / -4.56% | INR -1,345 | 0.67 |
| Development | 2021 | BREAKOUT | 2x | 0 | 0 | 0 | 0.0% | 0.00% | 0.00% | nan% / nan% | INR 0 | nan |
| Development | 2022 | BREAKOUT | 2x | 106 | 106 | 14 | 0.0% | 2.68% | -9.68% | -13.25% / -7.98% | INR -6,742 | 0.00 |
| Development | 2023 | BREAKOUT | 2x | 3019 | 2992 | 54 | 31.5% | 41.12% | -11.18% | 7.29% / -5.60% | INR 6,228 | 2.31 |
| Development | 2021 | BREAKOUT | 2.5x | 0 | 0 | 0 | 0.0% | 0.00% | 0.00% | nan% / nan% | INR 0 | nan |
| Development | 2022 | BREAKOUT | 2.5x | 106 | 106 | 12 | 0.0% | 2.01% | -9.80% | -8.68% / -7.92% | INR -6,929 | 0.00 |
| Development | 2023 | BREAKOUT | 2.5x | 3019 | 2992 | 47 | 38.3% | 39.34% | -10.01% | 6.10% / -6.47% | INR 7,548 | 2.80 |
| Development | 2021 | PULLBACK | 1.5x | 0 | 0 | 0 | 0.0% | 0.00% | 0.00% | nan% / nan% | INR 0 | nan |
| Development | 2022 | PULLBACK | 1.5x | 13 | 13 | 9 | 0.0% | -8.20% | -8.69% | -4.87% / -5.27% | INR -9,112 | 0.00 |
| Development | 2023 | PULLBACK | 1.5x | 190 | 187 | 38 | 18.4% | 39.80% | -9.70% | 4.07% / -4.29% | INR 7,412 | 2.51 |
| Development | 2021 | PULLBACK | 2x | 0 | 0 | 0 | 0.0% | 0.00% | 0.00% | nan% / nan% | INR 0 | nan |
| Development | 2022 | PULLBACK | 2x | 13 | 13 | 9 | 0.0% | -6.19% | -8.05% | -5.74% / -4.53% | INR -8,311 | 0.00 |
| Development | 2023 | PULLBACK | 2x | 190 | 187 | 41 | 34.1% | 57.62% | -7.63% | 7.74% / -3.72% | INR 7,944 | 3.17 |
| Development | 2021 | PULLBACK | 2.5x | 0 | 0 | 0 | 0.0% | 0.00% | 0.00% | nan% / nan% | INR 0 | nan |
| Development | 2022 | PULLBACK | 2.5x | 13 | 13 | 11 | 0.0% | -6.20% | -7.70% | -6.79% / -4.13% | INR -6,581 | 0.00 |
| Development | 2023 | PULLBACK | 2.5x | 190 | 187 | 43 | 30.2% | 66.22% | -7.32% | 7.70% / -3.72% | INR 8,707 | 3.88 |
| Validation | 2024 | BREAKOUT | 1.5x | 2671 | 2671 | 82 | 29.3% | 31.62% | -14.19% | -0.63% / -5.15% | INR 2,766 | 1.76 |
| Validation | 2024 | BREAKOUT | 2x | 2671 | 2671 | 70 | 37.1% | 26.15% | -10.85% | 1.28% / -4.72% | INR 2,990 | 1.80 |
| Validation | 2024 | BREAKOUT | 2.5x | 2671 | 2671 | 64 | 42.2% | 12.43% | -10.67% | 1.11% / -5.41% | INR 1,604 | 1.41 |
| Validation | 2024 | PULLBACK | 1.5x | 238 | 238 | 72 | 16.7% | -0.21% | -9.37% | -1.38% / -4.42% | INR -29 | 0.99 |
| Validation | 2024 | PULLBACK | 2x | 238 | 238 | 70 | 24.3% | 15.08% | -10.21% | 1.43% / -4.22% | INR 2,154 | 1.51 |
| Validation | 2024 | PULLBACK | 2.5x | 238 | 238 | 69 | 27.5% | 24.40% | -8.17% | 1.93% / -4.18% | INR 3,536 | 1.97 |
| Retrospective holdout (previously inspected) | 2025 | BREAKOUT | 1.5x | 1594 | 1581 | 54 | 20.4% | 28.84% | -6.16% | -0.30% / -4.53% | INR 2,503 | 1.74 |
| Retrospective holdout (previously inspected) | 2026 | BREAKOUT | 1.5x | 708 | 716 | 36 | 25.0% | -3.40% | -10.13% | 1.79% / -4.84% | INR 2,855 | 1.72 |
| Retrospective holdout (previously inspected) | 2025 | BREAKOUT | 2x | 1594 | 1581 | 43 | 32.6% | 21.11% | -5.47% | 0.79% / -4.41% | INR 1,961 | 1.54 |
| Retrospective holdout (previously inspected) | 2026 | BREAKOUT | 2x | 708 | 716 | 35 | 42.9% | 3.65% | -11.07% | 3.39% / -5.40% | INR 4,634 | 2.75 |
| Retrospective holdout (previously inspected) | 2025 | BREAKOUT | 2.5x | 1594 | 1581 | 37 | 40.5% | 18.80% | -5.87% | 3.11% / -3.54% | INR 2,466 | 1.65 |
| Retrospective holdout (previously inspected) | 2026 | BREAKOUT | 2.5x | 708 | 716 | 28 | 42.9% | 0.91% | -9.33% | 3.51% / -0.73% | INR 2,659 | 1.83 |
| Retrospective holdout (previously inspected) | 2025 | PULLBACK | 1.5x | 176 | 174 | 40 | 32.5% | 18.79% | -9.55% | 1.60% / -3.36% | INR 2,373 | 1.82 |
| Retrospective holdout (previously inspected) | 2026 | PULLBACK | 1.5x | 69 | 70 | 30 | 33.3% | -4.59% | -9.67% | 0.76% / -2.88% | INR 875 | 1.21 |
| Retrospective holdout (previously inspected) | 2025 | PULLBACK | 2x | 176 | 174 | 49 | 28.6% | 16.11% | -7.46% | 0.52% / -3.64% | INR 960 | 1.32 |
| Retrospective holdout (previously inspected) | 2026 | PULLBACK | 2x | 69 | 70 | 29 | 37.9% | -3.79% | -7.80% | 1.72% / -2.29% | INR 2,133 | 1.68 |
| Retrospective holdout (previously inspected) | 2025 | PULLBACK | 2.5x | 176 | 174 | 48 | 33.3% | 15.89% | -7.90% | 0.24% / -2.96% | INR 1,285 | 1.54 |
| Retrospective holdout (previously inspected) | 2026 | PULLBACK | 2.5x | 69 | 70 | 28 | 39.3% | -1.13% | -7.51% | 1.50% / -2.19% | INR 2,762 | 2.01 |

STOCK rows in the CSV provide each traded stock's contribution. PERIOD rows include top-five/top-ten concentration and profit excluding the top five.

## Data diagnostics

Data-quality exclusions (including insufficient-history symbols), significant-gap review symbols, missing and zero-volume sessions while positions were open, and delayed exits are recorded on period rows. Open-position marks at period end use the existing portfolio policy and are not charged hypothetical future exit costs.

Data-quality exclusions (including insufficient-history symbols), significant-gap review symbols, missing and zero-volume sessions while positions were open, and delayed exits are recorded on period rows. Open-position marks at period end use the existing portfolio policy and are not charged hypothetical future exit costs.

## Limitations

This framework is retrospective, not an untouched out-of-sample test. It retains current-universe survivorship bias, unverified corporate-action adjustment provenance, and the existing illustrative uniform cost/slippage schedule. Missing stock sessions can hide price moves and affect exit timing. These historical simulations are not evidence of future profitability and do not place broker orders.
