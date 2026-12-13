"""Read-only quality checks for the local NSE daily OHLCV snapshot.

The NIFTY50 dates are used as an in-repository proxy for NSE trading dates.
This is useful for alignment checks, but it is not an authoritative exchange
calendar. Source CSVs are only read; the report files are the only outputs.
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import numpy as np
import pandas as pd


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
HISTORY_DIR = DATA_DIR / "history"
UNIVERSE_FILE = DATA_DIR / "nifty500_universe.csv"
INDEX_FILE = HISTORY_DIR / "NIFTY50.csv"
REPORT_DIR = BASE_DIR / "reports"
REPORT_FIELDS = ["scope", "symbol", "issue", "severity", "count", "details"]
OHLCV = ["Open", "High", "Low", "Close", "Volume"]
MIN_HISTORY_SESSIONS = 252
CLOSE_MOVE_THRESHOLD = 0.20
OPEN_GAP_THRESHOLD = 0.15
INTRADAY_RANGE_THRESHOLD = 0.25


def _add(rows, scope, symbol, issue, severity, count=1, details=""):
    rows.append({"scope": scope, "symbol": symbol, "issue": issue,
                 "severity": severity, "count": int(count), "details": str(details)})


def _load_csv(path, rows, scope, symbol):
    try:
        return pd.read_csv(path)
    except Exception as exc:  # malformed or unreadable input should be reported
        _add(rows, scope, symbol, "UNREADABLE_CSV", "ERROR", details=exc)
        return None


def _dates(series):
    return pd.to_datetime(series, errors="coerce").dt.normalize()


def _date_list(values, limit=25):
    vals = sorted(pd.Timestamp(d).strftime("%Y-%m-%d") for d in values)
    suffix = "" if len(vals) <= limit else "; …"
    return ", ".join(vals[:limit]) + suffix


def _validate_history(path, symbol, expected_dates, rows):
    df = _load_csv(path, rows, "stock", symbol)
    if df is None:
        return set()
    missing_columns = [c for c in ["Date"] + OHLCV if c not in df.columns]
    if missing_columns:
        _add(rows, "stock", symbol, "MISSING_COLUMNS", "ERROR", len(missing_columns),
             ", ".join(missing_columns))
        if "Date" not in df.columns:
            return set()

    dates = _dates(df["Date"])
    bad_dates = dates.isna()
    if bad_dates.any():
        _add(rows, "stock", symbol, "INVALID_DATE", "ERROR", bad_dates.sum(),
             "Rows with dates that could not be parsed")
    valid_dates = dates[~bad_dates]
    duplicate_mask = valid_dates.duplicated(keep=False)
    if duplicate_mask.any():
        dup = valid_dates[duplicate_mask]
        _add(rows, "stock", symbol, "DUPLICATE_DATE", "ERROR", dup.nunique(), _date_list(dup.unique()))
    date_set = set(valid_dates)

    absent = [d for d in ["Open", "High", "Low", "Close", "Volume"] if d not in df.columns]
    if absent:
        return date_set

    numeric = df[OHLCV].apply(pd.to_numeric, errors="coerce")
    nulls = numeric.isna()
    if nulls.any().any():
        by_col = {c: int(nulls[c].sum()) for c in OHLCV if nulls[c].any()}
        _add(rows, "stock", symbol, "MISSING_OHLCV", "ERROR", int(nulls.sum().sum()),
             json.dumps(by_col, sort_keys=True))
    nonfinite = numeric.notna() & ~np.isfinite(numeric)
    if nonfinite.any().any():
        by_col = {c: int(nonfinite[c].sum()) for c in OHLCV if nonfinite[c].any()}
        _add(rows, "stock", symbol, "NONFINITE_OHLCV", "ERROR",
             int(nonfinite.sum().sum()), json.dumps(by_col, sort_keys=True))

    positive_prices = numeric[["Open", "High", "Low", "Close"]]
    nonpositive = positive_prices.le(0) & positive_prices.notna()
    if nonpositive.any().any():
        by_col = {c: int(nonpositive[c].sum()) for c in positive_prices if nonpositive[c].any()}
        _add(rows, "stock", symbol, "NONPOSITIVE_PRICE", "ERROR", int(nonpositive.sum().sum()),
             json.dumps(by_col, sort_keys=True))
    negative_volume = numeric["Volume"].lt(0) & numeric["Volume"].notna()
    if negative_volume.any():
        _add(rows, "stock", symbol, "NEGATIVE_VOLUME", "ERROR", negative_volume.sum())
    zero_volume = numeric["Volume"].eq(0)
    if zero_volume.any():
        _add(rows, "stock", symbol, "ZERO_VOLUME_REVIEW", "WARNING", zero_volume.sum(),
             _date_list(dates[zero_volume].dropna().unique()))

    o, h, l, c = (numeric[x] for x in ("Open", "High", "Low", "Close"))
    valid_ohlc = (numeric[["Open", "High", "Low", "Close"]].notna().all(axis=1) &
                  np.isfinite(numeric[["Open", "High", "Low", "Close"]]).all(axis=1))
    invalid = valid_ohlc & ((h < l) | (h < pd.concat([o, c], axis=1).max(axis=1)) |
                            (l > pd.concat([o, c], axis=1).min(axis=1)))
    if invalid.any():
        _add(rows, "stock", symbol, "INVALID_OHLC_RELATIONSHIP", "ERROR", invalid.sum(),
             _date_list(dates[invalid].dropna().unique()))

    good = pd.DataFrame({"Date": dates, "Open": o, "High": h, "Low": l, "Close": c})
    good = good.loc[valid_ohlc & ~invalid & dates.notna()].sort_values("Date")
    if len(good) < MIN_HISTORY_SESSIONS:
        _add(rows, "stock", symbol, "INSUFFICIENT_HISTORY", "WARNING",
             MIN_HISTORY_SESSIONS - len(good),
             f"{len(good)} valid OHLC rows; target is {MIN_HISTORY_SESSIONS} sessions")

    close_return = good["Close"].pct_change()
    large_close = close_return.abs() >= CLOSE_MOVE_THRESHOLD
    if large_close.any():
        details = [f"{d:%Y-%m-%d}:{r:+.1%}" for d, r in zip(good.loc[large_close, "Date"], close_return[large_close])]
        _add(rows, "stock", symbol, "LARGE_CLOSE_MOVE_REVIEW", "WARNING", len(details), "; ".join(details))
    open_gap = (good["Open"] / good["Close"].shift(1) - 1)
    large_gap = open_gap.abs() >= OPEN_GAP_THRESHOLD
    if large_gap.any():
        details = [f"{d:%Y-%m-%d}:{r:+.1%}" for d, r in zip(good.loc[large_gap, "Date"], open_gap[large_gap])]
        _add(rows, "stock", symbol, "LARGE_OPEN_GAP_REVIEW", "WARNING", len(details), "; ".join(details))
    intraday = good["High"] / good["Low"] - 1
    wide = intraday >= INTRADAY_RANGE_THRESHOLD
    if wide.any():
        details = [f"{d:%Y-%m-%d}:{r:.1%}" for d, r in zip(good.loc[wide, "Date"], intraday[wide])]
        _add(rows, "stock", symbol, "WIDE_INTRADAY_RANGE_REVIEW", "WARNING", len(details), "; ".join(details))

    if expected_dates is not None and date_set:
        first, last = min(date_set), max(date_set)
        expected = {d for d in expected_dates if first <= d <= last}
        missing = expected - date_set
        extra = date_set - set(expected_dates)
        if missing:
            _add(rows, "stock", symbol, "MISSING_INDEX_SESSION", "WARNING", len(missing), _date_list(missing))
        if extra:
            _add(rows, "stock", symbol, "DATE_NOT_IN_INDEX_CALENDAR", "WARNING", len(extra), _date_list(extra))
    return date_set


def _validate_index(path, rows):
    df = _load_csv(path, rows, "index", "NIFTY50")
    if df is None:
        return None
    missing = [c for c in ["Date"] + OHLCV if c not in df.columns]
    if missing:
        _add(rows, "index", "NIFTY50", "MISSING_COLUMNS", "ERROR", len(missing), ", ".join(missing))
        if "Date" not in df.columns:
            return None
    dates = _dates(df["Date"])
    bad = dates.isna()
    if bad.any():
        _add(rows, "index", "NIFTY50", "INVALID_DATE", "ERROR", bad.sum())
    valid = dates[~bad]
    dup = valid[valid.duplicated(keep=False)]
    if len(dup):
        _add(rows, "index", "NIFTY50", "DUPLICATE_DATE", "ERROR", dup.nunique(), _date_list(dup.unique()))
    absent = [c for c in OHLCV if c not in df.columns]
    if absent:
        return set(valid)
    vals = df[OHLCV].apply(pd.to_numeric, errors="coerce")
    nulls = vals.isna()
    if nulls.any().any():
        _add(rows, "index", "NIFTY50", "MISSING_OHLCV", "ERROR", int(nulls.sum().sum()),
             json.dumps({c: int(nulls[c].sum()) for c in OHLCV if nulls[c].any()}, sort_keys=True))
    price = vals[["Open", "High", "Low", "Close"]]
    nonpositive_prices = price.le(0) & price.notna()
    if nonpositive_prices.any().any():
        _add(rows, "index", "NIFTY50", "NONPOSITIVE_PRICE", "ERROR",
             int(nonpositive_prices.sum().sum()))
    nonfinite = vals.notna() & ~np.isfinite(vals)
    if nonfinite.any().any():
        by_col = {c: int(nonfinite[c].sum()) for c in OHLCV if nonfinite[c].any()}
        _add(rows, "index", "NIFTY50", "NONFINITE_OHLCV", "ERROR",
             int(nonfinite.sum().sum()), json.dumps(by_col, sort_keys=True))
    if (vals["Volume"] < 0).any():
        _add(rows, "index", "NIFTY50", "NEGATIVE_VOLUME", "ERROR", (vals["Volume"] < 0).sum())
    zero_volume = vals["Volume"].eq(0)
    if zero_volume.any():
        _add(rows, "index", "NIFTY50", "ZERO_VOLUME_REVIEW", "WARNING", zero_volume.sum(),
             _date_list(dates[zero_volume].dropna().unique()))
    o, h, l, c = (vals[x] for x in ("Open", "High", "Low", "Close"))
    ready = price.notna().all(axis=1) & np.isfinite(price).all(axis=1)
    invalid = ready & ((h < l) | (h < pd.concat([o, c], axis=1).max(axis=1)) |
                       (l > pd.concat([o, c], axis=1).min(axis=1)))
    if invalid.any():
        _add(rows, "index", "NIFTY50", "INVALID_OHLC_RELATIONSHIP", "ERROR", invalid.sum(),
             _date_list(dates[invalid].dropna().unique()))
    if int((ready & ~invalid).sum()) < MIN_HISTORY_SESSIONS:
        _add(rows, "index", "NIFTY50", "INSUFFICIENT_HISTORY", "WARNING", int((ready & ~invalid).sum()),
             f"Target is {MIN_HISTORY_SESSIONS} sessions")
    return set(valid)


def validate(universe_file=UNIVERSE_FILE, history_dir=HISTORY_DIR, index_file=INDEX_FILE):
    """Return issue rows and metadata; no input files are written or changed."""
    rows = []
    universe_path, history_path, index_path = map(Path, (universe_file, history_dir, index_file))
    universe = _load_csv(universe_path, rows, "universe", "")
    symbols = set()
    if universe is not None:
        needed = ["Symbol", "Yahoo Symbol"]
        missing = [c for c in needed if c not in universe.columns]
        if missing:
            _add(rows, "universe", "", "MISSING_COLUMNS", "ERROR", len(missing), ", ".join(missing))
        elif universe["Symbol"].duplicated().any():
            dup = universe.loc[universe["Symbol"].duplicated(keep=False), "Symbol"].astype(str).unique()
            _add(rows, "universe", "", "DUPLICATE_SYMBOL", "ERROR", len(dup), ", ".join(dup))
        if "Yahoo Symbol" in universe.columns:
            symbols = set(universe["Yahoo Symbol"].dropna().astype(str).str.strip()) - {""}

    expected_dates = _validate_index(index_path, rows)
    files = {p.stem: p for p in history_path.glob("*.csv") if p.name.upper() != "NIFTY50.CSV"}
    for sym in sorted(symbols - set(files)):
        _add(rows, "universe", sym, "MISSING_HISTORY_FILE", "ERROR")
    for sym in sorted(set(files) - symbols):
        _add(rows, "history", sym, "FILE_NOT_IN_UNIVERSE", "WARNING")
    for sym in sorted(symbols & set(files)):
        _validate_history(files[sym], sym, expected_dates, rows)

    # Both maintained download paths request auto-adjusted OHLC. CSVs contain
    # no provenance metadata, so historical adjustment state cannot be proven.
    _add(rows, "configuration", "", "ADJUSTED_OHLC_CONFIGURATION", "INFO", 1,
         "data_loader.py and download_market_index.py both set yfinance auto_adjust=True; "
         "CSV files lack provenance/version metadata, so consistent adjustment of existing files cannot be independently verified")
    if expected_dates is None:
        _add(rows, "alignment", "", "INDEX_DATE_REFERENCE_UNAVAILABLE", "ERROR", 1,
             "Stock date alignment checks require a readable NIFTY50.csv with a Date column")
    return rows


def write_report(report_csv, summary_txt, rows):
    report_csv, summary_txt = Path(report_csv), Path(summary_txt)
    report_csv.parent.mkdir(parents=True, exist_ok=True)
    summary_txt.parent.mkdir(parents=True, exist_ok=True)
    with report_csv.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=REPORT_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    counts = {}
    by_severity = {}
    for row in rows:
        stat = counts.setdefault(row["issue"], {"records": 0, "observations": 0})
        stat["records"] += 1
        stat["observations"] += int(row["count"])
        by_severity[row["severity"]] = by_severity.get(row["severity"], 0) + 1
    lines = ["NSE historical data quality summary", "", f"Issue records: {len(rows)}",
             "Records by severity: " + (", ".join(f"{k}={v}" for k, v in sorted(by_severity.items())) or "none"),
             "", "Issue type counts (records / total count field):"]
    lines.extend(f"- {issue}: {stat['records']} / {stat['observations']}"
                 for issue, stat in sorted(counts.items()))
    mismatch_dates = {}
    zero_dates = {}
    for row in rows:
        target = mismatch_dates if row["issue"] == "DATE_NOT_IN_INDEX_CALENDAR" else (
            zero_dates if row["issue"] == "ZERO_VOLUME_REVIEW" and row["scope"] == "stock" else None)
        if target is not None:
            for item in row["details"].split(", "):
                item = item.strip()
                if len(item) == 10 and item[4] == "-":
                    target[item] = target.get(item, 0) + 1
    repeated = sorted(mismatch_dates.items(), key=lambda item: (-item[1], item[0]))
    if repeated:
        date, n = repeated[0]
        suffix = f"; {zero_dates.get(date, 0)} stock files also show zero volume that day" if zero_dates.get(date) else ""
        lines.extend(["", f"Most repeated stock/index date mismatch: {date} in {n} stock files{suffix}."])
    lines.extend(["", "Interpretation and limitations:",
                  "- Missing sessions are measured against dates present in local NIFTY50.csv, within each stock's observed history.",
                  "- NIFTY50 is a proxy calendar, not an authoritative NSE holiday or security-specific trading calendar.",
                  "- Large moves, zero-volume rows, and wide ranges are review flags; they may be legitimate events or data artifacts.",
                  "- The CSV count field is an issue count; for insufficient history it is sessions short of the 252-session threshold.",
                  "- Both maintained download scripts use yfinance auto_adjust=True, but the CSVs do not record adjustment provenance.",
                  "- No historical source CSV was modified. This report only writes the requested report files."])
    summary_txt.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Validate local NSE OHLCV files without modifying source data")
    parser.add_argument("--universe", default=str(UNIVERSE_FILE))
    parser.add_argument("--history-dir", default=str(HISTORY_DIR))
    parser.add_argument("--index", default=str(INDEX_FILE))
    parser.add_argument("--report-csv", default=str(REPORT_DIR / "data_quality_report.csv"))
    parser.add_argument("--summary", default=str(REPORT_DIR / "data_quality_summary.txt"))
    args = parser.parse_args(argv)
    rows = validate(args.universe, args.history_dir, args.index)
    write_report(args.report_csv, args.summary, rows)
    print(f"Issue records: {len(rows)}")
    print(f"CSV report: {args.report_csv}")
    print(f"Summary: {args.summary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
