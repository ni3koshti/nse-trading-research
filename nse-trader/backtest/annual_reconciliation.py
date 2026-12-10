"""Reconcile annual equity returns without rerunning or changing any strategy."""
from __future__ import annotations

from pathlib import Path
import re
import sys

import pandas as pd

NSE_DIR = Path(__file__).resolve().parents[1]
REPO_DIR = NSE_DIR.parent
if str(NSE_DIR) not in sys.path:
    sys.path.insert(0, str(NSE_DIR))

REPORT_DIR = NSE_DIR / "reports"
INITIAL_CAPITAL = 1_000_000.0
ATTRIBUTION_CSV = REPORT_DIR / "performance_attribution.csv"
WALK_FORWARD_CSV = REPORT_DIR / "walk_forward_results.csv"
WALK_FORWARD_MD = REPORT_DIR / "walk_forward_analysis.md"
ROBUSTNESS_MD = REPORT_DIR / "robustness_analysis.md"
RECONCILIATION_MD = REPORT_DIR / "annual_return_reconciliation.md"


def annual_rows_from_equity(equity: pd.DataFrame, initial_capital: float,
                            coverage_start=None, coverage_end=None) -> pd.DataFrame:
    """Calculate year-end returns, cumulative returns, and distinct P&L fields.

    The first calendar year's return uses initial capital. Later years use the
    previous calendar year-end equity. Partial calendar years are not
    annualized; they use the observed ending equity directly.
    """
    required = {"date", "equity", "realized_pnl_cumulative", "unrealized_pnl"}
    missing = required - set(equity.columns)
    if missing:
        raise ValueError(f"equity curve missing required columns: {sorted(missing)}")
    if initial_capital <= 0:
        raise ValueError("initial_capital must be positive")
    curve = equity.copy()
    curve["date"] = pd.to_datetime(curve.date, errors="coerce").dt.normalize()
    curve = curve.loc[curve.date.notna()].sort_values("date")
    if curve.empty:
        raise ValueError("equity curve has no valid dates")
    start = pd.Timestamp(coverage_start).normalize() if coverage_start is not None else curve.date.min()
    end = pd.Timestamp(coverage_end).normalize() if coverage_end is not None else curve.date.max()
    if start > end:
        raise ValueError("coverage_start must be on or before coverage_end")
    curve = curve.loc[curve.date.between(start, end)]
    if curve.empty:
        raise ValueError("no equity observations within requested coverage")

    prior_equity = float(initial_capital)
    prior_realized = 0.0
    results = []
    for year, rows in curve.groupby(curve.date.dt.year, sort=True):
        final = rows.iloc[-1]
        year_end_equity = float(final.equity)
        annual_realized = float(final.realized_pnl_cumulative) - prior_realized
        actual_start = rows.date.min()
        actual_end = rows.date.max()
        partial = ((int(year) == start.year and start > pd.Timestamp(year=int(year), month=1, day=1)) or
                   (int(year) == end.year and end < pd.Timestamp(year=int(year), month=12, day=31)))
        results.append({
            "year": int(year),
            "annual_start_equity_inr": prior_equity,
            "ending_equity_inr": year_end_equity,
            "annual_equity_return_pct": (year_end_equity / prior_equity - 1.0) * 100.0,
            "cumulative_return_pct_from_initial": (year_end_equity / initial_capital - 1.0) * 100.0,
            "annual_realized_pnl_inr": annual_realized,
            "ending_unrealized_pnl_inr": float(final.unrealized_pnl),
            "year_start_date": actual_start.date().isoformat(),
            "year_end_date": actual_end.date().isoformat(),
            "year_status": "PARTIAL_YEAR" if partial else "FULL_YEAR",
        })
        prior_equity = year_end_equity
        prior_realized = float(final.realized_pnl_cumulative)
    return pd.DataFrame(results)


