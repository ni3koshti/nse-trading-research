# NSE Fundamental Import and Balanced Scoring

The fundamental module is separate from OHLCV ingestion and technical scanning.
It stores filings and observations in the existing ignored SQLite database.

## XBRL import

```powershell
$env:PYTHONPATH="C:\Trading\day-trader-skill\nse-trader"
python -m fundamental_cli xbrl "C:\path\to\filing.xml" `
  --db C:\Trading\day-trader-skill\nse-trader\data\free_nse\nse_pipeline.sqlite3 `
  --isin INE000000001 --symbol TEST --company "Test Limited" `
  --filing-type ANNUAL --consolidated `
  --publication-timestamp "2025-05-20T10:00:00+05:30" `
  --source-url "https://www.nseindia.com/"
```

ZIP files containing XML/XBRL documents are accepted. Unsupported concepts are
reported; they are never invented or assigned zero values.

## Screener CSV import

The CSV is a manual export. It must include an `NSE Code` or symbol/ticker
column. No Screener website scraping is performed.

```powershell
python -m fundamental_cli screener "C:\path\to\screener.csv" `
  --db C:\Trading\day-trader-skill\nse-trader\data\free_nse\nse_pipeline.sqlite3 `
  --source-url "Manual Screener export"
```

## Snapshot

```powershell
python -m fundamental_cli snapshot `
  --db C:\Trading\day-trader-skill\nse-trader\data\free_nse\nse_pipeline.sqlite3 `
  --output C:\Trading\day-trader-skill\nse-trader\data\free_nse\fundamental_snapshot.json
```

Snapshots preserve source references and reason codes. `QUALIFIED`, `REVIEW`,
and `DISQUALIFIED` are based on explicit coverage and risk checks.

## Data limitations

- NSE XBRL taxonomies vary; only supported concepts are imported.
- Reporting-period and publication timestamps must be supplied or verified.
- Consolidated and standalone statements are stored separately.
- Screener exports are current snapshots and are not point-in-time backtest data.
- Missing metrics remain missing.
- Liquidity uses existing validated `daily_bars`; the fundamental engine never
  creates or downloads price history.
