# Phase 3 NSE Swing Scanner

This scanner reuses the existing shared indicator engine and the existing
breakout/pullback strategy concepts. It does not place orders or create trade,
stop-loss, target or position-size instructions.

## Technical-development scan

```powershell
$env:PYTHONPATH="C:\Trading\day-trader-skill\nse-trader"
python -m swing_scanner_cli `
  --mode technical-development `
  --cutoff 2026-12-04 `
  --output C:\Trading\day-trader-skill\nse-trader\data\swing_scan.json
```

## Fundamental-qualified scan

```powershell
python -m swing_scanner_cli `
  --mode fundamental-qualified `
  --fundamental-db C:\Trading\day-trader-skill\nse-trader\data\fundamental_validation\phase21.sqlite3 `
  --cutoff 2026-12-04 `
  --output C:\Trading\day-trader-skill\nse-trader\data\swing_scan_fundamental.json
```

The output distinguishes:

- `technical-development`: signals generated for validated OHLCV only.
- `fundamental-qualified`: a result is eligible only when the latest
  fundamental snapshot says `QUALIFIED`.

## Implemented methods

- Momentum Breakout:
  - close above EMA50;
  - close above SMA200;
  - close above prior 20-session high;
  - volume >= 1.5x prior 20-volume average;
  - RSI threshold;
  - bullish Nifty and completed weekly confirmation.
- EMA20 Pullback:
  - EMA20 > EMA50;
  - close above EMA50 and SMA200;
  - prior close near or below EMA20;
  - current close above EMA20;
  - configured RSI minimum;
  - bullish Nifty and completed weekly confirmation.

Momentum uses the close 126 sessions ago versus a close at or after the latest
five sessions, divided by the trailing daily-return standard deviation.
Relative strength subtracts Nifty momentum from stock momentum.

Rankings are separate for breakout and pullback matches. They use no
fundamental score unless a future snapshot explicitly approves that integration.
