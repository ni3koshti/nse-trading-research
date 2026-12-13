"""Create a separate, auditable NSE daily dataset from local history files.

The source files are read-only. This module does not download data, fill gaps,
or adjust prices. Run with ``python nse-trader/normalize_data.py``.
"""
from __future__ import annotations

import argparse
import csv
import math
from pathlib import Path

import pandas as pd

from nse_calendar import migrate_legacy_calendar, serialize_calendar

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
HISTORY_DIR = DATA_DIR / "history"
UNIVERSE_FILE = DATA_DIR / "nifty500_universe.csv"
INDEX_FILE = HISTORY_DIR / "NIFTY50.csv"
OUTPUT_DIR = DATA_DIR / "processed"
REPORT_DIR = BASE_DIR / "reports"
MIN_HISTORY_SESSIONS = 252
OHLCV = ["Open", "High", "Low", "Close", "Volume"]
HOLIDAY_EXCLUSIONS = {pd.Timestamp("2026-01-15")}
# NSE exchange circular dates confirmed as special sessions. Index dates remain
# the baseline; these overrides ensure known sessions absent from the index are
# represented without inventing any price bars.
SPECIAL_SESSIONS = {
    "2022-10-24": ("muhurat", "https://nsearchives.nseindia.com/content/circulars/CMTR54023.pdf"),
    "2023-11-12": ("muhurat", "https://nsearchives.nseindia.com/content/circulars/CMTR59124.pdf"),
    "2024-01-20": ("special_live_trading", "https://nsearchives.nseindia.com/content/circulars/MSD60340.pdf"),
    "2024-03-02": ("special_live_trading", "https://nsearchives.nseindia.com/content/circulars/MSD60677.pdf"),
    "2024-11-01": ("muhurat", "https://nsearchives.nseindia.com/content/circulars/CMTR64628.pdf"),
    "2025-02-01": ("budget_special_session", "https://nsearchives.nseindia.com/content/circulars/CMTR65729.pdf"),
    "2025-10-21": ("muhurat", "https://nsearchives.nseindia.com/content/circulars/FAOP70320.pdf"),
    "2026-11-08": ("muhurat", "https://archives.nseindia.com/content/circulars/CMTR71775.pdf"),
}
OUTPUT_FIELDS = ["Date", *OHLCV, "calendar_session_type", "is_special_session",
                 "zero_volume_review", "valid_price_observation", "valid_session_count",
                 "strategy_signal_eligible", "volume_signal_eligible", "data_quality_flags",
                 "price_adjustment_status"]


def _date_col(df):
    return pd.to_datetime(df["Date"], errors="coerce").dt.normalize()


def build_calendar(index_file=INDEX_FILE):
    index = pd.read_csv(index_file)
    if "Date" not in index:
        raise ValueError(f"Index file has no Date column: {index_file}")
    dates = set(_date_col(index).dropna()) - HOLIDAY_EXCLUSIONS
    dates.update(pd.Timestamp(d) for d in SPECIAL_SESSIONS)
    rows = []
    for date in sorted(dates):
        key = date.strftime("%Y-%m-%d")
        special = SPECIAL_SESSIONS.get(key)
        rows.append({"Date": key,
                     "session_type": special[0] if special else "regular_or_index_baseline",
                     "is_special_session": bool(special),
                     "source": special[1] if special else "NIFTY50.csv date baseline"})
    return pd.DataFrame(rows)


def _clean_source(path):
    df = pd.read_csv(path)
    missing = [c for c in ["Date", *OHLCV] if c not in df]
    if missing:
        raise ValueError(f"{path.name} missing required columns: {', '.join(missing)}")
    df = df[["Date", *OHLCV]].copy()
    df["Date"] = _date_col(df)
    for col in OHLCV:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