def corrected_attribution_frame(attribution: pd.DataFrame, reports_dir=REPORT_DIR,
                                initial_capital=INITIAL_CAPITAL) -> pd.DataFrame:
    """Return a copy with corrected annual return fields only.

    Non-annual rows and all existing attribution/exclusion values are preserved.
    The prior reported annual return is retained for a visible correction trail.
    """
    result = attribution.copy()
    annual_mask = result.scope.eq("ANNUAL")
    annual_rows = result.loc[annual_mask]
    if annual_rows.empty:
        return result
    new_columns = {
        "reported_annual_equity_return_pct_before_correction": pd.NA,
        "cumulative_return_pct_from_initial": pd.NA,
        "ending_unrealized_pnl_inr": pd.NA,
        "year_start_date": pd.NA,
        "year_end_date": pd.NA,
        "year_status": pd.NA,
    }
    for column, default in new_columns.items():
        if column not in result.columns:
            result[column] = default

    for (strategy, multiplier), index_values in annual_rows.groupby(
            ["strategy", "atr_multiplier"], dropna=False).groups.items():
        tag = f"{float(multiplier):g}".replace(".", "_")
        curve_path = Path(reports_dir) / f"{str(strategy).lower()}_atr_{tag}_equity.csv"
        curve = pd.read_csv(curve_path)
        annual = annual_rows_from_equity(curve, initial_capital)
        annual_indexed = annual.set_index("year")
        for idx in index_values:
            year = int(result.at[idx, "year"])
            if year not in annual_indexed.index:
                raise AssertionError(f"missing year {year} in equity curve {curve_path.name}")
            calc = annual_indexed.loc[year]
            old_value = result.at[idx, "annual_equity_return_pct"]
            prior_audit_value = result.at[
                idx, "reported_annual_equity_return_pct_before_correction"
            ]
            if pd.notna(prior_audit_value):
                old_value = prior_audit_value
            realized_existing = pd.to_numeric(
                pd.Series([result.at[idx, "annual_realized_pnl_inr"]]), errors="coerce"
            ).iloc[0]
            if pd.notna(realized_existing) and abs(
                    float(realized_existing) - float(calc.annual_realized_pnl_inr)) > 0.02:
                raise AssertionError(
                    f"annual realized P&L mismatch for {strategy}/{multiplier}/{year}: "
                    f"CSV={realized_existing}, curve={calc.annual_realized_pnl_inr}"
                )
            result.at[idx, "reported_annual_equity_return_pct_before_correction"] = old_value
            result.at[idx, "annual_equity_return_pct"] = float(calc.annual_equity_return_pct)
            result.at[idx, "cumulative_return_pct_from_initial"] = float(
                calc.cumulative_return_pct_from_initial)
            result.at[idx, "ending_unrealized_pnl_inr"] = float(calc.ending_unrealized_pnl_inr)
            result.at[idx, "year_start_date"] = calc.year_start_date
            result.at[idx, "year_end_date"] = calc.year_end_date
            result.at[idx, "year_status"] = calc.year_status
    return result


def audit_walk_forward_results(results: pd.DataFrame, markdown: str) -> dict:
    """Check period trade totals, annual return chaining, 2026 cutoff, and MD values."""
    periods = results.loc[results.row_type.eq("PERIOD")]
    annual = results.loc[results.row_type.eq("ANNUAL")].copy()
    closed_mismatches = []
    compound_mismatches = []
    markdown_mismatches = []
    for period in periods.itertuples(index=False):
        rows = annual.loc[(annual.period == period.period) &
                          (annual.strategy == period.strategy) &
                          (annual.atr_multiplier == period.atr_multiplier)].sort_values("year")
        closed_sum = int(pd.to_numeric(rows.closed_trades, errors="coerce").fillna(0).sum())
        if closed_sum != int(period.closed_trades):
            closed_mismatches.append({"period": period.period, "strategy": period.strategy,
                                      "atr": period.atr_multiplier, "annual": closed_sum,
                                      "period_closed": int(period.closed_trades)})
        compounded = 1.0
        for value in pd.to_numeric(rows.net_return_pct, errors="coerce").fillna(0):
            compounded *= 1.0 + float(value) / 100.0
        compounded_pct = (compounded - 1.0) * 100.0
        if abs(compounded_pct - float(period.net_return_pct)) > 0.011:
            compound_mismatches.append({"period": period.period, "strategy": period.strategy,
                                        "atr": period.atr_multiplier,
                                        "compounded": compounded_pct,
                                        "period_return": float(period.net_return_pct)})

    for row in annual.itertuples(index=False):
        year_label = str(int(row.year))
        pattern = re.compile(r"^\|\s*" + re.escape(str(row.period_label)) + r"\s*\|\s*" +
                             re.escape(year_label) + r"\s*\|\s*" + re.escape(str(row.strategy)) +
                             r"\s*\|\s*" + re.escape(f"{float(row.atr_multiplier):g}x") +
                             r"\s*\|.*$", re.MULTILINE)
        match = pattern.search(markdown)
        if match is None:
            markdown_mismatches.append({"period": row.period, "year": int(row.year),
                                        "strategy": row.strategy, "issue": "row not found"})
            continue
        cells = [cell.strip() for cell in match.group(0).strip().strip("|").split("|")]
        # Annual table columns: Period, Year, Strategy, ATR, Signals, Entries, Closed,
        # Win rate, Net return, Max DD, Avg/median, Expectancy, Profit factor.
        expected_return = f"{float(row.net_return_pct):.2f}%"
        if len(cells) < 9 or cells[8] != expected_return:
            markdown_mismatches.append({"period": row.period, "year": int(row.year),
                                       "strategy": row.strategy,
                                       "csv_return": expected_return,
                                       "markdown_return": cells[8] if len(cells) > 8 else "missing"})

    partial_2026 = annual.loc[(annual.year == 2026) &
                              (annual.period == "retrospective_holdout")]
    cutoff_ok = (not partial_2026.empty and
                 partial_2026.period_end.eq("2026-12-04").all())
    return {
        "annual_closed_trade_mismatches": closed_mismatches,
        "compounding_mismatches": compound_mismatches,
        "markdown_return_mismatches": markdown_mismatches,
        "retrospective_2026_through_2026_12_04": bool(cutoff_ok),
        "annual_rows_checked": int(len(annual)),
        "period_rows_checked": int(len(periods)),
    }


