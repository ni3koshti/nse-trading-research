# Configurable technical scans

This is a research-only scanner. It reads normalized CSV files and does not
establish paper-trading eligibility. A scan manifest always declares
`RESEARCH_ONLY_NOT_VERIFIED_OFFICIAL_NSE` and
`paper_trading_eligible: false`.

Profiles are JSON only. The evaluator accepts a fixed vocabulary of fields,
operators, indicators, and derived operands; it never evaluates code or
expressions supplied as strings. Evaluation is restricted to a completed
session supplied with `--cutoff-session`, and a symbol must have a valid bar on
that exact date to be evaluated. Every profile declares
`minimum_valid_observations` (minimum 2) and `zero_volume_policy` (`reject` or
`allow_price_only`). A profile using Volume or a volume-dependent indicator
cannot allow a zero-volume cutoff bar.

## Capability matrix

| Capability | Status | Syntax / behavior |
|---|---|---|
| AND / OR / NOT | Supported | Nested `all`, `any`, and `not` groups; NOT preserves `UNKNOWN_DATA`. |
| Scalar comparisons | Supported | `gt`, `gte`, `lt`, `lte`, `eq`, `ne`. |
| Ranges | Supported | `between` is inclusive; `outside` is strictly outside `[lower, upper]`. |
| Indicator-to-indicator comparisons | Supported | Both operands may be registered indicators or OHLCV fields. |
| Current-session crossovers | Supported | `crosses_above` and `crosses_below`, using the prior and current completed rows. |
| Recent crossover lookback | Supported | Optional `lookback` counts completed sessions including cutoff; crossing offsets are reported. |
| Historical offsets | Supported | Field operand `offset` counts completed sessions before cutoff. |
| Percentage change / distance | Supported | Causal derived operands, described below. |
| Rolling highs / lows | Supported | Trailing `max` / `min` over OHLCV fields with an optional offset. |
| VWAP / intraday expressions | Not supported | No validated intraday data is available. |
| Arbitrary functions or user code | Not supported | Unknown fields, operations, and operand shapes fail validation. |

## Profile grammar

Conditions are nested `{"all": [...]}` (AND), `{"any": [...]}` (OR), or
`{"not": condition}` groups. A leaf has `id`, `op`, `left`, and `right`.
Between/outside leaves use a right-hand range object:
`{"range": [lower_operand, upper_operand]}`. Static reversed literal bounds
are rejected as configuration errors; dynamically reversed bounds produce
`UNKNOWN_DATA`.

Operands may be numeric literals; `{"field": "Close"}`; a field with a
non-negative session `offset`; rolling `max` / `min` over OHLCV with `window`
and optional `offset`; or either derived form:

```json
{"pct_change": {"field": "Close", "period": 5}}
{"pct_distance": {"field": "Close", "reference": "EMA20"}}
```

Percentage change is `(current / value_N_sessions_ago - 1) * 100`.
Percentage distance is `(field - reference) / reference * 100`. Zero
denominators and all non-finite intermediate results are undefined and cannot
pass a condition. A crossover may specify `"lookback": N`; the evaluator
checks the current session and up to `N-1` preceding completed sessions and
reports each crossing as an offset from cutoff (zero is cutoff).

Offset zero is the current completed session. For a rolling operand, the
window ends at the row `offset` sessions ago; e.g. `High`, `window: 20`,
`offset: 1` means the previous 20 observations excluding the current row.
Offsets count expected sessions from an explicitly supplied calendar, not just
available stock rows. Missing stock sessions remain gaps and are never
forward-filled. Offsets, crossovers, rolling operations, and registered
indicators require a supplied session calendar whose exact file hash matches
`--calendar-sha256`. The hash establishes file integrity; it does not
authenticate the calendar's source or prove official NSE status. Missing or
invalid observations in the expected session sequence make that symbol's
result `UNKNOWN_DATA`.

Logical groups use three-state logic: `NOT UNKNOWN_DATA` remains
`UNKNOWN_DATA`; AND fails if any child fails and OR passes if any child
passes, otherwise unresolved input remains unknown. NaN and infinity are
never treated as comparisons and serialize as JSON `null`.

Output states are `MATCHED`, `NOT_MATCHED`, `INELIGIBLE`, or `UNKNOWN_DATA`.
Insufficient history is ineligible. Invalid/missing market data and unresolved
symbol collisions are unknown. `matched` is true only for `MATCHED`.

## Indicator fields

The scanner uses the centralized registry and calculation engine in
`indicators.py`. Available fields include OHLCV; `SMA20`, `SMA50`, `SMA100`,
`SMA200`; `EMA10`, `EMA12`, `EMA20`, `EMA21`, `EMA26`, `EMA50`, `EMA100`,
`EMA200`; `RSI14` / legacy `RSI`; `MACD`, `MACD_SIGNAL`, `ATR14`;
`RELATIVE_VOLUME` / legacy `REL_VOLUME`; `AVG_VOLUME_PREVIOUS` /
`AVG_VOLUME_20`; `PLUS_DI14`, `MINUS_DI14`, `ADX14`; `SUPERTREND10_3`,
`SUPERTREND_DIRECTION10_3`; `BB_MID20`, `BB_UPPER20_2`, `BB_LOWER20_2`,
`BB_PCT_B20`; `STOCH_K14`, `STOCH_D14_3`; `CMF20`; and `OBV`.

Indicator warm-up requirements and volume/session requirements are derived
from the same registry used for validation, evaluation, serialization, and
manifest metadata. Indicators are calculated once for each symbol per scan.
Warm-up and missing-data behavior are defined in `indicators.py`; VWAP remains
excluded because verified intraday observations are not available.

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
      {"id": "volume", "op": "gt", "left": {"field": "RELATIVE_VOLUME"}, "right": 1.5},
      {"id": "strength", "op": "gt", "left": {"field": "ADX14"}, "right": 20}
    ]
  }
}
```

Other useful expression shapes include an indicator crossover
`{"id":"stoch_cross","op":"crosses_above","left":{"field":"STOCH_K14"},"right":{"field":"STOCH_D14_3"}}`,
a range `{"id":"rsi_band","op":"between","left":{"field":"RSI14"},"right":{"range":[40,60]}}`,
and a recent cross with `"lookback": 3`. These are screening examples only,
not recommendations to buy or sell securities.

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
exact and canonical universe hashes, exact profile, calendar, scanner module
and indicator source hashes, indicator implementation version, and
Python/pandas/NumPy versions.

The caller must verify the session sequence before pinning its hash. A matching
hash proves byte identity only; this scanner does not authenticate the
calendar's source. Repository research history and its calendar are not
verified official NSE paper-trading data.

The normalizer emits both the legacy `nse_trading_calendar.csv` and a versioned
`nse_trading_calendar_v1.csv`. The versioned file preserves trading date,
session type/status, source reference metadata, verification status, calendar
version, record hashes, and supersession references. Legacy migration records
are `LEGACY_UNVERIFIED`, including existing circular-referenced special
sessions. A URL or circular identifier alone is not source verification.

