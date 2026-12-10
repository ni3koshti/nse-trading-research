# Phase 5.0A.2 Remediation Report

## Scope and result

Phase 5.0A audit findings were addressed within the configurable technical scanner. The existing Breakout/Pullback definitions, backtest engine and reports, paper-trading package, historical datasets, and frozen portfolio configuration were not edited. No scanner outputs were written to project report directories. All test-generated data and scan outputs used temporary directories.

This report records remediation, not an independent acceptance audit. The research inputs and caller-supplied calendar remain unauthenticated as official NSE sources. Phase 5.0B was not implemented.

## Finding-to-remediation summary

| Audit finding | Remediation | Verification |
|---|---|---|
| Invalid and non-finite OHLCV could reach condition evaluation | Added strict required-column, ISO-date, duplicate-date, finite numeric, positive price, nonnegative volume, OHLC relationship, and `valid_price_observation` checks. Invalid observations block results as `UNKNOWN_DATA`. | Synthetic offline tests for malformed dates, duplicate dates, NaN, infinity, invalid OHLC, and zero-volume cutoff rows. |
| Minimum profile history did not guarantee indicator warm-up | Each profile must declare `minimum_valid_observations`. The evaluator raises the requirement to each referenced indicator's warm-up and the rolling/offset/crossover requirement. Profiles needing session history or at least 252 observations require an explicit hash-verified session calendar. | One-row and EMA50 warm-up tests; missing-calendar and missing-session tests. |
| Missing dates could collapse historical offsets | With a supplied calendar, bars are aligned to expected sessions without forward-fill. Missing rows remain NaN and any expected missing session blocks evaluation. Historical offset, rolling, crossover, and session-based indicators require the calendar. | Missing expected-session and no-calendar offset tests; existing prior-high boundary test. |
| Canonical symbol aliases could be merged | Files are grouped by canonical symbol. If more than one alias exists, every candidate becomes `UNKNOWN_DATA`; files are never combined. | `ABC.csv` plus `ABC.NS.csv` collision test. |
| Zero-volume interpretation was ambiguous | Profiles declare `reject` or `allow_price_only`. Volume-confirmed profiles cannot use the latter. Zero-volume counts are reported; a rejected cutoff is `INELIGIBLE`, not a price signal. Historical zero rows remain visible and are not filled. | Zero-volume policy and invalid volume-profile test. |
| Malformed configuration could escape controlled rejection | Added duplicate JSON key and non-finite constant rejection, strict schema/type validation, and bounds of 8 condition levels, 100 leaves, 2,520 rolling sessions/offsets, and 1 MB per profile. Conditions compile only through the allow-listed operator set; no expression evaluation is used. | Malformed operands, duplicate key, NaN, depth, and condition-count tests. |
| Manifest omitted implementation/runtime inputs | Manifest now includes scanner package source hashes, `strategies/common.py`, NumPy/pandas/Python versions, configuration file and canonical hashes, universe file and canonical symbol hashes, input CSV hashes, calendar hash, cutoff, and filter status. Relative source paths are normalized to `/`. | Determinism and profile/input/universe hash change tests. |
| Quality failures could be shown as ordinary condition failures | Results distinguish `MATCHED`, `NOT_MATCHED`, `INELIGIBLE`, and `UNKNOWN_DATA`. Unevaluated configured leaves are represented as `UNKNOWN_DATA` with null values and an explicit reason. | Ineligible warm-up test verifies conditions are unknown, not false. |
| Output could imply official price provenance | Every result and manifest labels current inputs as research-only and not verified official NSE data. Price basis and source filename/hash are reported when available. | Existing manifest test and source-hash checks. |

## Data and calendar limitations

The session calendar loader verifies that the file bytes match a caller-provided SHA-256 and that dates are sorted, unique ISO dates. This establishes file integrity relative to that digest; it does not authenticate who published the file or prove the calendar is an official NSE calendar. The manifest explicitly labels its source unauthenticated. A trusted calendar source and provenance are still needed before treating scan eligibility as exchange-session verified.

