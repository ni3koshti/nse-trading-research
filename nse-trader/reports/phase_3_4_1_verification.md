# Phase 3.4.1 - Final verification

**Status: PASS with warnings.** Verification was read-only for existing strategies, engine, historical data, and baseline outputs. The only new files are this report and the current dataset hash manifest. The 2025-2026 period remains labeled a previously inspected retrospective holdout.

## Complete repository test suite

Command: `python -m unittest discover -s tests -v`

**363 passed, 2 failed, 365 total.** Existing tests were not changed.

| Test | Result | Observed failure |
|---|---|---|
| `test_repo.Repo.test_no_em_dashes_and_no_personal_email` | FAIL | Finds an em dash in the pre-existing `nse-trader/reports/backtest_audit.md`. |
| `test_repo.Repo.test_root_matches_the_reel` | FAIL | The expected US-only root listing does not include the `nse-trader` and `trader` directories. |

The failures are repository-wide checks. No failure was reported from the Phase 3.4, NSE backtest, or walk-forward tests.

## Phase 3.4 report structure and reconciliation

| Report | Rows | Coverage / check |
|---|---:|---|
| `sector_attribution.csv` | 436 | 24 scope/config summary rows and 24 industry attribution groups. |
| `stock_concentration.csv` | 4,854 | 24 stock-contribution groups and 48 top-five/top-ten reruns. |
| `market_regime_analysis.csv` | 141 | 90 daily holding-regime rows and 51 entry-regime rows across all 24 scope/config pairs. |
| `robustness_phase_3_4.md` | Markdown | Labels the 2025-2026 results as a previously inspected retrospective holdout. |

All six configurations are represented for the full period, development, validation, and retrospective holdout scopes.

For every scope/configuration, the industry's realized P&L and ending unrealized P&L separately reconcile to the portfolio's realized and unrealized P&L. Their combined totals match net portfolio P&L. Stock-level realized and unrealized totals reconcile to the same portfolio values. The largest absolute difference across these component comparisons was approximately **INR 0.000000002**, from floating-point rounding. Daily regime marked P&L also reconciles to net portfolio P&L.

## Exclusion reruns

All **48** top-five/top-ten reruns use the top-ranked symbols from the matching baseline scope, strategy, and ATR configuration. The recorded symbol lists match exactly in all 48 cases. Each row records that excluded symbols never entered, has no unexpected entered symbols, and preserves the configuration. The saved baseline closed-trade count, return, and drawdown fields match their corresponding baseline or period report in all 48 cases.

The rerun generator checks the executed trade symbols against the excluded set and raises an error if there is an intersection. Individual rerun trade ledgers are not persisted in the Phase 3.4 outputs, so this verification uses the stored per-run check fields and the generator's execution guard rather than a separate rerun ledger.

## Market regime counts and exposure

Session counts were recomputed from the normalized Nifty regime series aligned to the complete NSE evaluation calendar. Every strategy/configuration's four regime buckets sum to its scope's calendar sessions:

| Scope | Bullish | Bearish | Sideways | Unclassified | Total sessions |
|---|---:|---:|---:|---:|---:|
| Full period | 720 | 213 | 83 | 223 | 1,239 |
| Development | 255 | 14 | 25 | 220 | 514 |
| Validation | 240 | 0 | 6 | 2 | 248 |
| Retrospective holdout, previously inspected | 225 | 199 | 52 | 1 | 477 |

The `UNCLASSIFIED_WARMUP` label includes both indicator warm-up sessions and four NSE calendar sessions with no Nifty reference bar: **2023-11-12, 2024-01-20, 2024-03-02, and 2026-11-08**. These dates are included in the unclassified counts so the buckets sum to the evaluation calendar. The label therefore overstates the portion attributable to warm-up alone.

Average invested capital and open-position session percentages are in range for all daily regime rows. For the six full-period configurations, regime-weighted average invested capital and open-position session percentage reconcile to the corresponding equity curves within 0.02 (rounding tolerance). Entry-date cohort rows remain distinct from daily holding-period exposure rows.

## Hash verification

All **15** previously recorded hashes for protected backtest and walk-forward artifacts match the current files. This includes the walk-forward implementation/results and all six baseline trade histories and equity curves. No protected baseline artifact mismatch was found.

No earlier historical-dataset hash manifest exists, so historical datasets cannot be declared unchanged relative to a prior snapshot. As requested, current SHA-256 hashes were recorded as a baseline for future verification in [`phase_3_4_1_dataset_hashes.csv`](phase_3_4_1_dataset_hashes.csv). It contains **997 unique files** under `nse-trader/data/`, including raw and processed data, with relative path, byte size, and SHA-256. These are current hashes, not evidence of historical continuity.

## Warnings and unavailable checks

- The full repository suite has the two failures listed above. Existing tests were left unchanged.
- The `UNCLASSIFIED_WARMUP` metric does not distinguish warm-up from missing Nifty reference bars; the four missing-reference dates are identified above.
- Phase 3.4 does not retain per-rerun trade ledgers. Exclusion checks are evidenced by saved execution-guard results and source logic; a separate audit of each rerun's full trade ledger is unavailable without replaying and persisting those ledgers.
- Historical dataset changes before this verification cannot be assessed without an earlier hash manifest. The new manifest establishes a baseline for subsequent checks only.
- No historical point-in-time constituent membership or independently verified corporate-action adjustment history is supplied by this verification.

No strategy parameters were optimized, and no strategy, backtest engine, baseline trade history, equity curve, or historical dataset was modified.