def normalize_file(path, calendar_dates, special_dates):
    """Normalize a single CSV; return normalized and explicitly excluded rows."""
    df = _clean_source(path)
    excluded_mask = df.Date.isin(HOLIDAY_EXCLUSIONS)
    excluded = df.loc[excluded_mask].copy()
    if not excluded.empty:
        excluded.insert(0, "Symbol", path.stem)
        excluded["exclusion_reason"] = "NSE_CLOSED_ARTIFICIAL_HOLIDAY_2026-01-15"
        excluded["source_file"] = path.name
    df = df.loc[~excluded_mask].copy()
    duplicate_dates = set(df.loc[df.Date.duplicated(keep=False), "Date"].dropna())
    rows = []
    valid_count = 0
    previous_close = None
    # itertuples avoids constructing a pandas Series for every daily bar; the
    # full local universe contains hundreds of thousands of rows.
    for date, open_, high, low, close, volume in df.itertuples(index=False, name=None):
        flags = []
        parsed_date = pd.notna(date)
        in_calendar = parsed_date and date in calendar_dates
        if not parsed_date: flags.append("INVALID_DATE")
        if date in duplicate_dates: flags.append("DUPLICATE_DATE")
        if parsed_date and not in_calendar: flags.append("DATE_NOT_IN_VERIFIED_CALENDAR")
        values = (open_, high, low, close, volume)
        if any(pd.isna(v) for v in values): flags.append("MISSING_OHLCV")
        finite = all(pd.notna(v) and math.isfinite(float(v)) for v in values)
        if all(pd.notna(v) for v in values) and not finite: flags.append("NONFINITE_OHLCV")
        price_ready = all(pd.notna(v) and math.isfinite(float(v))
                          for v in (open_, high, low, close))
        if price_ready and any(v <= 0 for v in (open_, high, low, close)): flags.append("NONPOSITIVE_PRICE")
        if price_ready and (high < max(open_, close) or low > min(open_, close) or high < low):
            flags.append("INVALID_OHLC_RELATIONSHIP")
        if pd.notna(volume) and volume < 0: flags.append("NEGATIVE_VOLUME")
        zero = pd.notna(volume) and volume == 0
        if zero: flags.append("ZERO_VOLUME_REVIEW")
        if price_ready and previous_close and close > 0:
            gap = close / previous_close - 1
            if abs(gap) >= 0.20: flags.append("LARGE_CLOSE_MOVE_REVIEW")
        valid = (in_calendar and date not in duplicate_dates and
                 finite and all(v > 0 for v in (open_, high, low, close)) and
                 high >= max(open_, close) and low <= min(open_, close) and high >= low and
                 volume >= 0)
        # Advance gap baseline only with a valid observation; no repairs or fills.
        if valid:
            valid_count += 1
            previous_close = close
        special = date in special_dates if parsed_date else False
        rows.append({"Date": date.strftime("%Y-%m-%d") if parsed_date else "",
                     "Open": open_, "High": high, "Low": low, "Close": close, "Volume": volume,
                     "calendar_session_type": (special_dates[date] if special else
                                                ("regular_or_index_baseline" if in_calendar else "unverified_date")),
                     "is_special_session": bool(special),
                     "zero_volume_review": bool(zero),
                     "valid_price_observation": bool(valid),
                     "valid_session_count": valid_count,
                     "strategy_signal_eligible": bool(valid and valid_count >= MIN_HISTORY_SESSIONS),
                     "volume_signal_eligible": bool(valid and valid_count >= MIN_HISTORY_SESSIONS and volume > 0),
                     "data_quality_flags": ";".join(flags),
                     "price_adjustment_status": "auto_adjust_requested_unverified"})
    out = pd.DataFrame(rows, columns=OUTPUT_FIELDS)
    return out, excluded