The scanner consumes research normalized CSV inputs. The checks validate structure and internal consistency, not provider identity, corporate-action correctness, or historical price-basis accuracy. Hashes make a run reproducible against the exact files but do not make those files authoritative. Existing Yahoo-adjusted research data is not promoted to verified NSE data, and paper-trading eligibility remains false.

Missing or malformed dates are fail-closed. A malformed date cannot be safely classified as before or after the cutoff, so it blocks the scan. This is intentionally conservative and can allow an unlocatable later row to invalidate an earlier scan.

## Tests

Commands run from the repository root with `PYTHONDONTWRITEBYTECODE=1`:

```powershell
python -m unittest discover -s tests -p 'test_technical_scans_5a.py' -v
python -m unittest discover -s tests -p 'test_technical_scans_5a2.py' -v
python -m unittest discover -s tests -p 'test_strategy_signals.py' -v
python -m unittest discover -s tests -p 'test_nse_backtest.py' -v
python -m unittest discover -s tests -v
```

Results:

- Phase 5.0A tests: 7 passed.
- Phase 5.0A.2 remediation tests: 13 passed.
- Strategy regression tests: 6 passed.
- Backtest regression tests: 17 passed.
- Full repository suite: 401 tests run, 399 passed, 2 failed.
- The two full-suite failures are the previously known failures: `Repo.test_no_em_dashes_and_no_personal_email`, caused by an em dash in the existing `nse-trader/reports/backtest_audit.md`, and `Repo.test_root_matches_the_reel`, which expects the original US-only root and sees the existing `nse-trader` and `trader` directories. Neither test nor the files it identifies was changed. No additional full-suite failures remained.

## Files created or modified

- Modified `nse-trader/technical_scans/config.py`
- Modified `nse-trader/technical_scans/evaluator.py`
- Modified `nse-trader/technical_scans/cli.py`
- Modified `nse-trader/technical_scans/README.md`
- Created `nse-trader/technical_scans/market_data.py`
- Modified `nse-trader/scan_profiles/volume_breakout_research.json`
- Modified `tests/test_technical_scans_5a.py` for compatibility with the revised result schema and calendar loader
- Created `tests/test_technical_scans_5a2.py`
- Created this report

## Protected-path integrity record

Pre-edit aggregate SHA-256 baselines were captured for the protected paths during this remediation session:

| Protected path | Files | Pre-edit aggregate SHA-256 |
|---|---:|---|
| `nse-trader/strategies/` | 4 | `a0067bd2330c8b2f5387cff7856638dbb3806950bd9f7c50b41d92ec65e8d525` |
| `nse-trader/strategy_scanner.py` | 1 | `6dd5c6338ae1604c4662f886e75baa02474f1aa6deddec1d86ed9c3412ae484d` |
| `nse-trader/backtest/` | 10 | `751ea5f9fb00a2fc18706d4a9f14d33e84cf8551f0f6e0de54c3255ffc91feed` |
| `nse-trader/paper_trading/` | 38 | `b70d08a06c60f84ecbfaaa1baf9263e47b184d009badd108a466df08400cc14b` |
| `nse-trader/data/` | 1,005 | `ef823e716ad59d94e5969d36124b1e75221c08f7ce196fc80a9f11c946066e54` |
| `nse-trader/reports/` | 34 | `575c7182d6629a3645751586797f8f2e9fae40f409652697cd51c06731962897` |
| `nse-trader/backtest/config.py` | 1 | `4135725fff652a7f3bab03920a83418e5d3775c71b3c5e3367a062dbaded672e` |
| `tests/test_strategy_signals.py` | 1 | `4be0c46c12e390605ddb92acc30814d52e438bdfd253cffa545ed3c09dd2902f` |

The remediation edits were confined to the scanner package/profile and its related tests, plus this new report. The pre-edit aggregate digests above were retained as the within-session integrity baseline; no pre-Phase-5 baseline is asserted because the repository contains untracked project content.

## Status

The reported audit defects have code-level remediations and offline regression coverage. Calendar authenticity and official NSE source validation remain open data-readiness limitations. Independent review is still required before Phase 5.0A acceptance. Phase 5.0B and paper-trading functionality were not started.
