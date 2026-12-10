# Phase 4.1 NSE data foundation policy

## Verified source formats

Implementation was checked against NSE's UDiFF Bhavcopy File Format workbook
(`UDiFF_trade_and_Bhavcopy_file_formats_20260630115803.xlsx`, published on NSE
30 June 2026), the official `New Bhavcopy Format readme.xlsx`, and an actual
NSE **CM-UDiFF Common Bhavcopy Final** ZIP for 4 December 2026. The actual ZIP
member is one ASCII CSV with one header row and 3,732 data records. Its 34
headers, in order, are fixed in `schema.UDIFF_FIELDS`; no header aliasing or
column guessing is performed. The included fixture is an unmodified copy of
that official daily sample, not a synthetic dataset.

Field/type mapping from the official workbook:

| Fields | UDiFF type | CM handling |
|---|---|---|
| `TradDt`, `BizDt`, `XpryDt`, `FininstrmActlXpryDt` | `VARCHAR(10)`, YYYY-MM-DD | Dates parsed strictly; expiry fields must be blank in CM |
| `Sgmt`, `Src`, `FinInstrmTp`, `SctySrs`, `OptnTp`, `SsnId` | `VARCHAR(5)`, `VARCHAR(10)`, `VARCHAR(5)`, `VARCHAR(4)`, `VARCHAR(2)`, `VARCHAR(2)` | Scope and session values checked; non-EQ series excluded by policy |
| `FinInstrmId`, `NewBrdLotQty` | `NUMERIC(10)`, `NUMERIC(12)` | Integer validation; CM instrument ID and positive lot size required |
| `ISIN`, `TckrSymb`, `FinInstrmNm` | `VARCHAR(12)`, `VARCHAR(12)`, `VARCHAR(50)` | Required for CM; symbol syntax checked |
| `StrkPric`, all price fields (`OpnPric` through `SttlmPric`, including conditional fields) | `NUMERIC(25,6)` | OHLC strictly positive; CM-only conditional values must be blank where the workbook marks CM blank |
| `OpnIntrst`, `ChngInOpnIntrst`, `TtlTradgVol`, `TtlNbOfTxsExctd` | `NUMERIC(25)` | Integer values; volume and trade counts non-negative |
| `TtlTrfVal` | `NUMERIC(25,6)` | Non-negative numeric value |
| `Rmks`, `Rsvd1`–`Rsvd4` | `VARCHAR(150)`, `VARCHAR(50)` each | Remarks accepted; reserved fields blank as specified |

The 34 exact ISO column identifiers and sequence are in `schema.py`, and the
parser requires exact header equality. The actual sample had `Sgmt=CM`,
`Src=NSE`, `FinInstrmTp=STK`, and `SsnId=F1` on all 3,732 rows. It included
2,787 `EQ` rows and other series (for example `SM`, `BE`, `ST`, `GS`, `GB`,
`BZ`); this is why instrument type alone is not treated as sufficient evidence
that a row is ordinary equity.

Verification artifacts and sources:

