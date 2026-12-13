# NSE historical data policy

## Purpose and boundaries

This policy governs the local daily OHLCV snapshot used for research and manual trading. The normalized files are derived copies. Files under `data/history/` remain the immutable source snapshot. Normalization does not download, rewrite, fill, interpolate, or corporate-action-adjust any source values. It does not place broker orders.

## Trading calendar

The repository also maintains an additive versioned calendar CSV named
`nse_trading_calendar_v1.csv`. Its schema is separate from the legacy
`Date, session_type, is_special_session, source` CSV and is not a new trust
claim: it carries the source URL/reference and an explicit verification status
for each record.

Verification statuses are:

- `VERIFIED`: source type, source identifier, URL, and source publication date
  are present and have been independently checked.
- `PENDING_VERIFICATION`: source review is incomplete.
- `LEGACY_UNVERIFIED`: the record came from the existing NIFTY50/Yahoo baseline
  or existing circular-reference migration and has not been independently
  re-inspected.
- `SUPERSEDED`: an older record is replaced by a corrected record.
- `REJECTED`: the record was rejected and must not be used.

Existing regular and special-session records migrate with
`LEGACY_UNVERIFIED` status. A circular URL or circular identifier does not
automatically upgrade that status. Hashes prove byte or record identity; they
do not authenticate an NSE source. Corrections are recorded through
`replacement_of` and require a new immutable calendar version.

The dates in `NIFTY50.csv` form the local baseline session calendar. This is a practical proxy rather than a complete official exchange calendar. The normalizer supplements it with confirmed NSE special sessions in `data/processed/nse_trading_calendar.csv`, including dates absent from the index series. Calendar overrides and circular references are maintained in `normalize_data.py` and emitted in that calendar file.

