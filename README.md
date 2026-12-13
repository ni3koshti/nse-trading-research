# NSE Fundamental-First Swing Trading Research Platform (V1.0)

Local research, fundamental screening, technical swing scanning, trade planning, backtesting, and automated EOD data-pipeline platform for **NSE Indian equities**.

- **Manual trading only** — research and trade-plan generation with zero automated order placement or broker execution.
- **Official NSE data pipeline** — CM-UDiFF & Legacy CM Bhavcopy (`EQ` / `SM`), official NIFTY 50 index close, official NSE security masters (`INE*` corporate equities), corporate-action audit, and isolated price-basis storage under `nse-trader/data/free_nse/`.
- **Two initial strategies**: Momentum Breakout and EMA20 Pullback with completed weekly trend confirmation and NIFTY 50 market-regime gating.
- **Separate fundamental qualification**: Sector-specific scoring (`nse-trader/fundamentals.py`) for General Corporates, Banks, NBFCs, and Insurance companies, requiring explicit user approval before updating the active watchlist.

## Repository Layout

```text
nse-trader/
  app/                 Streamlit dashboard, service layer, charts, SQLite watchlist & journal
  automation/          Daily pipeline, 5-year NSE backfill, quarterly refresh, Windows scheduler & locks
  backtest/            Walk-forward simulation, execution costs, portfolio & reconciliation engine
  free_data_pipeline/  Official NSE Bhavcopy parser, SQLite registry, source hashes
  paper_trading/       Provenance, corporate actions, trust signing & audit test suite
  provider_pilot/      Read-only instrument mapping & cross-check pilot
  reports/             Baseline Phase 3/4 backtests & data-quality validation reports
  scripts/             Start-Dashboard.ps1 and Manage-NseTasks.ps1 (Windows Task Scheduler)
  strategies/          Momentum Breakout and EMA20 Pullback strategy modules
  technical_scans/     Validated OHLCV scanning, compiler & evaluator
  fundamentals.py      Fundamental scoring & Screener/XBRL importer
  swing_scanner.py     Daily post-close swing scanner
  trade_planning.py    Position sizing, ATR/Swing/EMA20/Breakout stops & cost estimation
tests/                 Unit and integration tests for NSE V1.0 engines, dashboard & automation
```

## Documentation

- [nse-trader/startup.md](nse-trader/startup.md) — Environment activation and daily/dashboard operating guide
- [nse-trader/FUNDAMENTALS.md](nse-trader/FUNDAMENTALS.md) — Fundamental qualification framework and sector scoring rules
- [nse-trader/SWING_SCANNER.md](nse-trader/SWING_SCANNER.md) — Swing scanner rules, weekly confirmation, and market regime
- [nse-trader/TRADE_PLANNING.md](nse-trader/TRADE_PLANNING.md) — Trade planning, sizing, stops, and cost calculation contracts
- [nse-trader/paper_trading/DATA_POLICY.md](nse-trader/paper_trading/DATA_POLICY.md) — Price-basis separation and corporate-action policy

## Environment & Dashboard Startup

Dependencies are listed in [nse-trader/requirements.txt](nse-trader/requirements.txt) and [nse-trader/paper_trading/requirements-trust.txt](nse-trader/paper_trading/requirements-trust.txt).

Start the local Streamlit dashboard (`http://127.0.0.1:8501`):

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File nse-trader\scripts\Start-Dashboard.ps1
```

Or launch directly with the project virtual environment:

```powershell
C:\Trading\.venv\Scripts\python.exe -m streamlit run nse-trader\app\dashboard.py
```

## Windows Task Scheduler Automation

Install user-level scheduled tasks (Mon–Fri `18:30` daily pipeline; `Jan 1 / Apr 1 / Jul 1 / Oct 1` `19:00` quarterly fundamental check):

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File nse-trader\scripts\Manage-NseTasks.ps1 -Action install
powershell.exe -NoProfile -ExecutionPolicy Bypass -File nse-trader\scripts\Manage-NseTasks.ps1 -Action status
```

## Running Tests

```powershell
C:\Trading\.venv\Scripts\python.exe -B -m unittest discover -s tests -t tests
C:\Trading\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider nse-trader\paper_trading\tests
```

## License & Upstream Attribution

This repository originated from [Jakeschincariol/day-trader-skill](https://github.com/Jakeschincariol/day-trader-skill) and retains the MIT License in [LICENSE](LICENSE) (Copyright (c) 2026 Jake Schincariol).