- UDiFF field-format workbook (official NSE Forms & Formats):
  [download](https://nsearchives.nseindia.com/web/mediaattachment/2026-06/UDiFF_trade_and_Bhavcopy_file_formats_20260630115803.xlsx), SHA-256 `B9F2FA369AF20381374CDB40C3EBC96C43029401E057225599CFE63B288BA3E8`.
- NSE New Bhavcopy Format readme workbook, SHA-256 `0296569111DCD4100AE569F32F40F013124BFD5CF1FB1372C9E3667236770C87`.
- Actual final Bhavcopy fixture, SHA-256 `CB12F47B2B9924E993F110FDF6434F67419F4DD9F7D62B0D4EA13A6CF9EC73D5`.
- [NSE All Reports](https://www.nseindia.com/all-reports) labels the CM-UDiFF Common Bhavcopy Final ZIP and the daily report date.
- [NSE Historical Index Data](https://www.nseindia.com/reports-indices-historical-index-data) was inspected with the NIFTY 50 selection and a real four-session range.

The workbook specifies `TradDt`/`BizDt` as YYYY-MM-DD strings; `Sgmt`, `Src`,
`FinInstrmTp`, `TckrSymb`, `SctySrs`, and `SsnId` as bounded VARCHAR fields;
the four OHLC fields as NUMERIC(25,6); and `TtlTradgVol` as NUMERIC(25). The
CM standard values used for scope are `Sgmt=CM`, `Src=NSE`, and
`FinInstrmTp=STK`. The workbook describes session IDs I1/F1/I2/F2 (interim or
final session 1/2). `SctySrs` has no enumerated standard-value list in the
verified workbook. The sample contains EQ, SM, BE, BZ, and multiple debt and
other series. Therefore the importer treats only `EQ` as in-scope for this
initial paper research universe; other well-formed series are counted and
excluded, not falsely called invalid. Invalid series syntax/length fails the
file. Changing the supported equity-series policy requires review.

NSE's official Historical Index Data CSV was obtained for NIFTY 50 over the
2025-12-07 to 2026-12-07 range. Its actual header, encoding, date and numeric
formats are documented in the Phase 4.1.2 section below and the attributed
fixture README; the importer accepts that CSV schema.

## Provenance and immutable input

`archive_source` copies source bytes to `data/paper_trading/source_files/` in a
SHA-256 content-addressed path and writes source/provider, UTC retrieval time,
session/range label, original filename, adjustment status, and digest metadata.
Exact repeated imports are idempotent. Different bytes cannot overwrite a
previous archive; derived raw/index import files include the source hash in
their names, so replacement source files are retained as separate versions.
Raw execution bars preserve official OHLC and volume as parsed, including
zero-volume rows (marked `zero_volume=true`). They are never forward-filled
or changed by adjustment code. The single-day reference fixture is preserved
under `tests/fixtures/`.

No Yahoo fallback is provided. No existing `yfinance auto_adjust=True`
historical data may be used as input, indicator warm-up, or a bridge into this
raw NSE time series. Raw NSE bars serve execution-price reference only.

## Corporate actions and indicator basis

Corporate actions are stored in an append-only registry and must reference
immutable archived official source bytes. Records include announcement date,
public timestamp and timezone when available, ex-date, verified terms, official
source reference/hash, review and approval timestamps. Caller-supplied
verification booleans are not accepted as proof. Coverage separately records
verified action periods or verified no-action periods; missing coverage remains
unknown and blocks eligibility. Rights, mergers, demergers and other complex
actions require manual review and block adjustment.

For split/bonus ratio `new_shares / old_shares`, OHLC before the ex-date is
multiplied by its reciprocal and volume by the share multiplier. For a cash
dividend `D`, the continuity factor is `F = (verified previous close - D) /
verified previous close`; earlier OHLC is multiplied by F and volume is
unchanged. No factor is inferred from price gaps. Actions become available only
when public by the signal-date close and after the ex-date. An after-close
notice cannot affect that day's signal; if only a date is known, availability
is deferred to the next session. Raw NSE execution bars are never modified.
Split/bonus position transformations affect quantity and per-share entry/stop
values; fractional quantities require review. Dividend entitlement is recorded
separately from trade P&L.

The strategy adapter and adjusted-history writer do not accept caller rows,
hashes, basis labels, calendars, or verification booleans. They revalidate
archived raw NSE sources and require the official Nifty calendar, a persisted
approved identity mapping, source-backed corporate-action coverage, and at
least 252 valid sessions. No Yahoo-adjusted history is accepted or merged.

## Eligibility and session quality

Only observed valid stock bars dated on actual imported official Nifty sessions
count toward the 252-session minimum. Missing sessions are not filled. Zero
volume rows are preserved and flagged; they cannot confirm volume signals.
Unknown identity or corporate-action coverage blocks eligibility. Current
readiness is zero eligible symbols; the actual counts are in the Phase 4.1.2
remediation section below.

## Import commands

Run from repository root after downloading the official final ZIP and
NIFTY 50 historical CSV/table export manually from NSE:

```powershell
$env:PYTHONPATH = "$PWD\nse-trader"
python -m paper_trading.cli bhavcopy "C:\path\to\BhavCopy_NSE_CM_0_0_0_YYYYMMDD_F_0000.csv.zip" --session YYYY-MM-DD
python -m paper_trading.cli nifty50 "C:\path\to\verified_nifty50_export.csv" --session YYYY-MM-DD
```

The Nifty command must use the actual verified NSE export schema described in
the Phase 4.1.2 addendum below. Neither command connects to Yahoo, a broker,
or a trading API.

## Phase 4.1.2 remediation and superseding corrections

The earlier Nifty CSV limitation above is superseded: an actual official NSE
CSV export was downloaded and inspected. Its header is `Date ,Open ,High ,Low
,Close ,Shares Traded ,Turnover (₹ Cr)` (whitespace trimmed), encoding UTF-8,
date format `DD-MMM-YYYY`, decimal-point numeric values, Indian-comma grouped
shares and turnover in ₹ crore. The 15,893-byte attributed fixture has 246
rows dated 2025-12-08 through 2026-12-04. The source URL and digest are in
`tests/fixtures/README.md`.

Bhavcopy parsing requires valid non-empty `BizDt` equal to `TradDt` and a
positive `SttlmPric`. Supplied source hashes are recomputed and compared with
the actual source bytes. The CLI archives source bytes first, verifies the
content-addressed archive metadata and bytes, and parses that archived copy.
Imported raw rows carry ISIN, instrument ID, source hash and source filename;
OHLCV is preserved verbatim. New imports use a versioned output filename so
the previous raw import is not overwritten. Import metadata and hashes alone
do not authorize eligibility: every official input also needs a persisted
`approve-source` review record tied to the archived digest, reviewer and NSE
HTTPS source reference.

Eligibility no longer accepts caller-supplied verification booleans, hashes,
adjusted rows or session-calendar lists as proof. It revalidates archived
Bhavcopy sources and imported Nifty rows, uses the official index dates as the
session calendar, and requires persisted source-backed security approval and
corporate-action coverage records. Unknown action coverage blocks use;
absence of a logged action is not evidence of a no-action period. Zero-volume
bars stay in raw history and are excluded from volume-confirmed signals.

Corporate-action entries now capture announcement date, optional public
timestamp with timezone, ex-date, archived official source reference/hash,
reviewer/review time and separate approval time. An after-close announcement
cannot affect that day's signal; when only a date is known, availability is
deferred to the next session. The price factor for a cash dividend remains
`F = (previous close - dividend) / previous close`; earlier OHLC is multiplied
by F and volume is unchanged. No adjustment factors are inferred from gaps.

Readiness remains blocked: one official stock session exists in the project,
the newly imported official Nifty fixture supplies 246 sessions, no stock has
252 verified sessions, and no approved identity or corporate-action coverage
records have been imported. Existing Yahoo-adjusted datasets are excluded.

## Phase 4.1.3.1 trust gate (supersedes approval instructions above)

The earlier `approve-source` command and local approval-log workflow are
disabled. An NSE-looking URL, caller-supplied provider/reviewer, file hash,
local JSON record, or successful parse does not establish trust. The legacy
`approve_official_source()` call now fails closed and
`has_official_source_review()` does not accept unsigned JSONL events. Corporate
action, security-identity, and coverage registry writes/reads are also blocked
until authenticated reviewer keys and an independently protected checkpoint
are provisioned.

The controlled acquisition helper is currently limited to recording
`TRANSPORT_CAPTURED_UNTRUSTED` observations from exact allowlisted HTTPS NSE
hosts; it does not create a signed acquisition receipt. Manual imports are
`STAGED_UNVERIFIED`. Neither state is eligible for a strategy input. HTTPS
transport and SHA-256 provide transport/integrity evidence, not an NSE digital
signature. Do not use any paper-trading data for signal generation until the
protected trust service and checkpoint are implemented and provisioned, and
an independent audit accepts them.