NSE announced no capital-market trading on January 15, 2026; the flat, zero-volume rows found in 445 stock files are therefore excluded from normalized histories and preserved verbatim with their symbol and source filename in `excluded_observations.csv`. See [NSE circular CMTR72260](https://archives.nseindia.com/content/circulars/CMTR72260.pdf).

February 1, 2025 was an official special trading session and is retained when present in source data. See [NSE circular CMTR65729](https://nsearchives.nseindia.com/content/circulars/CMTR65729.pdf) and the [Nifty Indices session notice](https://www.niftyindices.com/Press_Release/ind_prs24012025_3.pdf).

Other documented exceptions include the November 12, 2023 Muhurat session ([NSE circular CMTR59124](https://nsearchives.nseindia.com/content/circulars/CMTR59124.pdf)), January 20, 2024 special live session ([MSD60340](https://nsearchives.nseindia.com/content/circulars/MSD60340.pdf)), March 2, 2024 special live session ([MSD60677](https://nsearchives.nseindia.com/content/circulars/MSD60677.pdf)), and Muhurat sessions on October 24, 2022 ([CMTR54023](https://nsearchives.nseindia.com/content/circulars/CMTR54023.pdf)), November 1, 2024 ([CMTR64628](https://nsearchives.nseindia.com/content/circulars/CMTR64628.pdf)), October 21, 2025 ([FAOP70320](https://nsearchives.nseindia.com/content/circulars/FAOP70320.pdf)), and November 8, 2026 ([CMTR71775](https://archives.nseindia.com/content/circulars/CMTR71775.pdf)). The last notice identifies the Muhurat date; session-specific timings are separately announced by the exchange.

Any date not in the verified calendar is kept in the derived file with `DATE_NOT_IN_VERIFIED_CALENDAR` and cannot count as a valid observation. A missing stock date is never manufactured or treated as a price observation. Calendar dates absent from a stock are reported as gaps only within that file's observed date span.

## Observation eligibility

A row is a valid price observation only if its date belongs to the calendar, is unique, all OHLCV values are present, prices are positive, OHLC relationships are valid, and volume is nonnegative. Invalid rows remain visible with flags. A zero-volume row can therefore count as a valid price observation, but is retained with `zero_volume_review` and cannot confirm a volume-based signal. No missing value is forward-filled.

A stock requires at least 252 valid price observations before `strategy_signal_eligible` can be true. The running count excludes holidays, duplicate dates, invalid OHLCV, and missing dates; an otherwise valid zero-volume bar counts for price history. Eligibility becomes true on the 252nd qualifying row and thereafter. `volume_signal_eligible` additionally requires positive volume on that row, so a zero-volume bar never confirms volume.

The validation report lists all missing calendar dates inside each file's coverage span. Four exchange-confirmed weekend sessions were added because they do not appear in the NIFTY50 baseline; their absence from most vendor stock files is therefore expected to be visible. `significant_gap_review` is set when a symbol has more than four missing calendar sessions, so it highlights gaps beyond those four known calendar overrides. The current snapshot flags FORCEMOT.NS, RRKABEL.NS, PVRINOX.NS, and AEGISLOG.NS. These are review flags, not repairs or proof of a vendor error. In particular, the long FORCEMOT.NS omission must be reconciled against official security-level records before use.

Large close-to-close moves of at least 20% are review flags, not automatic exclusions. They can reflect corporate actions, genuine price moves, or vendor artifacts; an analyst must investigate them against authoritative corporate-action and exchange records. Nothing is silently repaired.

## Adjusted-price provenance

The repository's downloader requests `yfinance` with `auto_adjust=True`. In yfinance's implementation, `auto_adjust` computes a row-wise ratio `Adj Close / Close`, multiplies Open, High, and Low by that ratio, replaces Close with Adj Close, then drops the old OHLC columns. Volume is not multiplied by this price factor. Thus the resulting OHLC fields are adjusted to the adjusted-close series, rather than raw traded prices, and split/dividend adjustments can affect historical values. See the [yfinance implementation](https://github.com/ranaroussi/yfinance/blob/main/yfinance/utils.py) and its [`download` API](https://ranaroussi.github.io/yfinance/reference/api/yfinance.download.html). Exact behavior can vary by library version; this describes the implementation path used for the installed/current code examined. The normalizer passes source OHLCV values through unchanged and labels them `auto_adjust_requested_unverified`; it does not apply a second factor.

The stored CSV schema (`Date, Open, High, Low, Close, Volume`) contains no raw OHLC, `Adj Close`, adjustment factor, action ledger, retrieval timestamp, or yfinance version metadata. It is therefore insufficient to independently verify whether each historical row was adjusted consistently or to reconstruct the unadjusted series. The downloader's setting is evidence of intended behavior, not proof of every file's lineage. Do not describe these prices as independently verified adjusted data.

## Output and maintenance

`normalize_data.py` reads local source files and creates separate ticker CSVs, the emitted trading calendar, and a holiday-exclusion audit under `data/processed/`. It writes a per-symbol validation report and a human-readable summary under `reports/`. Regenerate only when the source snapshot or the reviewed calendar policy changes. Preserve prior source files and compare generated reports when updating the dataset.

The calendar is deliberately transparent and finite. Before research use beyond the dates covered, reconcile it with current NSE circulars and official security-level bhavcopies. For symbols with gaps such as FORCEMOT.NS, retain the gap flags and investigate from authoritative records; do not infer or synthesize prices. This dataset is for research and manual trading, not automated order execution.

## Phase 6.1 price-basis separation and daily NSE ingestion policy

Daily automated NSE CM-UDiFF Bhavcopy ingestion (`free_data_pipeline` and `automation/daily_job.py`) writes unadjusted exchange bars (`adjusted=0`, `price_basis=NSE_UDIFF_UNADJUSTED`) exclusively to SQLite (`nse_pipeline.sqlite3`) and `data/free_nse/unadjusted_history/` / `data/free_nse/processed_nse/`.

- **Immutable Yahoo snapshot:** `data/history/*.csv` and `data/processed/*.csv` (`auto_adjust_requested_unverified` through 2026-12-04) are never modified or appended with unadjusted NSE Bhavcopy observations.
- **No silent mixing:** Adjusted Yahoo series and unadjusted NSE Bhavcopy series are never concatenated into a single CSV or indicator calculation. Any file exhibiting mixed `price_adjustment_status` values is blocked (`MIXED_PRICE_BASIS_BLOCKED`).
- **Corporate-action adjustments:** Unadjusted NSE Bhavcopy bars remain unadjusted unless source-backed corporate-action records (`paper_trading/corporate_actions.py`) are verified and explicitly applied. No adjustment factors are inferred or invented from price gaps or Yahoo comparisons.
- **Index source separation:** Official NSE NIFTY 50 CSV exports (`paper_trading/ingest.py:load_nifty50_history` or official `ind_close_all` index files) are stored separately under `data/free_nse/unadjusted_history/NIFTY50_NSE.csv` (`NSE_OFFICIAL_INDEX_UNADJUSTED`). Optional `yfinance` `^NSEI` fallback is isolated under `data/free_nse/yahoo_index_fallback/` and is never labeled or treated as official NSE index data.
