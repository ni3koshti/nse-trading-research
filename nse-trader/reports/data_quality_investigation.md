# NSE data quality investigation

**Scope:** Phase 1.1, read-only investigation of the existing local data snapshot. No historical CSV was changed and no historical data was downloaded. Snapshot dates run through December 4, 2026.

## Executive findings

- **January 15, 2026 was an NSE capital-market trading holiday**, announced by NSE on January 12 for Maharashtra municipal corporation elections. The 445 stock rows dated January 15 are not genuine trading-session bars. Every row is a flat, zero-volume carry-forward of the January 14 close. NIFTY50.csv correctly has no January 15 row. The exact NSE notice is [Circular NSE/CMTR/72260](https://archives.nseindia.com/content/circulars/CMTR72260.pdf).
- The rows almost certainly entered through the Yahoo Finance history response. The local loader saves returned rows and `auto_adjust` transforms prices; it does not create dates. The original Yahoo response was not archived, so the precise point at which Yahoo produced the placeholder cannot be proven from these CSVs alone.
- The placeholder affects daily indicators if included. The largest direct impact is around that date: relative volume is zero on the fake bar, and the zero true range pushes ATR down. Its 20-row volume effect expires shortly afterward; EMA and ATR effects decay over subsequent observations. By the final available bar, December 4, 2026, 217 NIFTY reference sessions had elapsed, so these recursive indicator effects are negligible for the current scan.
- All ten stocks with fewer than 252 rows begin on their exchange listing date. Their short histories are listing-limited, not evidence of missing earlier Yahoo history.
- The 48 dates missing from seven stock CSVs are all present in the local NIFTY50 reference. February 1, 2025 was a confirmed special live NSE session; March 15, 2024 was not an NSE holiday. FORCEMOT.NS has a substantial provider/data gap. For the other missing security-day rows, the files alone cannot distinguish a zero-trade security day from a vendor omission.
- Both maintained downloader scripts currently use `auto_adjust=True`, but existing files do not include enough metadata to verify the adjustment history of the stored rows.
- The existing `test_root_matches_the_reel` failure is an exact-root-layout assertion. It fails because the already-present, untracked `nse-trader/` and `trader/` directories are outside the original US project layout. `tests/test_repo.py` was not changed.

## 1. January 15, 2026: session and row inspection

NSE’s January 12 circular explicitly made Thursday, January 15 a Capital Market trading holiday. The local index data also has January 14 followed by January 16, with no January 15 row. This is consistent with the official exchange notice.

I read every stock CSV that contains January 15 (445 files) and compared the day against the previous date. Results:

- All **445/445** rows have `Open = High = Low = Close`.
- All **445/445** rows have `Volume = 0`.
- All **445/445** stock closes exactly equal that symbol’s January 14 close.
- There is no January 15 row in `NIFTY50.csv`.

Examples from the stored files:

| Symbol | Jan 14 close | Jan 15 OHLC | Jan 15 volume | Jan 16 close |
| --- | ---: | ---: | ---: | ---: |
| AADHARHFC.NS | 477.50 | 477.50 / 477.50 / 477.50 / 477.50 | 0 | 473.10 |
| RELIANCE.NS | 1,452.0862 | 1,452.0862 / 1,452.0862 / 1,452.0862 / 1,452.0862 | 0 | 1,451.1903 |

Prices are the adjusted values stored in the CSVs. All 445 affected symbols are listed in [data_quality_report.csv](data_quality_report.csv) under `DATE_NOT_IN_INDEX_CALENDAR`; this file provides the complete symbol list without duplicating hundreds of names here.

### Likely source

The download pipeline uses `yfinance.download(..., interval="1d", auto_adjust=True)` in [data_loader.py](../data_loader.py). Its stock extraction function selects the ticker’s returned columns and writes those rows to CSV; it does not synthesize dates or fill missing sessions. The index downloader also writes Yahoo’s returned rows directly after column selection. The installed yfinance version inspected was 1.8.0; its `auto_adjust` helper rescales price columns but does not add rows. Therefore the common, all-symbol placeholder most likely came from Yahoo’s chart data or a Yahoo-side response transformation. Because the raw Yahoo payload was not saved, attributing the row to Yahoo rather than some earlier preprocessing cannot be made conclusive.

The event is best classified as a **non-trading-date vendor/data artifact**, not as a real session. Keep it excluded from any future indicator calculations or research dataset by a date-quality rule after review; no row has been removed in this phase.

### Indicator impact

To estimate the impact, I calculated the existing [indicators.py](../indicators.py) outputs twice in memory for each of the 445 files: once with the row and once without it. The comparison below is the January 16 output with the row included minus the output with the row omitted. Values are in each stock’s stored price units; this exercise did not write to the source CSVs.

| Indicator | Median Jan 16 difference | Mean absolute difference | 95th percentile absolute difference | Largest absolute difference |
| --- | ---: | ---: | ---: | ---: |
| EMA20 | −0.573 | 4.329 | 15.998 | 128.117 |
| EMA50 | −0.334 | 3.082 | 10.091 | 85.297 |
| Relative volume | +0.034 | 0.055 | 0.151 | 2.020 |
| ATR14 | −1.375 | 2.912 | 9.602 | 60.050 |

Interpretation:

- On January 15 itself, relative volume evaluates to **0** because the bar’s volume is zero. The scanner uses a 20-row prior-volume mean (`Volume.shift(1).rolling(20)`), so the zero is then part of the denominator window for the next 20 observations. That lowers average volume and can overstate relative volume on subsequent real bars during that window.
- The repeated close adds an extra EMA observation. This moves EMA20/EMA50 toward the carried-forward close and shifts later values. The effect decays with the EMA recurrence.
- The bar’s true range is zero. The existing Wilder ATR recurrence therefore reduces the previous ATR by one fourteenth at that step. The following ATR values carry a decaying effect.
- On the last available date, December 4, 2026, the rolling relative-volume window has long since moved past January 15. The 217 subsequent NIFTY sessions have also made the EMA and ATR effects immaterial for the current scan, though they remain relevant to historical calculations around the event.

## 2. Historical coverage below 252 rows

Each file’s first date equals the security’s exchange listing/trading start date in the sources checked. These histories are short because the securities became listed in late 2025 or 2026, not because earlier listed history is absent from the files.

| Symbol | First date | Last date | Rows | Assessment |
| --- | --- | --- | ---: | --- |
| BHARATCOAL.NS | 2026-01-19 | 2026-12-04 | 216 | Listing-limited; NSE trading effective Jan 19, 2026. |
| CLEANMAX.NS | 2026-03-02 | 2026-12-04 | 187 | Listing-limited; listed Mar 2, 2026. |
| CMPDI.NS | 2026-03-30 | 2026-12-04 | 169 | Listing-limited; NSE listing effective Mar 30, 2026. |
| FRACTAL.NS | 2026-02-16 | 2026-12-04 | 197 | Listing-limited; NSE listing effective Feb 16, 2026. |
| ICICIAMC.NS | 2025-12-19 | 2026-12-04 | 236 | Listing-limited; listed Dec 19, 2025. |
| MEESHO.NS | 2025-12-10 | 2026-12-04 | 243 | Listing-limited; listed Dec 10, 2025. |
| VAML.NS | 2026-06-15 | 2026-12-04 | 119 | Listing-limited; Vedanta demerger listing effective Jun 15, 2026. |
| VEDPOWER.NS | 2026-06-15 | 2026-12-04 | 119 | Listing-limited; Vedanta demerger listing effective Jun 15, 2026. |
| VISL.NS | 2026-06-15 | 2026-12-04 | 119 | Listing-limited; Vedanta demerger listing effective Jun 15, 2026. |
| VOGL.NS | 2026-06-15 | 2026-12-04 | 119 | Listing-limited; Vedanta demerger listing effective Jun 15, 2026. |

Listing evidence: [BCCL company filing](https://nsearchives.nseindia.com/corporate/COALINDIA_19012026111242_listingbccl.pdf), [Clean Max filing](https://nsearchives.nseindia.com/corporate/ixbrl/INTEGRATED_FILING_INDAS_209202_04112026000311_iXBRL_WEB.html), [CMPDI NSE circular](https://nsearchives.nseindia.com/content/circulars/CML73483.pdf), [Fractal NSE circular](https://nsearchives.nseindia.com/content/circulars/CML72790.pdf), [ICICI AMC filing](https://nsearchives.nseindia.com/corporate/ICICI2022_19122025113528_NSEBSE_19122025.pdf), [Meesho NSE filing](https://nsearchives.nseindia.com/corporate/MEESHO_17022026131637_MLIntimationchangeinCIN17Feb2026.pdf), and [Vedanta filing covering the four demerged entities](https://nsearchives.nseindia.com/corporate/VAML_13112026163748_FR30092026.pdf).

These names should be excluded from any 252-session minimum universe until they have sufficient actual history; no backfill is inferred.

## 3. Seven symbols with missing NIFTY reference dates

These 48 dates occur in NIFTY50.csv, so they are not ordinary market-wide holiday gaps. A date on the index does not prove that a particular stock traded; the CSVs alone cannot distinguish a security with no eligible trades from a missing Yahoo record. We did not download exchange bhavcopies to resolve that distinction.

| Symbol | Missing date(s) | Interpretation |
| --- | --- | --- |
| AEGISLOG.NS | 2025-02-01 | NSE held a special live session for the Union Budget; security-level no-trade vs vendor omission unresolved. |
| EMCURE.NS | 2025-02-01 | Same special session; security-level cause unresolved. |
| IGIL.NS | 2025-02-01 | Same special session; security-level cause unresolved. |
| ITCHOTELS.NS | 2025-02-01 | Same special session; security-level cause unresolved. |
| PVRINOX.NS | 2024-03-15; 2025-02-01 | Mar 15 was a Friday and is absent from NSE’s 2024 capital-market holiday list; Feb 1 was a special session. Both security-day causes unresolved. |
| RRKABEL.NS | 2024-03-15; 2025-02-01 | Same dates and interpretation as PVRINOX.NS. |
| FORCEMOT.NS | 41 NIFTY dates, 2023-12-07 through 2024-02-06 | Extended data gap, not a market-wide holiday period. Strong vendor/data-quality concern. |

NSE confirmed a live market from 09:15 to 15:30 on the Saturday **February 1, 2025** in [Circular NSE/CMTR/65729](https://nsearchives.nseindia.com/content/circulars/CMTR65729.pdf); NSE Indices also said its end-of-day indices would be computed that day ([NIFTY Indices release](https://www.niftyindices.com/Press_Release/ind_prs24012025_3.pdf)). The official [2024 NSE holiday list](https://nsearchives.nseindia.com/content/circulars/CMTR59722.pdf) does not include March 15. Those dates therefore cannot be explained as exchange holidays.

FORCEMOT.NS has 41 dates present in the NIFTY50 file but absent from its own CSV during the stated interval. The surrounding stock file also contains repeated stale bars at 3,327.515625 with zero volume on Dec 1–6, 2023 and Feb 7–13, 2024; nonzero-volume bars resume Feb 14. This pattern is more consistent with a feed gap/placeholders than a clean series of traded daily bars. It is not proof of the specific provider failure or whether the security had no trades during every missing session. The exact missing dates remain visible in the previous CSV report as the FORCEMOT.NS `MISSING_INDEX_SESSION` details (that report caps displayed date lists); they are: 2023-12-07, 08, 11–15, 18–22, 26–29; 2024-01-01–05, 08–12, 15–19, 23–25, 29–31; and 2024-02-01, 02, 05, 06.

## 4. Adjusted OHLC behavior and verifiability

Both [data_loader.py](../data_loader.py) and [download_market_index.py](../download_market_index.py) pass `auto_adjust=True` to `yfinance.download`.

In the installed yfinance 1.8.0 implementation, `auto_adjust` calculates a per-row factor:

```text
factor = Adj Close / Close
Open  = Open  × factor
High  = High  × factor
Low   = Low   × factor
Close = Adj Close
```

The transformation preserves the `Volume` column as received. The adjustment factor generally incorporates split and dividend adjustments represented in Yahoo’s `Adj Close`; it puts OHLC prices on an adjusted basis rather than retaining the exchange’s raw historical traded prices. See the [yfinance adjustment implementation](https://github.com/ranaroussi/yfinance/blob/main/yfinance/utils.py).

The existing CSVs contain only `Date, Open, High, Low, Close, Volume`. They contain no raw `Close`, `Adj Close`, adjustment factor, corporate-action ledger, raw Yahoo response, yfinance version, or retrieval timestamp. Therefore:

- The current downloader configuration is consistent across stock and index downloads.
- It is not possible to establish from existing CSV contents alone whether every row was produced by that configuration or by the same yfinance/Yahoo adjustment history.
- It is not possible to independently reconstruct the raw traded OHLC or confirm historical split/dividend adjustment revisions.
- Because Yahoo may revise adjusted histories, a later download could differ even with the same option. No such download was made here.

## 5. Existing test failure

`tests/test_repo.py::Repo::test_root_matches_the_reel` builds the exact root directory list and compares it with the original US day-trading package list. The expected list excludes `nse-trader/` and `trader/`. Both directories were already present and reported untracked before the Phase 1 work; they are part of this NSE project workspace, not changes made to the test or original US modules. The failure is therefore an existing repository-layout test incompatibility with the expanded workspace. The test file remains unchanged.

## Recommendations and unresolved questions

1. Treat January 15, 2026 as a non-trading date and exclude its placeholder rows from future analysis after an explicitly reviewed data-cleaning rule is approved. Do not overwrite the raw files; preserve a separate cleaned view or flag.
2. Use an official NSE trading calendar, including exceptional closures and special weekend sessions, instead of using NIFTY50 dates as the calendar proxy.
3. For each missing security-day and for the FORCEMOT.NS gap, compare the security’s NSE bhavcopy or another licensed exchange-source record before deciding whether no trade occurred or Yahoo omitted data. This check was deliberately not performed because it would require retrieving security-level historical records.
4. Add adjustment provenance to any future ingestion metadata: provider, retrieval timestamp, yfinance version, `auto_adjust` value, raw/adjusted price fields, and corporate-action data/version.
5. Keep newly listed symbols out of long-lookback checks until they satisfy the required real-session history.

**Unresolved:** The raw Yahoo payloads and request timestamps are unavailable; exact Yahoo vs intermediate transformation responsibility for the Jan 15 placeholders cannot be conclusively pinned down. Security-level trades on the missing dates and within the FORCEMOT gap are also not established by the local files. Adjustment provenance for historical rows cannot be reconstructed.
