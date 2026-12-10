# Phase 5.0A: Configurable technical scans

This is an additive, research-only scanner. It reads normalized CSV files and
does not establish paper-trading eligibility. Current repository normalized
history is labelled with its recorded price-adjustment status; a scan manifest
always declares `RESEARCH_ONLY_NOT_VERIFIED_OFFICIAL_NSE` and
`paper_trading_eligible: false`.

Profiles are JSON only in Phase 5.0A. The evaluator accepts a fixed vocabulary
of fields, operators, indicators, and rolling windows. It never evaluates code
or expressions supplied as strings. Evaluation is restricted to a completed
session supplied with `--cutoff-session`, and a symbol must have a valid bar on
that exact date to be evaluated. Every profile declares
`minimum_valid_observations` (minimum 2) and `zero_volume_policy` (`reject` or
`allow_price_only`). A profile using Volume or relative volume cannot allow a
zero-volume cutoff bar.

## Existing indicator reuse

Existing EMA20, EMA50, RSI14, MACD (12,26,9), relative volume (current volume
over the preceding 20-observation mean), ATR14 (Wilder smoothing), and prior
20-session high calculations are produced by `strategies.common.add_indicators`.
This package does not change those functions or the frozen Breakout/Pullback
signal definitions. Phase 5.0B is reserved for additional indicators.

## Profile grammar

Top-level keys: `schema_version`, `name`, `version`, `evaluation`, `conditions`.
Evaluation mode must be `completed_session`. Condition objects are nested
`{"all": [...]}` (AND) or `{"any": [...]}` (OR) groups, or leaves containing
`id`, `op`, `left`, and `right`. Supported operations are `gt`, `gte`, `lt`,
`lte`, `eq`, `ne`, `crosses_above`, and `crosses_below`.

Operands are numeric literals, fields with an optional non-negative session
`offset`, or rolling `max`/`min` over OHLCV with `window` and optional `offset`.
Offset zero is the current completed session. For a rolling operand, the window
ends at the row `offset` sessions ago; e.g. `High`, `window: 20`, `offset: 1`
means the previous 20 observations excluding the current row. Offsets count
expected sessions from an explicitly supplied calendar, not just available
stock rows. Missing stock sessions remain gaps and are never forward-filled.
Offsets, crossovers, and rolling operations return `UNKNOWN_DATA` unless the
caller provides a session calendar whose exact file hash matches
`--calendar-sha256`. The hash establishes file integrity; it does not
authenticate the calendar's source or prove official NSE status. Missing or
invalid observations in the expected session sequence make that symbol's
result `UNKNOWN_DATA`.

Output states are `MATCHED`, `NOT_MATCHED`, `INELIGIBLE`, or `UNKNOWN_DATA`.
Insufficient history is ineligible. Invalid/missing market data and unresolved
symbol collisions are unknown. `matched` is true only for `MATCHED`.

The Phase 5.0A indicator vocabulary is the existing library only: `EMA20`,
`EMA50`, `RSI14`, `MACD`, `MACD_SIGNAL`, `RELATIVE_VOLUME`, and `ATR14`, along
with OHLCV. SMA and the other new indicators are deferred to Phase 5.0B.

## Example

```json
{
  "schema_version": 1,
  "name": "volume_breakout_research",
  "version": "1.0.0",
  "minimum_valid_observations": 252,
  "zero_volume_policy": "reject",
  "evaluation": {"mode": "completed_session"},
  "conditions": {
    "all": [
      {"id": "trend", "op": "gt", "left": {"field": "EMA20"}, "right": {"field": "EMA50"}},
      {"id": "prior_high_break", "op": "gt", "left": {"field": "Close"},
       "right": {"rolling": "max", "field": "High", "window": 20, "offset": 1}},
      {"id": "volume", "op": "gt", "left": {"field": "RELATIVE_VOLUME"}, "right": 1.5}
    ]
  }
}
```

Run with:

```powershell
python -m technical_scans.cli --profile .\scan_profiles\volume_breakout_research.json `
  --data-dir .\data\processed --cutoff-session 2026-12-04 `
  --universe .\data\nifty500_universe.csv `
  --calendar .\data\processed\nse_trading_calendar.csv `
  --calendar-sha256 <verified-calendar-file-sha256> `
  --output-dir .\reports\technical_scans\volume_breakout_research
```

Run from `nse-trader` so the existing `strategies` package is importable.
Each output row includes actual condition operands/values and state, observation
counts, missing sessions, zero-volume count, invalid observations, source file
and hash, price basis, and quality reason. The manifest includes input CSVs,
exact and canonical universe hashes, exact profile, calendar, scanner modules,
the reused indicator module, and Python/pandas/NumPy versions.

The caller must verify the session sequence before pinning its hash. A matching
hash proves byte identity only; this scanner does not authenticate the
calendar's source. Repository research history and its calendar are not
verified official NSE paper-trading data.