def run_normalization(history_dir=HISTORY_DIR, universe_file=UNIVERSE_FILE,
                      index_file=INDEX_FILE, output_dir=OUTPUT_DIR,
                      report_dir=REPORT_DIR):
    history_dir, output_dir, report_dir = map(Path, (history_dir, output_dir, report_dir))
    output_dir.mkdir(parents=True, exist_ok=True)
    report_dir.mkdir(parents=True, exist_ok=True)
    calendar = build_calendar(index_file)
    calendar.to_csv(output_dir / "nse_trading_calendar.csv", index=False)
    versioned_records = migrate_legacy_calendar(calendar)
    (output_dir / "nse_trading_calendar_v1.csv").write_text(
        serialize_calendar(versioned_records), encoding="utf-8"
    )
    cal_dates = set(pd.to_datetime(calendar.Date))
    special_dates = {pd.Timestamp(d): info[0] for d, info in SPECIAL_SESSIONS.items()}
    universe = pd.read_csv(universe_file)
    symbols = set(universe["Yahoo Symbol"].dropna().astype(str))
    files = {p.stem: p for p in history_dir.glob("*.csv") if p.name.lower() != "nifty50.csv"}
    files["NIFTY50"] = Path(index_file)
    excluded_frames, reports = [], []
    for symbol, path in sorted(files.items()):
        normalized, excluded = normalize_file(path, cal_dates, special_dates)
        normalized.to_csv(output_dir / f"{symbol}.csv", index=False)
        if not excluded.empty: excluded_frames.append(excluded)
        dates = pd.to_datetime(normalized.Date, errors="coerce")
        obs_dates = set(dates.dropna())
        if obs_dates:
            expected = {d for d in cal_dates if min(obs_dates) <= d <= max(obs_dates)}
            missing = sorted(expected - obs_dates)
        else: missing = []
        valid_mask = normalized.valid_price_observation.astype(bool)
        eligible = normalized.loc[normalized.strategy_signal_eligible.astype(bool), "Date"]
        reports.append({"symbol": symbol, "source_file": path.name,
                        "in_universe": symbol == "NIFTY50" or symbol in symbols,
                        "source_rows": len(normalized) + len(excluded), "normalized_rows": len(normalized),
                        "excluded_holiday_rows": len(excluded),
                        "valid_price_observations": int(valid_mask.sum()),
                        "zero_volume_rows": int(normalized.zero_volume_review.astype(bool).sum()),
                        "invalid_rows": int((~valid_mask).sum()),
                        "missing_calendar_sessions_within_coverage": len(missing),
                        "significant_gap_review": len(missing) > 4,
                        "gap_review_reason": ("MISSING_DATES_EXCEED_FOUR_DOCUMENTED_EXTRA_SESSIONS"
                                              if len(missing) > 4 else ""),
                        "missing_calendar_dates": ";".join(d.strftime("%Y-%m-%d") for d in missing),
                        "first_date": dates.min().strftime("%Y-%m-%d") if dates.notna().any() else "",
                        "last_date": dates.max().strftime("%Y-%m-%d") if dates.notna().any() else "",
                        "eligible_for_signals": bool(valid_mask.sum() >= MIN_HISTORY_SESSIONS),
                        "first_eligible_date": eligible.iloc[0] if len(eligible) else "",
                        "adjustment_status": "auto_adjust_requested_unverified"})
    for missing_symbol in sorted(symbols - set(files)):
        reports.append({"symbol": missing_symbol, "source_file": "", "in_universe": True,
                        "source_rows": 0, "normalized_rows": 0, "excluded_holiday_rows": 0,
                        "valid_price_observations": 0, "zero_volume_rows": 0, "invalid_rows": 0,
                        "missing_calendar_sessions_within_coverage": 0, "significant_gap_review": False,
                        "gap_review_reason": "", "missing_calendar_dates": "",
                        "first_date": "", "last_date": "", "eligible_for_signals": False,
                        "first_eligible_date": "", "adjustment_status": "no_source_file"})
    excluded_df = pd.concat(excluded_frames, ignore_index=True) if excluded_frames else pd.DataFrame(
        columns=["Symbol", "Date", *OHLCV, "exclusion_reason", "source_file"])
    excluded_df.to_csv(output_dir / "excluded_observations.csv", index=False)
    pd.DataFrame(reports).to_csv(report_dir / "normalized_data_validation.csv", index=False)
    gap_symbols = [r["symbol"] for r in reports if r.get("significant_gap_review")]
    summary = ["NSE normalized dataset summary", "",
               f"Generated from local source files; no downloads performed.",
               f"Calendar sessions: {len(calendar)} ({calendar.Date.min()} to {calendar.Date.max()})",
               f"Special sessions documented: {int(calendar.is_special_session.sum())}",
               f"Normalized history files: {len(files)}",
               f"Source rows excluded for 2026-01-15 NSE holiday: {len(excluded_df)}",
               f"Zero-volume rows retained and flagged: {sum(r['zero_volume_rows'] for r in reports)}",
               f"Symbols with at least 252 valid price observations: {sum(r['eligible_for_signals'] for r in reports if r['symbol'] != 'NIFTY50')}",
               f"Symbols requiring significant-gap review (>4 missing calendar sessions): {', '.join(gap_symbols) or 'none'}",
               "Missing dates remain absent; no OHLCV forward filling or synthetic rows.",
               "Prices pass through unchanged. yfinance auto_adjust provenance cannot be independently verified.",
               "See normalized_data_validation.csv for per-symbol gaps and validity counts.", ""]
    (report_dir / "normalization_summary.txt").write_text("\n".join(summary), encoding="utf-8")
    return pd.DataFrame(reports)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history-dir", type=Path, default=HISTORY_DIR)
    parser.add_argument("--universe-file", type=Path, default=UNIVERSE_FILE)
    parser.add_argument("--index-file", type=Path, default=INDEX_FILE)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    parser.add_argument("--report-dir", type=Path, default=REPORT_DIR)
    args = parser.parse_args()
    result = run_normalization(args.history_dir, args.universe_file, args.index_file,
                               args.output_dir, args.report_dir)
    print(f"Normalized {len(result)} source symbols. Reports: {args.report_dir}")


if __name__ == "__main__":
    main()