def build_reconciliation_report(corrected: pd.DataFrame, walk_forward: pd.DataFrame,
                                walk_forward_markdown: str,
                                robustness_markdown: str) -> str:
    annual = corrected.loc[corrected.scope.eq("ANNUAL")].sort_values(
        ["strategy", "atr_multiplier", "year"])
    audit = audit_walk_forward_results(walk_forward, walk_forward_markdown)
    lines = [
        "# Annual return reconciliation",
        "",
        "## Baseline daily equity curve reconciliation",
        "",
        "Annual return is year-end equity divided by the previous year-end equity minus one. The first year uses INR 10,00,000 initial capital. Cumulative return is shown separately as year-end equity divided by initial capital minus one. Partial years are not annualized.",
        "Annual realized P&L is the change in cumulative realized P&L during that calendar year. Ending unrealized P&L is the marked open-position P&L at that year's final available session; it is a point-in-time balance, not part of annual realized P&L.",
        "",
        "| Strategy | ATR | Year | Prior reported return | Correct annual return | Cumulative return | Annual realized P&L | Ending unrealized P&L | Year status | Data through |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|---|",
    ]
    for row in annual.itertuples(index=False):
        old = row.reported_annual_equity_return_pct_before_correction
        lines.append(
            f"| {row.strategy} | {row.atr_multiplier:g}x | {int(row.year)} | "
            f"{float(old):.2f}% | {float(row.annual_equity_return_pct):.2f}% | "
            f"{float(row.cumulative_return_pct_from_initial):.2f}% | "
            f"INR {float(row.annual_realized_pnl_inr):,.0f} | "
            f"INR {float(row.ending_unrealized_pnl_inr):,.0f} | {row.year_status} | "
            f"{row.year_end_date} |"
        )
    lines += [
        "",
        "The 2021 rows are partial from 2021-12-06 and use initial capital as starting equity. The 2026 rows are partial through 2026-12-04; no annualization was applied.",
        "",
        "### Phase 3.2 Markdown comparison",
        "",
        "The existing robustness report's stated ATR 2x annual return sequence does not match the ATR 2x daily equity curves. Its Breakout sequence (-14.8%, +9.8%, +21.1%, +35.9%, -2.1%) and Pullback sequence (-8.2%, +39.8%, +1.1%, +18.7%, -4.9%) correspond to the ATR 1.5x curves. Correct ATR 2x annual returns are:",
        "",
        "| Year | Breakout ATR 2x | Pullback ATR 2x |",
        "|---:|---:|---:|",
    ]
    b2 = annual.loc[(annual.strategy == "BREAKOUT") & (annual.atr_multiplier == 2.0)].copy()
    p2 = annual.loc[(annual.strategy == "PULLBACK") & (annual.atr_multiplier == 2.0)].copy()
    b2["year"] = pd.to_numeric(b2.year).astype(int)
    p2["year"] = pd.to_numeric(p2.year).astype(int)
    b2 = b2.set_index("year")
    p2 = p2.set_index("year")
    for year in [2022, 2023, 2024, 2025, 2026]:
        lines.append(f"| {year}{' (partial)' if year == 2026 else ''} | "
                     f"{float(b2.loc[year].annual_equity_return_pct):+.2f}% | "
                     f"{float(p2.loc[year].annual_equity_return_pct):+.2f}% |")
    lines += [
        "",
        "The existing Phase 3.2 robustness Markdown was not changed; the discrepancy is recorded here. The corrected annual rows and the separate cumulative-return field are in `performance_attribution.csv`.",
        "",
        "## Phase 3.3 walk-forward annual checks",
        "",
        f"Checked {audit['annual_rows_checked']} annual rows across {audit['period_rows_checked']} period/configuration rows.",
        f"- Annual closed-trade counts sum to each period-level closed-trade count: {'PASS' if not audit['annual_closed_trade_mismatches'] else 'FAIL'}.",
        f"- Compounded annual returns reconcile to the period return within rounding: {'PASS' if not audit['compounding_mismatches'] else 'FAIL'}.",
        f"- Annual return values in the Markdown match the CSV: {'PASS' if not audit['markdown_return_mismatches'] else 'FAIL'}.",
        f"- Retrospective 2026 data end is 2026-12-04: {'PASS' if audit['retrospective_2026_through_2026_12_04'] else 'FAIL'}.",
        "- The 2026 percentage is a partial-year return from 2025 year-end equity to the 2026-12-04 mark; it is not annualized.",
        "- Phase 3.3 engine, CSV results, and Markdown report were left unchanged. Its annual Markdown table uses a year label of `2026` without a row-level partial-year label; the global report cutoff is 2026-12-04. This addendum labels the 2026 figures partial.",
        "",
    ]
    if audit["annual_closed_trade_mismatches"]:
        lines.append("Closed-trade mismatches: `" + repr(audit["annual_closed_trade_mismatches"]) + "`.")
    if audit["compounding_mismatches"]:
        lines.append("Compounding mismatches: `" + repr(audit["compounding_mismatches"]) + "`.")
    if audit["markdown_return_mismatches"]:
        lines.append("Markdown mismatches: `" + repr(audit["markdown_return_mismatches"]) + "`.")
    lines += [
        "",
        "## Corrections and scope",
        "",
        "Only annual rows in the Phase 3.2 attribution CSV were corrected. The prior reported annual return is retained in `reported_annual_equity_return_pct_before_correction`; cumulative return, ending unrealized P&L, year status, and data-through date are separate fields. All OVERALL, exclusion, and missing-session diagnostic rows retain their existing values. No baseline trade history, daily equity curve, Phase 3.3 result, engine, strategy, or historical dataset was modified.",
        "",
    ]
    return "\n".join(lines)


def reconcile_files(attribution_path=ATTRIBUTION_CSV, reports_dir=REPORT_DIR,
                    walk_forward_csv=WALK_FORWARD_CSV, walk_forward_md=WALK_FORWARD_MD,
                    robustness_md=ROBUSTNESS_MD, report_path=RECONCILIATION_MD):
    attribution = pd.read_csv(attribution_path)
    corrected = corrected_attribution_frame(attribution, reports_dir)
    # Verify every non-annual value remains exactly the same after type-aware CSV reading.
    nonannual = ~attribution.scope.eq("ANNUAL")
    old_rows = attribution.loc[nonannual].reset_index(drop=True)
    new_rows = corrected.loc[nonannual, old_rows.columns].reset_index(drop=True)
    pd.testing.assert_frame_equal(old_rows, new_rows, check_dtype=False, check_exact=True)
    walk_forward = pd.read_csv(walk_forward_csv)
    md_text = Path(walk_forward_md).read_text(encoding="utf-8")
    robustness_text = Path(robustness_md).read_text(encoding="utf-8")
    report = build_reconciliation_report(corrected, walk_forward, md_text, robustness_text)
    corrected.to_csv(attribution_path, index=False)
    Path(report_path).write_text(report, encoding="utf-8")
    return corrected, report


if __name__ == "__main__":
    frame, _ = reconcile_files()
    print(f"Corrected {int(frame.scope.eq('ANNUAL').sum())} annual attribution rows")
    print(f"Updated {ATTRIBUTION_CSV}")
    print(f"Created {RECONCILIATION_MD}")
