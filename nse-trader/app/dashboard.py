"""Local Streamlit dashboard for the NSE Fundamental-First Swing Trading Platform V1.0.

All trading, fundamental scoring, indicator, sizing, and backtest calculations
delegate directly to the existing Python modules under nse-trader/.
"""
from __future__ import annotations

from datetime import date
import math
from pathlib import Path
import sys

import pandas as pd
import streamlit as st

APP_DIR = Path(__file__).resolve().parent
NSE_DIR = APP_DIR.parent
if str(NSE_DIR) not in sys.path:
    sys.path.insert(0, str(NSE_DIR))

from app.charts import build_equity_drawdown_figures, build_stock_analysis_figure
from app.journal import (
    VALID_OUTCOMES,
    add_journal_entry,
    add_or_update_watchlist,
    delete_journal_entry,
    list_journal_entries,
    list_watchlist,
    remove_watchlist_item,
    update_journal_entry,
)
from app.services import (
    AppPaths,
    build_manual_trade_plan,
    default_paths,
    execute_swing_scan,
    get_automation_status,
    get_available_scan_dates,
    get_dashboard_overview,
    get_data_status_report,
    import_screener_csv_to_db,
    list_available_sqlite_dbs,
    load_fundamental_universe,
    load_saved_baseline_backtests,
    load_saved_run_detail,
    load_security_master,
    load_simulated_historical_fills,
    load_stock_analysis,
    run_on_demand_backtest,
    scan_results_to_dataframe,
)
from automation.daily_job import _execute_daily_scan_with_log
from automation.locks import JobLock, JobLockError
from automation.quarterly_job import (
    approve_proposed_universe,
    reject_proposed_universe,
    run_quarterly_refresh,
)
from fundamentals import DISQUALIFIED, QUALIFIED, REVIEW, FundamentalImportError

PAGES = [
    "Dashboard",
    "Fundamental Universe",
    "Swing Scanner",
    "Stock Analysis",
    "Trade Planner",
    "Backtesting",
    "Watchlist and Journal",
    "Data Status",
]


def _csv_bytes(df: pd.DataFrame) -> bytes:
    return df.to_csv(index=False).encode("utf-8")


def _fmt_inr(value: float | None) -> str:
    if value is None or pd.isna(value):
        return "Unavailable"
    return f"INR {float(value):,.2f}"


def _fmt_num(value: float | None, decimals: int = 2) -> str:
    if value is None or pd.isna(value):
        return "Unavailable"
    return f"{float(value):.{decimals}f}"


@st.cache_data(show_spinner=False, ttl=300)
def _cached_overview(
    nse_dir: str,
    fundamental_db: str,
    journal_db: str,
    processed_dir: str,
    history_dir: str,
    universe_file: str,
    reports_dir: str,
    scanner_cache_path: str,
    cache_epoch: int,
) -> dict:
    _ = cache_epoch
    paths = default_paths(
        nse_dir=nse_dir,
        fundamental_db=fundamental_db,
        journal_db=journal_db,
        processed_dir=processed_dir,
        history_dir=history_dir,
        universe_file=universe_file,
        reports_dir=reports_dir,
        scanner_cache_path=scanner_cache_path,
    )
    return get_dashboard_overview(paths)


@st.cache_data(show_spinner=False, ttl=120)
def _cached_automation_status(
    nse_dir: str,
    fundamental_db: str,
    journal_db: str,
    processed_dir: str,
    history_dir: str,
    universe_file: str,
    reports_dir: str,
    scanner_cache_path: str,
    cache_epoch: int,
) -> dict:
    _ = cache_epoch
    paths = default_paths(
        nse_dir=nse_dir,
        fundamental_db=fundamental_db,
        journal_db=journal_db,
        processed_dir=processed_dir,
        history_dir=history_dir,
        universe_file=universe_file,
        reports_dir=reports_dir,
        scanner_cache_path=scanner_cache_path,
    )
    return get_automation_status(paths, check_windows_tasks=True)


def _render_sidebar(base_paths: AppPaths) -> tuple[str, AppPaths]:
    st.sidebar.title("NSE Swing Platform V1.0")
    st.sidebar.caption("Manual swing trading research | Local single-user app")

    page = st.sidebar.radio("Navigation", PAGES, key="nav_page")

    available_dbs = list_available_sqlite_dbs(base_paths)
    db_labels = [str(p) for p in available_dbs]
    default_idx = 0
    if str(base_paths.fundamental_db) in db_labels:
        default_idx = db_labels.index(str(base_paths.fundamental_db))
    selected_db = st.sidebar.selectbox(
        "Fundamental SQLite DB",
        options=db_labels,
        index=default_idx,
        key="selected_fundamental_db",
        help="Active local SQLite database used for fundamental snapshots and screening.",
    )
    active_paths = default_paths(
        nse_dir=base_paths.nse_dir,
        fundamental_db=selected_db,
        journal_db=base_paths.journal_db,
        processed_dir=base_paths.processed_dir,
        history_dir=base_paths.history_dir,
        universe_file=base_paths.universe_file,
        reports_dir=base_paths.reports_dir,
        scanner_cache_path=base_paths.scanner_cache_path,
    )

    if st.sidebar.button("Refresh Data", width="stretch", key="manual_refresh_btn"):
        st.cache_data.clear()
        st.session_state["cache_epoch"] = st.session_state.get("cache_epoch", 0) + 1
        st.rerun()

    st.sidebar.divider()
    st.sidebar.info(
        "Manual trading only. No broker connection, no order execution, and no intraday data."
    )
    return page, active_paths


def render_dashboard_page(paths: AppPaths) -> None:
    st.header("Dashboard Overview")
    overview = _cached_overview(
        str(paths.nse_dir),
        str(paths.fundamental_db),
        str(paths.journal_db),
        str(paths.processed_dir),
        str(paths.history_dir),
        str(paths.universe_file),
        str(paths.reports_dir),
        str(paths.scanner_cache_path),
        st.session_state.get("cache_epoch", 0),
    )

    freshness = overview["freshness_status"]
    days_lag = overview["days_since_latest_session"]
    lag_text = f" ({days_lag} days ago)" if days_lag is not None else ""
    if freshness == "UP_TO_DATE":
        st.success(
            f"Source-data freshness: {freshness} | Latest NSE date: {overview['latest_nse_date']}{lag_text}"
        )
    elif freshness in {"DELAYED", "HISTORICAL_SNAPSHOT"}:
        st.warning(
            f"Source-data freshness: {freshness} | Latest NSE date: {overview['latest_nse_date']}{lag_text} "
            f"(from {overview['latest_nse_date_source']}). Historical EOD data is not live market data."
        )
    else:
        st.error("Source-data freshness: UNAVAILABLE | No valid NSE date found in local storage.")

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Total Master Securities", overview["total_securities"])
    c2.metric("Valid Historical Data", overview["valid_historical_count"])
    c3.metric("Fundamental Qualified", overview["fundamental_qualified_count"])
    c4.metric("Fundamental Review", overview["fundamental_review_count"])
    c5.metric("Data-Quality Blocked", overview["data_quality_blocked_securities"])

    c6, c7, c8, c9 = st.columns(4)
    scan = overview["last_scan"]
    c6.metric("Latest NSE Data Date", overview["latest_nse_date"])
    c7.metric("Momentum Breakout Matches", scan["breakout_matches"] if scan["has_dashboard_scan"] else 0)
    c8.metric("EMA20 Pullback Matches", scan["pullback_matches"] if scan["has_dashboard_scan"] else 0)
    c9.metric("Fundamental Disqualified", overview["fundamental_disqualified_count"])

    st.subheader("Scanner & Source Snapshot Details")
    if scan["has_dashboard_scan"]:
        st.write(
            f"**Last successful scanner run:** {scan['run_timestamp_utc']} | "
            f"Mode: `{scan['scan_mode']}` | Cutoff: `{scan['cutoff']}` | "
            f"Price Basis: `{scan.get('price_basis') or 'Unavailable'}` | "
            f"Evaluated: {scan['symbols_evaluated']} | Blocked: {scan['symbols_blocked']}"
        )
        if scan.get("price_basis_note"):
            st.caption(scan["price_basis_note"])
    else:
        st.info(
            "No dashboard swing scan has been run yet in this workspace. "
            "Open the **Swing Scanner** page to run Breakout and EMA20 Pullback scans."
        )

    st.caption(
        f"Active Fundamental DB: `{overview['fundamental_db_path']}` | "
        f"Latest snapshot: `{overview['latest_fundamental_snapshot']}` | "
        f"Saved baseline report rows (historical research): "
        f"Breakout={overview['saved_report_breakout_signals']}, "
        f"Pullback={overview['saved_report_pullback_signals']}."
    )

    st.divider()
    st.subheader("Automation, Scheduling & Job Status")
    auto_status = _cached_automation_status(
        str(paths.nse_dir),
        str(paths.fundamental_db),
        str(paths.journal_db),
        str(paths.processed_dir),
        str(paths.history_dir),
        str(paths.universe_file),
        str(paths.reports_dir),
        str(paths.scanner_cache_path),
        st.session_state.get("cache_epoch", 0),
    )

    a1, a2, a3, a4 = st.columns(4)
    a1.metric("Last Market-Data Update", str(auto_status["last_market_data_update_time"])[:19])
    a2.metric("Last Technical Scan Time", str(auto_status["last_successful_scan_time"])[:19])
    a3.metric("Last Fundamental Refresh", str(auto_status["last_fundamental_refresh_time"])[:19])
    a4.metric("Stale Financial Snapshots", auto_status["stale_snapshots_count"])

    if auto_status["pending_update"]:
        pend = auto_status["pending_update"]
        st.warning(
            f"Pending market-data update for `{pend.get('trading_date')}`: {pend.get('reason')} "
            f"(recorded {pend.get('recorded_at_utc')})."
        )

    last_failed = auto_status.get("last_failed")
    if last_failed:
        st.error(
            f"Last failed execution: `{last_failed.get('job_name')}` at `{last_failed.get('completion_time_utc')}` | "
            f"Reason: {last_failed.get('error_details') or 'Unknown error'}"
        )
    else:
        st.success("No failed job executions recorded in local automation logs.")

    act1, act2 = st.columns(2)
    with act1:
        if st.button("Run Daily Scan", type="primary", width="stretch", key="dash_run_daily_scan"):
            lock_dir = paths.data_dir / "free_nse" / "locks"
            log_dir = paths.data_dir / "free_nse" / "logs"
            try:
                with JobLock(lock_dir, "daily_pipeline"):
                    with st.spinner("Running daily technical scan on latest completed regular NSE session..."):
                        scan_out = _execute_daily_scan_with_log(
                            paths,
                            log_dir=log_dir,
                            requested_date=overview["latest_nse_date"]
                            if overview["latest_nse_date"] != "Unavailable"
                            else date.today().isoformat(),
                        )
                st.cache_data.clear()
                st.session_state["cache_epoch"] = st.session_state.get("cache_epoch", 0) + 1
                if scan_out.get("status") == "SUCCESS":
                    st.success(f"Daily scan completed for cutoff {scan_out.get('cutoff')}.")
                    st.rerun()
                else:
                    st.error(f"Daily scan failed: {scan_out.get('error')}")
            except JobLockError as exc:
                st.warning(f"Cannot start daily scan: {exc}")

    with act2:
        if st.button("Run Quarterly Refresh", width="stretch", key="dash_run_quarterly"):
            try:
                with st.spinner("Running quarterly fundamental refresh into staging..."):
                    q_out = run_quarterly_refresh(paths)
                st.cache_data.clear()
                st.session_state["cache_epoch"] = st.session_state.get("cache_epoch", 0) + 1
                if q_out.get("status") == "FAILED":
                    st.error(f"Quarterly refresh failed: {q_out.get('error')}")
                else:
                    st.success("Quarterly refresh prepared a new proposal awaiting user approval on the Fundamental Universe page.")
                    st.rerun()
            except JobLockError as exc:
                st.warning(f"Cannot start quarterly refresh: {exc}")

    if auto_status["scheduled_tasks"]:
        st.caption("Windows Task Scheduler Status")
        st.dataframe(pd.DataFrame(auto_status["scheduled_tasks"]), width="stretch", hide_index=True)

    if auto_status["recent_history"]:
        with st.expander(f"Recent Automation Job Logs ({len(auto_status['recent_history'])})", expanded=False):
            st.dataframe(pd.DataFrame(auto_status["recent_history"]), width="stretch", hide_index=True)


def render_fundamental_universe_page(paths: AppPaths) -> None:
    st.header("Fundamental Universe")
    st.caption(
        "Target dynamic universe: ~500 qualified Main Board and eligible SME companies. "
        "Banks, NBFCs, and Insurance companies use sector-specific scoring."
    )

    data = load_fundamental_universe(paths)
    counts = data["counts"]
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Qualified", counts.get(QUALIFIED, 0))
    m2.metric("Review", counts.get(REVIEW, 0))
    m3.metric("Disqualified", counts.get(DISQUALIFIED, 0))
    m4.metric("Target Universe", data["target_universe_size"])

    if not data["database_supports_500"]:
        st.warning(
            f"Actual database currently has {counts.get(QUALIFIED, 0)} QUALIFIED companies "
            f"(DB: `{data['db_path']}`). Do not assume 500 qualified companies until filings or "
            "Screener exports populate the database."
        )

    with st.expander("Import Screener CSV (Manual Export)", expanded=False):
        st.caption(
            "Manual Screener CSV export only (must include an `NSE Code` or `Symbol`/`Ticker` column). "
            "No website scraping is performed. Note: Screener exports are current snapshots, not point-in-time backtest data."
        )
        writable_default = str(paths.journal_db)
        target_db_choice = st.selectbox(
            "Target SQLite DB for Screener Import",
            options=list(dict.fromkeys([writable_default, str(paths.fundamental_db)])),
            index=0,
            key="screener_target_db",
        )
        source_url = st.text_input(
            "Source description / URL",
            value="Manual Screener export",
            key="screener_source_url",
        )
        uploaded = st.file_uploader("Upload Screener CSV", type=["csv"], key="screener_csv_uploader")
        if uploaded is not None and st.button("Import Screener CSV & Refresh Snapshots", key="run_screener_import"):
            try:
                with st.spinner("Importing Screener CSV and computing fundamental snapshots..."):
                    report = import_screener_csv_to_db(
                        uploaded.getvalue(),
                        filename=uploaded.name,
                        db_path=target_db_choice,
                        universe_file=paths.universe_file,
                        source_url=source_url,
                    )
                st.cache_data.clear()
                st.success(
                    f"Imported {report['imported_rows']} rows from `{report['source_filename']}` "
                    f"(mapped: {report['mapped_count']}, duplicates: {report['duplicates']}). "
                    f"Updated snapshot counts: {report['snapshot_counts']}"
                )
                if report["unmapped_companies"]:
                    st.warning(f"Unmapped companies ({len(report['unmapped_companies'])}):")
                    st.dataframe(pd.DataFrame(report["unmapped_companies"]), width="stretch", hide_index=True)
                if report["observation_errors"]:
                    st.error(f"Observation import errors ({len(report['observation_errors'])}):")
                    st.dataframe(pd.DataFrame(report["observation_errors"]), width="stretch", hide_index=True)
                if report["unmapped_columns"]:
                    st.info("Unmapped CSV columns: " + ", ".join(report["unmapped_columns"]))
            except FundamentalImportError as exc:
                st.error(f"Screener import rejected: {exc}")
            except Exception as exc:
                st.error(f"Import failed: {exc}")

    with st.expander("Quarterly Fundamental Refresh & Approval Gate", expanded=False):
        st.caption(
            "Quarterly refresh stages updated scores and compares them against the prior snapshot. "
            "Proposed qualified watchlists never replace the active universe without explicit user approval."
        )
        auto_status = _cached_automation_status(
            str(paths.nse_dir),
            str(paths.fundamental_db),
            str(paths.journal_db),
            str(paths.processed_dir),
            str(paths.history_dir),
            str(paths.universe_file),
            str(paths.reports_dir),
            str(paths.scanner_cache_path),
            st.session_state.get("cache_epoch", 0),
        )
        qc1, qc2, qc3 = st.columns(3)
        qc1.metric("Stale Snapshots", auto_status["stale_snapshots_count"])
        qc2.metric("Missing Fundamental Snapshots", auto_status["missing_snapshots_count"])
        qc3.metric("Last Refresh", str(auto_status["last_fundamental_refresh_time"])[:19])

        filings_dir_input = st.text_input(
            "Local XBRL Filings Directory (optional)",
            value="",
            key="q_filings_dir",
        )
        if st.button("Run Quarterly Refresh", key="fund_run_quarterly_btn"):
            try:
                with st.spinner("Running quarterly refresh and generating comparison proposal..."):
                    q_res = run_quarterly_refresh(
                        paths,
                        filings_dir=filings_dir_input.strip() or None,
                    )
                st.cache_data.clear()
                st.session_state["cache_epoch"] = st.session_state.get("cache_epoch", 0) + 1
                if q_res.get("status") == "FAILED":
                    st.error(f"Quarterly refresh failed: {q_res.get('error')}")
                else:
                    st.success("Proposed fundamental refresh ready for review below.")
                    st.rerun()
            except JobLockError as exc:
                st.warning(f"Cannot start quarterly refresh: {exc}")

        proposal = auto_status.get("proposal")
        if proposal:
            comp = proposal.get("comparison", {})
            st.write(
                f"**Proposal `{proposal.get('proposal_id')}`** | Status: `{proposal.get('approval_status')}` | "
                f"Created: `{proposal.get('created_at_utc')}` | "
                f"Preserved stale snapshots: {proposal.get('preserved_stale_snapshots', 0)}"
            )
            pc1, pc2, pc3, pc4 = st.columns(4)
            pc1.metric("Proposed Additions", len(comp.get("additions", [])))
            pc2.metric("Proposed Removals", len(comp.get("removals", [])))
            pc3.metric("Review Companies", len(comp.get("review_companies", [])))
            pc4.metric("Stale Companies", len(comp.get("stale_companies", [])))

            if comp.get("additions"):
                st.write("Additions (newly QUALIFIED):")
                st.dataframe(pd.DataFrame(comp["additions"]), width="stretch", hide_index=True)
            if comp.get("removals"):
                st.write("Removals (no longer QUALIFIED):")
                st.dataframe(pd.DataFrame(comp["removals"]), width="stretch", hide_index=True)

            if proposal.get("approval_status") == "PENDING_APPROVAL":
                ap_note = st.text_input(
                    "Approval / Rejection Note",
                    value="Reviewed and approved via Dashboard",
                    key="q_approval_note",
                )
                ab1, ab2 = st.columns(2)
                if ab1.button("Approve Proposed Qualified Watchlist", type="primary", key="q_approve_btn"):
                    try:
                        approve_proposed_universe(paths, approver_note=ap_note)
                        st.cache_data.clear()
                        st.session_state["cache_epoch"] = st.session_state.get("cache_epoch", 0) + 1
                        st.success("Approved and activated updated qualified watchlist.")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Approval failed: {exc}")
                if ab2.button("Reject Proposal", key="q_reject_btn"):
                    try:
                        reject_proposed_universe(paths, reason=ap_note)
                        st.cache_data.clear()
                        st.session_state["cache_epoch"] = st.session_state.get("cache_epoch", 0) + 1
                        st.info("Proposal rejected; active watchlist unchanged.")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Rejection failed: {exc}")

        approved = auto_status.get("approved_watchlist")
        if approved:
            st.caption(
                f"Active Approved Watchlist: `{approved.get('proposal_id')}` "
                f"(approved `{approved.get('approved_at_utc')}`, "
                f"QUALIFIED={approved.get('counts', {}).get(QUALIFIED, 0)})"
            )

    df = data["records"]
    if df.empty:
        st.info(
            "No fundamental snapshots found in the selected SQLite database. "
            "Import NSE XBRL filings via `fundamental_cli.py` or upload a Screener CSV above."
        )
        return

    f1, f2, f3, f4, f5 = st.columns([1.2, 1.2, 1.1, 1.3, 1.0])
    status_filter = f1.multiselect(
        "Qualification Status",
        options=[QUALIFIED, REVIEW, DISQUALIFIED],
        default=[QUALIFIED, REVIEW, DISQUALIFIED],
        key="fund_status_filter",
    )
    sectors = sorted(df["sector"].dropna().astype(str).unique())
    sector_filter = f2.multiselect("Sector / Industry", options=sectors, default=[], key="fund_sector_filter")
    mcaps = sorted(df["market_cap_category"].dropna().astype(str).unique())
    mcap_filter = f3.multiselect("Market-Cap Category", options=mcaps, default=[], key="fund_mcap_filter")
    search_text = f4.text_input("Search Company / Symbol / ISIN", value="", key="fund_search")
    sort_asc = f5.selectbox("Sort Score", options=["Descending", "Ascending"], index=0, key="fund_sort") == "Ascending"

    filtered = df.copy()
    if status_filter:
        filtered = filtered.loc[filtered["qualification_status"].isin(status_filter)]
    if sector_filter:
        filtered = filtered.loc[filtered["sector"].isin(sector_filter)]
    if mcap_filter:
        filtered = filtered.loc[filtered["market_cap_category"].isin(mcap_filter)]
    if search_text.strip():
        q = search_text.strip().lower()
        mask = (
            filtered["symbol"].astype(str).str.lower().str.contains(q, na=False)
            | filtered["company_name"].astype(str).str.lower().str.contains(q, na=False)
            | filtered["isin"].astype(str).str.lower().str.contains(q, na=False)
        )
        filtered = filtered.loc[mask]

    filtered = filtered.sort_values(
        ["fundamental_score", "symbol"], ascending=[sort_asc, True], na_position="last"
    ).reset_index(drop=True)

    summary_cols = [
        "symbol",
        "company_name",
        "isin",
        "sector",
        "financial_category",
        "market_cap_category",
        "qualification_status",
        "fundamental_score",
        "data_coverage_pct",
        "latest_reporting_date",
        "latest_publication_timestamp",
        "reason_codes",
    ]
    metric_cols = [
        "revenue",
        "net_profit",
        "operating_profit",
        "roe",
        "roce",
        "roa",
        "debt_equity",
        "interest_coverage",
        "operating_cash_flow",
        "pe",
        "pb",
        "ev_ebitda",
        "gnpa",
        "nnpa",
        "cet1",
        "capital_adequacy",
        "solvency_ratio",
        "promoter_holding",
        "promoter_pledge",
    ]
    display_cols = [c for c in summary_cols + metric_cols if c in filtered.columns]

    st.caption(
        f"Showing {len(filtered)} of {len(df)} companies. "
        "Missing or unsupported financial metrics remain blank/NaN and are never set to zero."
    )
    st.dataframe(filtered[display_cols], width="stretch", hide_index=True)

    st.download_button(
        "Export Fundamental Universe CSV",
        data=_csv_bytes(filtered[display_cols]),
        file_name="fundamental_universe.csv",
        mime="text/csv",
        key="export_fund_csv",
    )

    if not filtered.empty:
        selected_sym = st.selectbox(
            "Inspect Source & Reporting Details",
            options=filtered["symbol"].tolist(),
            key="fund_inspect_sym",
        )
        row = filtered.loc[filtered["symbol"] == selected_sym].iloc[0]
        with st.container(border=True):
            st.write(
                f"**{row['company_name']} ({row['symbol']})** | ISIN: `{row['isin']}` | "
                f"Category: `{row['financial_category']}` | Status: `{row['qualification_status']}` | "
                f"Score: `{_fmt_num(row['fundamental_score'])}`"
            )
            st.write(
                f"Reporting Date: `{row['latest_reporting_date'] or 'Unavailable'}` | "
                f"Publication Timestamp: `{row['latest_publication_timestamp'] or 'Unavailable'}` | "
                f"Snapshot Timestamp: `{row['snapshot_timestamp'] or 'Unavailable'}`"
            )
            st.write(f"Category Pillar Scores: `{row['category_score'] or 'Unavailable'}`")
            st.write(f"Reason Codes: `{row['reason_codes'] or 'None'}`")
            st.write(f"Source References: `{row['source_references'] or 'Unavailable'}`")


def render_swing_scanner_page(paths: AppPaths) -> None:
    st.header("Swing Scanner")
    st.caption(
        "Daily EOD Momentum Breakout and EMA20 Pullback scanner powered by `swing_scanner.py`. "
        "Technical-development mode and fundamental-qualified mode are strictly separated."
    )

    available_dates = get_available_scan_dates(paths)
    if not available_dates:
        st.warning(
            f"No normalized OHLCV history or NIFTY50 data found in `{paths.processed_dir}`. "
            "Check the Data Status page."
        )
        return

    c1, c2, c3 = st.columns(3)
    mode_label = c1.radio(
        "Qualification Mode",
        options=["Technical-Development (OHLCV Only)", "Fundamental-Qualified (QUALIFIED Only)"],
        index=0,
        key="scan_mode_radio",
    )
    scan_mode = (
        "fundamental-qualified"
        if mode_label.startswith("Fundamental-Qualified")
        else "technical-development"
    )
    strategy_choice = c2.selectbox(
        "Strategy Scanner",
        options=["Both Strategies", "Momentum Breakout", "EMA20 Pullback"],
        index=0,
        key="scan_strategy_choice",
    )
    cutoff_date = c3.selectbox(
        "Scan Cutoff Date (Completed Sessions)",
        options=available_dates,
        index=0,
        key="scan_cutoff_date",
    )

    st.info(
        "Market trend confirmation (`MARKET_REGIME` / Nifty bullish + completed weekly trend check) "
        "is enforced by `swing_scanner.py`; the existing engine does not support disabling market trend confirmation."
    )
    if scan_mode == "fundamental-qualified":
        st.warning(
            "Fundamental-Qualified mode excludes all companies whose latest snapshot is not `QUALIFIED`. "
            "Technical-development signals do not imply fundamental suitability."
        )

    if st.button("Run Swing Scan", type="primary", key="run_swing_scan_btn"):
        try:
            with st.spinner("Running swing scanner across universe..."):
                report = execute_swing_scan(
                    paths,
                    scan_mode=scan_mode,
                    cutoff=cutoff_date,
                    save_cache=True,
                )
            st.session_state["last_scan_report"] = report
            st.cache_data.clear()
        except Exception as exc:
            st.error(f"Swing scan failed: {exc}")

    report = st.session_state.get("last_scan_report")
    if not report:
        st.info("Select mode, strategy, and cutoff date above, then click **Run Swing Scan**.")
        return

    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Evaluated", report["symbols_evaluated"])
    m2.metric("Eligible", report["symbols_eligible"])
    m3.metric("Blocked (Data Quality)", report["symbols_blocked"])
    m4.metric("Breakout Matches", report["breakout_matches"])
    m5.metric("EMA20 Pullback Matches", report["pullback_matches"])
    st.caption(
        f"Mode: `{report['scan_mode']}` | Cutoff: `{report['cutoff']}` | "
        f"Market Regime: `{report.get('market_regime', 'UNAVAILABLE')}` | "
        f"Price Basis: `{report.get('price_basis', 'Unavailable')}` | "
        f"Source: `{report.get('market_data_dir', paths.processed_dir)}`"
    )

    df = scan_results_to_dataframe(report["all_results"])
    if df.empty:
        st.warning("No symbols returned from scanner.")
        return

    # Ensure data-quality blocked rows are never flagged as positive signals.
    df.loc[df["data_quality_status"] != "VALID", ["breakout_match", "pullback_match"]] = False

    fc1, fc2, fc3, fc4 = st.columns([1.2, 1.1, 1.2, 1.0])
    view_filter = fc1.selectbox(
        "Match Filter",
        options=["Matches Only", "All Evaluated", "Blocked Only"],
        index=0,
        key="scan_view_filter",
    )
    dq_filter = fc2.multiselect(
        "Data-Quality Status",
        options=["VALID", "BLOCKED"],
        default=["VALID", "BLOCKED"],
        key="scan_dq_filter",
    )
    search_sym = fc3.text_input("Filter Symbol / Company", value="", key="scan_search")
    sort_col = fc4.selectbox(
        "Sort By",
        options=["strategy_ranking", "relative_strength", "momentum_score", "relative_volume", "rsi", "symbol"],
        index=0,
        key="scan_sort_col",
    )

    filtered = df.copy()
    if strategy_choice == "Momentum Breakout" and view_filter == "Matches Only":
        filtered = filtered.loc[filtered["breakout_match"]]
    elif strategy_choice == "EMA20 Pullback" and view_filter == "Matches Only":
        filtered = filtered.loc[filtered["pullback_match"]]
    elif view_filter == "Matches Only":
        filtered = filtered.loc[filtered["breakout_match"] | filtered["pullback_match"]]
    elif view_filter == "Blocked Only":
        filtered = filtered.loc[filtered["data_quality_status"] != "VALID"]

    if dq_filter:
        filtered = filtered.loc[filtered["data_quality_status"].isin(dq_filter)]
    if search_sym.strip():
        q = search_sym.strip().lower()
        filtered = filtered.loc[
            filtered["symbol"].astype(str).str.lower().str.contains(q, na=False)
            | filtered["company_name"].astype(str).str.lower().str.contains(q, na=False)
        ]

    ascending = sort_col == "symbol"
    filtered = filtered.sort_values(
        [sort_col, "symbol"], ascending=[ascending, True], na_position="last"
    ).reset_index(drop=True)

    show_cols = [
        "company_name",
        "symbol",
        "latest_close",
        "relative_strength",
        "momentum_score",
        "relative_volume",
        "ema20",
        "ema50",
        "sma200",
        "rsi",
        "weekly_confirmation",
        "market_regime",
        "strategy",
        "strategy_ranking",
        "fundamental_status",
        "matched_breakout",
        "failed_breakout",
        "matched_pullback",
        "failed_pullback",
        "data_quality_status",
        "reason",
    ]
    st.dataframe(filtered[[c for c in show_cols if c in filtered.columns]], width="stretch", hide_index=True)

    st.download_button(
        "Export Scan Results CSV",
        data=_csv_bytes(filtered),
        file_name=f"swing_scan_{report['scan_mode']}_{report['cutoff'] or 'latest'}.csv",
        mime="text/csv",
        key="export_scan_csv",
    )


def render_stock_analysis_page(paths: AppPaths) -> None:
    st.header("Stock Analysis")
    master = load_security_master(paths)
    if master.empty:
        st.warning("Security master is empty. Verify `nifty500_universe.csv` or SQLite `securities`.")
        return

    options = [
        f"{row['yahoo_symbol']} - {row['company_name']}"
        for row in master.to_dict("records")
    ]
    c1, c2 = st.columns([2.5, 1.0])
    chosen = c1.selectbox("Select Company", options=options, index=0, key="stock_analysis_select")
    symbol = chosen.split(" - ", 1)[0]
    lookback = c2.slider("Chart Sessions", min_value=60, max_value=1260, value=260, step=20, key="stock_lookback")

    analysis = load_stock_analysis(paths, symbol)
    meta = analysis["meta"]
    latest_dt = analysis["latest_trading_date"] or "Unavailable"

    st.warning(
        f"Latest available trading date: **{latest_dt}** (stored historical EOD data; not live market data)."
    )

    if analysis["price_error"]:
        st.error(analysis["price_error"])

    warnings = analysis["warnings"]
    if warnings:
        with st.expander(f"Data-Quality Warnings ({len(warnings)})", expanded=True):
            st.dataframe(pd.DataFrame(warnings), width="stretch", hide_index=True)

    ind_df = analysis["indicators"]
    if not ind_df.empty:
        chart_df = ind_df.tail(lookback).copy()
        fig = build_stock_analysis_figure(
            chart_df,
            meta["yahoo_symbol"],
            breakout_signals=analysis["breakout_signals"],
            pullback_signals=analysis["pullback_signals"],
        )
        st.plotly_chart(fig, width="stretch")

        latest_row = ind_df.iloc[-1]
        k1, k2, k3, k4, k5, k6 = st.columns(6)
        k1.metric("Close", _fmt_inr(latest_row.get("Close")))
        k2.metric("EMA20", _fmt_num(latest_row.get("EMA20")))
        k3.metric("EMA50", _fmt_num(latest_row.get("EMA50")))
        k4.metric("SMA200", _fmt_num(latest_row.get("SMA200")))
        k5.metric("RSI14", _fmt_num(latest_row.get("RSI14")))
        k6.metric("ATR14", _fmt_num(latest_row.get("ATR14")))

    col_left, col_right = st.columns(2)
    with col_left:
        st.subheader("Fundamental Summary")
        fund = analysis["fundamental"]
        if not fund:
            st.info("No fundamental snapshot available for this security in the active DB.")
        else:
            st.write(
                f"Status: `{fund.get('qualification_status')}` | "
                f"Score: `{_fmt_num(fund.get('fundamental_score'))}` | "
                f"Category: `{fund.get('financial_category')}` | "
                f"Coverage: `{_fmt_num(fund.get('data_coverage_pct'))}%`"
            )
            summary_items = [
                {"Metric": key, "Value": fund.get(key)}
                for key in (
                    "revenue",
                    "net_profit",
                    "operating_profit",
                    "roe",
                    "roce",
                    "roa",
                    "debt_equity",
                    "operating_cash_flow",
                    "pe",
                    "pb",
                    "gnpa",
                    "cet1",
                )
                if key in fund and pd.notna(fund.get(key))
            ]
            if summary_items:
                st.dataframe(pd.DataFrame(summary_items), width="stretch", hide_index=True)
            else:
                st.info("Snapshot exists, but individual financial metrics are unavailable.")

    with col_right:
        st.subheader("Signal History (Breakout & Pullback)")
        b_sigs = analysis["breakout_signals"]
        p_sigs = analysis["pullback_signals"]
        combined_sigs = pd.concat([b_sigs, p_sigs], ignore_index=True)
        if combined_sigs.empty:
            st.info("No historical Breakout or EMA20 Pullback signals triggered on valid sessions.")
        else:
            combined_sigs = combined_sigs.sort_values("date", ascending=False).reset_index(drop=True)
            st.dataframe(combined_sigs, width="stretch", hide_index=True)


def render_trade_planner_page(paths: AppPaths) -> None:
    st.header("Trade Planner")
    st.caption(
        "Manual trade sizing and risk planner connected to `trade_planning.py` and `backtest/costs.py`. "
        "Trade plans are research proposals only; no broker orders are created or submitted."
    )

    master = load_security_master(paths)
    symbols = master["yahoo_symbol"].tolist() if not master.empty else ["RELIANCE.NS"]
    col_a, col_b, col_c = st.columns(3)
    selected_sym = col_a.selectbox("Company", options=symbols, index=0, key="tp_symbol")
    strategy = col_b.selectbox(
        "Strategy",
        options=["MOMENTUM_BREAKOUT", "EMA20_PULLBACK"],
        index=0,
        key="tp_strategy",
    )
    stop_method = col_c.selectbox(
        "Stop Methodology",
        options=["ATR", "SWING_LOW", "EMA20", "BREAKOUT_LEVEL"],
        index=0,
        key="tp_stop_method",
    )

    analysis = load_stock_analysis(paths, selected_sym)
    ind = analysis["indicators"]
    defaults = {
        "close": 100.0,
        "atr": 5.0,
        "ema20": 95.0,
        "swing_low": 92.0,
        "breakout_level": 96.0,
    }
    missing_fields: list[str] = []

    def _valid_pos(val: object) -> float | None:
        if val is None or pd.isna(val):
            return None
        try:
            num = float(val)
        except (TypeError, ValueError):
            return None
        return num if math.isfinite(num) and num > 0 else None

    if not ind.empty:
        last = ind.iloc[-1]
        c_val = _valid_pos(last.get("Close"))
        if c_val is not None:
            defaults["close"] = c_val
        else:
            missing_fields.append("Close")

        a_val = _valid_pos(last.get("ATR14"))
        if a_val is not None:
            defaults["atr"] = a_val
        else:
            missing_fields.append("ATR14")

        e_val = _valid_pos(last.get("EMA20"))
        if e_val is not None:
            defaults["ema20"] = e_val
        else:
            missing_fields.append("EMA20")

        lows = pd.to_numeric(ind["Low"].tail(5), errors="coerce").dropna() if "Low" in ind.columns else pd.Series(dtype=float)
        sw_val = _valid_pos(lows.min()) if not lows.empty else None
        if sw_val is not None:
            defaults["swing_low"] = sw_val
        else:
            missing_fields.append("Swing Low")

        bo_val = _valid_pos(last.get("PRIOR_20_SESSION_HIGH")) if "PRIOR_20_SESSION_HIGH" in ind.columns else None
        if bo_val is not None:
            defaults["breakout_level"] = bo_val
        else:
            missing_fields.append("Prior Breakout Level")
    else:
        missing_fields.extend(["Close", "ATR14", "EMA20", "Swing Low", "Prior Breakout Level"])

    if analysis.get("price_error") or missing_fields:
        warn_parts = []
        if analysis.get("price_error"):
            warn_parts.append(str(analysis["price_error"]))
        if missing_fields:
            warn_parts.append(
                f"Unavailable/non-finite indicators for {selected_sym}: {', '.join(missing_fields)} "
                "(using safe fallback defaults; never copied from previous company)."
            )
        st.warning(" | ".join(warn_parts))

    tp_price_keys = ("tp_entry", "tp_atr", "tp_swing_low", "tp_ema20", "tp_breakout_lvl")
    if st.session_state.get("tp_prev_symbol") != selected_sym or any(
        k not in st.session_state for k in tp_price_keys
    ):
        st.session_state["tp_entry"] = max(0.01, round(defaults["close"], 2))
        st.session_state["tp_atr"] = max(0.01, round(defaults["atr"], 2))
        st.session_state["tp_swing_low"] = max(0.01, round(defaults["swing_low"], 2))
        st.session_state["tp_ema20"] = max(0.01, round(defaults["ema20"], 2))
        st.session_state["tp_breakout_lvl"] = max(0.01, round(defaults["breakout_level"], 2))
        st.session_state["tp_prev_symbol"] = selected_sym

    p1, p2, p3, p4 = st.columns(4)
    entry_ref = p1.number_input("Entry Reference (INR)", min_value=0.01, step=1.0, key="tp_entry")
    atr_val = p2.number_input("ATR (14)", min_value=0.01, step=0.5, key="tp_atr")
    atr_mult = p3.number_input("ATR Multiplier", min_value=0.1, value=2.0, step=0.5, key="tp_atr_mult")
    rr_target = p4.selectbox("Reward / Risk Target", options=[1.5, 2.0, 2.5, 3.0], index=1, key="tp_rr")

    s1, s2, s3 = st.columns(3)
    swing_low = s1.number_input("Recent Swing Low", min_value=0.01, step=1.0, key="tp_swing_low")
    ema20_val = s2.number_input("EMA20", min_value=0.01, step=1.0, key="tp_ema20")
    breakout_lvl = s3.number_input("Prior Breakout Level", min_value=0.01, step=1.0, key="tp_breakout_lvl")

    r1, r2, r3, r4 = st.columns(4)
    capital = r1.number_input("Capital Allocation (INR)", min_value=1000.0, value=1_000_000.0, step=50_000.0, key="tp_capital")
    available_cash = r2.number_input("Available Cash (INR)", min_value=1000.0, value=1_000_000.0, step=50_000.0, key="tp_cash")
    risk_pct = r3.number_input("Max Risk per Trade (%)", min_value=0.1, max_value=10.0, value=1.0, step=0.25, key="tp_risk_pct")
    max_stock_pct = r4.number_input("Max Single Stock Exposure (%)", min_value=1.0, max_value=100.0, value=25.0, step=5.0, key="tp_max_stock")

    sector = str(analysis["meta"].get("sector") or "")
    try:
        plan_out = build_manual_trade_plan(
            symbol=selected_sym,
            strategy=strategy,
            entry_reference=entry_ref,
            atr=atr_val,
            stop_method=stop_method,
            atr_multiplier=atr_mult,
            reward_risk_multiple=float(rr_target),
            capital=capital,
            cash=available_cash,
            risk_per_trade=risk_pct / 100.0,
            swing_low=swing_low,
            ema20=ema20_val,
            breakout_level=breakout_lvl,
            sector=sector,
            max_single_stock_allocation_pct=max_stock_pct,
        )
        st.subheader("Proposed Current Trade Plan (Manual Review Only)")
        if plan_out["rejection_reasons"]:
            st.error("Plan rejected: " + ", ".join(plan_out["rejection_reasons"]))
        elif plan_out["is_valid"]:
            st.success("Proposed manual trade plan is valid under configured risk limits (not an order).")

        m1, m2, m3, m4, m5 = st.columns(5)
        m1.metric("Proposed Entry", _fmt_inr(plan_out["proposed_entry"]))
        m2.metric("Stop-Loss", _fmt_inr(plan_out["stop_loss"]))
        m3.metric("Target Price", _fmt_inr(plan_out["target_price"]))
        m4.metric("Risk / Share", _fmt_inr(plan_out["risk_per_share"]))
        m5.metric("Recommended Qty", int(plan_out["recommended_quantity"]))

        m6, m7, m8, m9, m10 = st.columns(5)
        m6.metric("Capital Required", _fmt_inr(plan_out["capital_required"]))
        m7.metric("Est. Buy Costs", _fmt_inr(plan_out["estimated_buy_costs"]))
        m8.metric("Est. Round-Trip Costs", _fmt_inr(plan_out["estimated_round_trip_costs"]))
        m9.metric("Risk / Reward", f"{plan_out['reward_risk_ratio']:.2f}R")
        m10.metric("Portfolio Exposure", f"{plan_out['portfolio_exposure_pct']:.2f}%")

        if plan_out["is_valid"] and st.button("Save Proposed Plan to Watchlist", key="tp_save_watchlist"):
            add_or_update_watchlist(
                paths.journal_db,
                symbol=selected_sym,
                isin=str(analysis["meta"].get("isin") or ""),
                company_name=str(analysis["meta"].get("company_name") or ""),
                strategy=strategy,
                planned_entry=plan_out["proposed_entry"],
                planned_stop=plan_out["stop_loss"],
                planned_target=plan_out["target_price"],
                notes=f"Planned from Trade Planner ({stop_method}, {rr_target}R, qty={plan_out['recommended_quantity']})",
            )
            st.success(f"Saved {selected_sym} to local watchlist.")
    except ValueError as exc:
        st.error(f"Invalid trade plan input: {exc}")

    st.divider()
    st.subheader("Simulated Historical Fills (Backtest Archive)")
    st.caption("Separated from proposed trade plans above. These rows are historical simulation fills from `nse-trader/reports/`.")
    fills = load_simulated_historical_fills(paths, symbol=selected_sym)
    if fills.empty:
        st.info(f"No simulated historical fills found for {selected_sym} in saved reports.")
    else:
        cols = [
            "source_report",
            "strategy",
            "symbol",
            "signal_date",
            "entry_date",
            "exit_date",
            "exit_reason",
            "entry_fill_price",
            "exit_fill_price",
            "stop_price",
            "shares",
            "realized_net_pnl",
            "total_costs",
        ]
        st.dataframe(fills[[c for c in cols if c in fills.columns]].head(100), width="stretch", hide_index=True)


def render_backtesting_page(paths: AppPaths) -> None:
    st.header("Backtesting")
    st.caption(
        "Reuses `backtest/engine.py`, `backtest/portfolio.py`, and `backtest/reporting.py`. "
        "Technical-development backtests and fundamental-qualified backtests are never equivalent."
    )

    tab_run, tab_saved = st.tabs(["Run Backtest Simulation", "Saved Technical-Development Baseline Reports"])

    with tab_run:
        available_dates = get_available_scan_dates(paths)
        min_date = available_dates[-1] if available_dates else "2022-01-01"
        max_date = available_dates[0] if available_dates else "2026-12-04"

        c1, c2, c3, c4 = st.columns(4)
        strategy = c1.selectbox("Strategy", options=["BREAKOUT", "PULLBACK"], index=0, key="bt_strategy")
        mode_choice = c2.selectbox(
            "Backtest Mode",
            options=["technical-development", "fundamental-qualified"],
            index=0,
            key="bt_mode",
        )
        start_dt = c3.date_input("Start Date", value=date.fromisoformat(min_date), key="bt_start")
        end_dt = c4.date_input("End Date", value=date.fromisoformat(max_date), key="bt_end")

        c5, c6, c7, c8 = st.columns(4)
        stop_method = c5.selectbox("Stop Methodology", options=["ATR", "SWING_LOW", "EMA20", "BREAKOUT_LEVEL"], index=0, key="bt_stop_method")
        atr_mult = c6.number_input("ATR Stop Multiplier", min_value=0.5, max_value=5.0, value=2.0, step=0.5, key="bt_atr_mult")
        rr_scenario = c7.selectbox("Reward / Risk Scenario", options=[1.5, 2.0, 2.5], index=1, key="bt_rr")
        init_cap = c8.number_input("Initial Capital (INR)", min_value=10_000.0, value=1_000_000.0, step=100_000.0, key="bt_cap")

        p1, p2, p3, p4 = st.columns(4)
        risk_pct = p1.number_input("Risk per Trade (%)", min_value=0.1, max_value=10.0, value=1.0, step=0.25, key="bt_risk")
        max_pos = p2.number_input("Max Simultaneous Positions", min_value=1, max_value=50, value=10, step=1, key="bt_max_pos")
        cash_res = p3.number_input("Cash Reserve (%)", min_value=0.0, max_value=50.0, value=10.0, step=5.0, key="bt_cash_res")
        max_sector = p4.number_input("Max Sector Exposure (%)", min_value=5.0, max_value=100.0, value=100.0, step=5.0, key="bt_max_sec")

        if mode_choice == "fundamental-qualified":
            st.warning(
                "**Fundamental-Qualified Backtest Caveat:** Current `fundamental_snapshots` are not a full "
                "point-in-time historical fundamental database. Results cannot be compared as equivalent to "
                "technical-development runs."
            )
        else:
            st.info(
                "**Technical-Development Backtest:** Evaluates OHLCV technical signals only, without "
                "fundamental qualification gating."
            )

        if st.button("Run Backtest", type="primary", key="run_bt_btn"):
            try:
                with st.spinner("Running portfolio simulation..."):
                    bt_out = run_on_demand_backtest(
                        paths,
                        strategy=strategy,
                        mode=mode_choice,
                        start_date=start_dt.isoformat(),
                        end_date=end_dt.isoformat(),
                        stop_method=stop_method,
                        atr_multiplier=float(atr_mult),
                        reward_risk_multiple=float(rr_scenario),
                        starting_capital=float(init_cap),
                        risk_per_trade=float(risk_pct) / 100.0,
                        max_simultaneous_positions=int(max_pos),
                        cash_reserve_fraction=float(cash_res) / 100.0,
                        max_sector_exposure_pct=float(max_sector),
                    )
                st.session_state["last_backtest_result"] = bt_out
            except Exception as exc:
                st.error(f"Backtest failed: {exc}")

        bt_out = st.session_state.get("last_backtest_result")
        if not bt_out:
            st.info("Configure parameters above and click **Run Backtest**. No metrics are invented before a run.")
        else:
            summary = bt_out["summary"]
            st.subheader(
                f"Results ({summary['mode'].upper()} | {summary['strategy']} | "
                f"{summary['data_start_date']} to {summary['data_end_date']})"
            )
            if summary.get("qualified_universe_count") == 0:
                st.warning("Zero companies currently have `QUALIFIED` status in the selected fundamental DB; 0 candidate signals remain.")

            m1, m2, m3, m4, m5 = st.columns(5)
            m1.metric("Total Closed Trades", summary["total_trades"])
            m2.metric("Win Rate", f"{summary['win_rate_pct']:.2f}%")
            pf_val = summary["profit_factor"]
            m3.metric("Profit Factor", "INF" if pf_val == float("inf") else f"{pf_val:.2f}")
            m4.metric("Net P&L", _fmt_inr(summary["net_profit"]))
            m5.metric("Max Drawdown", f"{summary['max_drawdown_pct']:.2f}%")

            m6, m7, m8, m9 = st.columns(4)
            m6.metric("Average R Multiple", _fmt_num(summary.get("average_r_multiple")))
            m7.metric("Expectancy / Trade", _fmt_inr(summary.get("expectancy")))
            m8.metric("Avg Holding (Sessions)", f"{summary['average_holding_sessions']:.1f}")
            m9.metric("Transaction Costs", _fmt_inr(summary["total_transaction_costs"]))

            eq_df = bt_out["equity"]
            if not eq_df.empty:
                eq_fig, dd_fig = build_equity_drawdown_figures(eq_df, title_prefix=f"{summary['mode']} - ")
                st.plotly_chart(eq_fig, width="stretch")
                st.plotly_chart(dd_fig, width="stretch")

            st.markdown("**Data Source, Coverage, and Known Limitations**")
            st.write(f"Source: `{bt_out['data_source']}` | Coverage: `{summary['data_start_date']}` to `{summary['data_end_date']}`")
            for note in bt_out["limitations"]:
                st.write(f"- {note}")

            trades_df = bt_out["trades"]
            executed = trades_df.loc[trades_df["status"].isin(["CLOSED", "OPEN_AT_END"])] if not trades_df.empty else pd.DataFrame()
            st.dataframe(executed, width="stretch", hide_index=True)
            st.download_button(
                "Export Backtest Trades CSV",
                data=_csv_bytes(trades_df),
                file_name=f"backtest_{summary['mode']}_{summary['strategy'].lower()}_trades.csv",
                mime="text/csv",
                key="export_bt_trades_csv",
            )

    with tab_saved:
        saved = load_saved_baseline_backtests(paths)
        if not saved["available"]:
            st.info(f"No saved `strategy_comparison.csv` found in `{saved['reports_dir']}`.")
        else:
            st.caption("Saved Technical-Development Baseline Reports (not fundamental-qualified).")
            st.dataframe(saved["comparison"], width="stretch", hide_index=True)
            comp = saved["comparison"]
            sc1, sc2 = st.columns(2)
            sel_strat = sc1.selectbox("Saved Strategy", options=sorted(comp["strategy"].unique()), key="saved_bt_strat")
            mults = sorted(comp.loc[comp["strategy"] == sel_strat, "atr_multiplier"].unique())
            sel_mult = sc2.selectbox("Saved ATR Multiplier", options=mults, key="saved_bt_mult")
            detail = load_saved_run_detail(paths, sel_strat, float(sel_mult))
            if not detail["equity"].empty:
                eq_fig, dd_fig = build_equity_drawdown_figures(detail["equity"], title_prefix="Saved Technical-Development Baseline - ")
                st.plotly_chart(eq_fig, width="stretch")
                st.plotly_chart(dd_fig, width="stretch")
            st.write(
                f"Average R Multiple: `{_fmt_num(detail['average_r_multiple'])}` | "
                f"Expectancy / Trade: `{_fmt_inr(detail['expectancy'])}`"
            )


def render_watchlist_journal_page(paths: AppPaths) -> None:
    st.header("Watchlist and Trade Journal")
    st.caption(
        "Local SQLite persistence for manual watchlist tracking and manual trade execution logging. "
        "No broker account integration or order submission."
    )

    tab_wl, tab_jr = st.tabs(["Watchlist", "Manual Trade Journal"])

    with tab_wl:
        with st.form("watchlist_form", clear_on_submit=False):
            c1, c2, c3 = st.columns(3)
            sym = c1.text_input("NSE Symbol (e.g. RELIANCE.NS)", key="wl_sym")
            cname = c2.text_input("Company Name", key="wl_cname")
            strat = c3.selectbox("Strategy", options=["MOMENTUM_BREAKOUT", "EMA20_PULLBACK", "MANUAL_OTHER"], key="wl_strat")
            c4, c5, c6 = st.columns(3)
            p_entry = c4.text_input("Planned Entry (optional)", key="wl_entry")
            p_stop = c5.text_input("Planned Stop (optional)", key="wl_stop")
            p_target = c6.text_input("Planned Target (optional)", key="wl_target")
            notes = st.text_area("Notes", key="wl_notes")
            submitted = st.form_submit_button("Add / Update Watchlist Item")
            if submitted:
                try:
                    add_or_update_watchlist(
                        paths.journal_db,
                        symbol=sym,
                        company_name=cname,
                        strategy=strat,
                        planned_entry=p_entry or None,
                        planned_stop=p_stop or None,
                        planned_target=p_target or None,
                        notes=notes,
                    )
                    st.success(f"Saved {sym.strip().upper()} to watchlist.")
                except ValueError as exc:
                    st.error(f"Invalid watchlist input: {exc}")

        wl_df = list_watchlist(paths.journal_db)
        if wl_df.empty:
            st.info("Watchlist is currently empty.")
        else:
            st.dataframe(wl_df, width="stretch", hide_index=True)
            rc1, rc2 = st.columns([2, 1])
            rem_sym = rc1.selectbox("Remove Symbol from Watchlist", options=wl_df["symbol"].tolist(), key="wl_remove_sel")
            if rc2.button("Remove Selected", key="wl_remove_btn"):
                remove_watchlist_item(paths.journal_db, rem_sym)
                st.rerun()
            st.download_button(
                "Export Watchlist CSV",
                data=_csv_bytes(wl_df),
                file_name="watchlist.csv",
                mime="text/csv",
                key="export_wl_csv",
            )

    with tab_jr:
        with st.form("journal_add_form", clear_on_submit=False):
            st.subheader("Record Manual Trade")
            j1, j2, j3, j4 = st.columns(4)
            j_sym = j1.text_input("Symbol", key="jr_sym")
            j_strat = j2.selectbox("Strategy", options=["MOMENTUM_BREAKOUT", "EMA20_PULLBACK", "MANUAL_OTHER"], key="jr_strat")
            j_entry_dt = j3.text_input("Entry Date (YYYY-MM-DD)", value=date.today().isoformat(), key="jr_entry_dt")
            j_qty = j4.number_input("Quantity", min_value=1, value=10, step=1, key="jr_qty")

            j5, j6, j7, j8 = st.columns(4)
            j_entry_px = j5.text_input("Actual Entry Price", key="jr_entry_px")
            j_stop_px = j6.text_input("Stop Price (optional)", key="jr_stop_px")
            j_target_px = j7.text_input("Target Price (optional)", key="jr_target_px")
            j_costs = j8.text_input("Total Trade Costs", value="0.0", key="jr_costs")

            j9, j10, j11 = st.columns(3)
            j_exit_dt = j9.text_input("Exit Date (optional YYYY-MM-DD)", key="jr_exit_dt")
            j_exit_px = j10.text_input("Actual Exit Price (optional)", key="jr_exit_px")
            j_outcome = j11.selectbox("Outcome", options=list(VALID_OUTCOMES), index=0, key="jr_outcome")

            j_notes = st.text_area("Trade Notes", key="jr_notes")
            if st.form_submit_button("Save Manual Trade"):
                try:
                    entry_id = add_journal_entry(
                        paths.journal_db,
                        symbol=j_sym,
                        strategy=j_strat,
                        entry_date=j_entry_dt,
                        entry_price=j_entry_px,
                        quantity=int(j_qty),
                        stop_price=j_stop_px or None,
                        target_price=j_target_px or None,
                        exit_date=j_exit_dt,
                        exit_price=j_exit_px or None,
                        costs=j_costs,
                        outcome=j_outcome,
                        notes=j_notes,
                    )
                    st.success(f"Recorded manual trade #{entry_id} for {j_sym.strip().upper()}.")
                except ValueError as exc:
                    st.error(f"Invalid journal entry: {exc}")

        jr_df = list_journal_entries(paths.journal_db)
        if jr_df.empty:
            st.info("Trade journal has no recorded trades yet.")
        else:
            closed_pnl = pd.to_numeric(jr_df["realized_pnl"], errors="coerce").dropna()
            s1, s2, s3 = st.columns(3)
            s1.metric("Recorded Trades", len(jr_df))
            s2.metric("Closed Trades", len(closed_pnl))
            s3.metric("Realized Journal P&L", _fmt_inr(float(closed_pnl.sum()) if not closed_pnl.empty else 0.0))

            st.dataframe(jr_df, width="stretch", hide_index=True)
            with st.expander("Update / Close or Delete Existing Trade", expanded=False):
                sel_id = st.selectbox("Select Entry ID", options=jr_df["entry_id"].tolist(), key="jr_edit_id")
                u1, u2, u3, u4 = st.columns(4)
                u_exit_dt = u1.text_input("Exit Date (YYYY-MM-DD)", value=date.today().isoformat(), key="jr_u_exit_dt")
                u_exit_px = u2.text_input("Exit Price", key="jr_u_exit_px")
                u_costs = u3.text_input("Total Costs", value="0.0", key="jr_u_costs")
                u_outcome = u4.selectbox("Updated Outcome", options=list(VALID_OUTCOMES), index=1, key="jr_u_outcome")
                u_notes = st.text_input("Updated Notes", key="jr_u_notes")
                b1, b2 = st.columns(2)
                if b1.button("Update Trade Entry", key="jr_update_btn"):
                    try:
                        update_journal_entry(
                            paths.journal_db,
                            int(sel_id),
                            exit_date=u_exit_dt,
                            exit_price=u_exit_px or None,
                            costs=u_costs,
                            outcome=u_outcome,
                            notes=u_notes,
                        )
                        st.success(f"Updated trade #{sel_id}.")
                        st.rerun()
                    except ValueError as exc:
                        st.error(f"Update rejected: {exc}")
                if b2.button("Delete Trade Entry", key="jr_delete_btn"):
                    delete_journal_entry(paths.journal_db, int(sel_id))
                    st.rerun()

            st.download_button(
                "Export Trade Journal CSV",
                data=_csv_bytes(jr_df),
                file_name="trade_journal.csv",
                mime="text/csv",
                key="export_jr_csv",
            )


def render_data_status_page(paths: AppPaths) -> None:
    st.header("Data Status & Quality")
    run_live = st.button("Run Live OHLCV Quality Check (Read-Only)", key="run_live_dq_btn")
    status = get_data_status_report(paths, run_live_validation=run_live)

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Latest Trading Session", status["latest_trading_session"])
    c2.metric("Valid Price History Securities", status["valid_history_securities"])
    c3.metric("Insufficient-History Securities", status["insufficient_history_securities"])
    c4.metric("Missing Data Observations", status["missing_data_observations"])

    c5, c6, c7, c8 = st.columns(4)
    c5.metric("Invalid OHLCV Records", status["invalid_ohlcv_records"])
    c6.metric("Duplicate Records", status["duplicate_records"])
    c7.metric("Fundamental Fields Missing (Est.)", status["fundamental_fields_missing_estimate"])
    c8.metric("Last Validation Time", status["last_validation_time"])

    st.write(f"**Historical Price Data Source:** `{status['ohlcv_source']}`")
    st.write(
        f"**Official NSE Index Status:** `{status.get('nse_official_index_status', 'Unavailable')}` | "
        f"**Yahoo Fallback Index Present:** `{status.get('yahoo_fallback_index_present', False)}`"
    )
    st.write(
        f"**Fundamental Source:** `{status['fundamental_source']}` | "
        f"**Snapshot Date:** `{status['fundamental_snapshot_date']}` | "
        f"**Last Ingestion Time:** `{status['last_ingestion_time']}`"
    )

    cov_summary = status.get("coverage_summary") or {}
    cov_table = status.get("coverage_table")
    if cov_summary or (isinstance(cov_table, pd.DataFrame) and not cov_table.empty):
        with st.expander("Official NSE Per-Security Historical Coverage & Eligibility", expanded=True):
            if cov_summary:
                cs1, cs2, cs3, cs4, cs5 = st.columns(5)
                cs1.metric("Total NSE Securities", cov_summary.get("total_securities", 0))
                cs2.metric("Main Board (EQ)", cov_summary.get("main_board_count", 0))
                cs3.metric("SME (SM)", cov_summary.get("sme_count", 0))
                cs4.metric("Valid >=252 Sessions", cov_summary.get("securities_252_plus", 0))
                cs5.metric("Unresolved CA Blocks", cov_summary.get("unresolved_corporate_actions_count", 0))
                st.caption(
                    f"500+ sessions: {cov_summary.get('securities_500_plus', 0)} | "
                    f"Scanner eligible: {cov_summary.get('scanner_eligible_count', 0)} | "
                    f"Blocked: {cov_summary.get('blocked_by_data_quality_count', 0)} | "
                    f"Latest date: `{cov_summary.get('latest_available_date', '')}`"
                )
            if isinstance(cov_table, pd.DataFrame) and not cov_table.empty:
                cf1, cf2 = st.columns(2)
                cov_q = cf1.text_input("Filter Coverage by Symbol / ISIN", value="", key="cov_sym_filter")
                elig_opts = ["ALL", "ELIGIBLE_ONLY", "BLOCKED_ONLY"]
                elig_choice = cf2.selectbox("Scanner Eligibility", options=elig_opts, index=0, key="cov_elig_filter")
                cov_view = cov_table.copy()
                if cov_q.strip():
                    q_low = cov_q.strip().lower()
                    cov_view = cov_view.loc[
                        cov_view["symbol"].astype(str).str.lower().str.contains(q_low, na=False)
                        | cov_view["isin"].astype(str).str.lower().str.contains(q_low, na=False)
                    ]
                if elig_choice == "ELIGIBLE_ONLY":
                    cov_view = cov_view.loc[cov_view["scanner_eligible"].astype(str).str.lower().isin({"true", "1"})]
                elif elig_choice == "BLOCKED_ONLY":
                    cov_view = cov_view.loc[~cov_view["scanner_eligible"].astype(str).str.lower().isin({"true", "1"})]
                st.dataframe(cov_view, width="stretch", hide_index=True)
                st.download_button(
                    "Export Security Coverage CSV",
                    data=_csv_bytes(cov_view),
                    file_name="security_coverage_report.csv",
                    mime="text/csv",
                    key="export_cov_csv",
                )

    pb_summary = status.get("price_basis_summary") or {}
    pb_audit = status.get("price_basis_audit")
    if pb_summary or (isinstance(pb_audit, pd.DataFrame) and not pb_audit.empty):
        with st.expander("Price-Basis Consistency & Corporate-Action Audit", expanded=False):
            if pb_summary:
                st.write(f"Policy: `{pb_summary.get('policy', '')}` | Counts: `{pb_summary.get('counts', {})}`")
            if isinstance(pb_audit, pd.DataFrame) and not pb_audit.empty:
                st.dataframe(pb_audit, width="stretch", hide_index=True)
                st.download_button(
                    "Export Price-Basis Audit CSV",
                    data=_csv_bytes(pb_audit),
                    file_name="price_basis_audit.csv",
                    mime="text/csv",
                    key="export_pb_audit_csv",
                )

    warnings_df = status["per_company_warnings"]
    st.subheader("Per-Company Data Quality Warnings")
    if warnings_df.empty:
        st.info("No data-quality warning records found.")
    else:
        wc1, wc2 = st.columns(2)
        sym_q = wc1.text_input("Filter Warning by Symbol", value="", key="dq_sym_filter")
        sev_opts = sorted(warnings_df["severity"].dropna().astype(str).unique()) if "severity" in warnings_df.columns else []
        sev_q = wc2.multiselect("Severity", options=sev_opts, default=sev_opts, key="dq_sev_filter")
        filtered_w = warnings_df.copy()
        if sym_q.strip() and "symbol" in filtered_w.columns:
            filtered_w = filtered_w.loc[
                filtered_w["symbol"].astype(str).str.lower().str.contains(sym_q.strip().lower(), na=False)
            ]
        if sev_q and "severity" in filtered_w.columns:
            filtered_w = filtered_w.loc[filtered_w["severity"].isin(sev_q)]
        st.dataframe(filtered_w, width="stretch", hide_index=True)
        st.download_button(
            "Export Data Warnings CSV",
            data=_csv_bytes(filtered_w),
            file_name="data_quality_warnings.csv",
            mime="text/csv",
            key="export_dq_csv",
        )

    if not status["ingestion_runs"].empty:
        st.subheader("Recent SQLite Ingestion Runs")
        st.dataframe(status["ingestion_runs"], width="stretch", hide_index=True)


def main() -> None:
    st.set_page_config(
        page_title="NSE Swing Trading Platform V1.0",
        layout="wide",
    )
    base_paths = default_paths()
    page, active_paths = _render_sidebar(base_paths)

    if page == "Dashboard":
        render_dashboard_page(active_paths)
    elif page == "Fundamental Universe":
        render_fundamental_universe_page(active_paths)
    elif page == "Swing Scanner":
        render_swing_scanner_page(active_paths)
    elif page == "Stock Analysis":
        render_stock_analysis_page(active_paths)
    elif page == "Trade Planner":
        render_trade_planner_page(active_paths)
    elif page == "Backtesting":
        render_backtesting_page(active_paths)
    elif page == "Watchlist and Journal":
        render_watchlist_journal_page(active_paths)
    elif page == "Data Status":
        render_data_status_page(active_paths)


if __name__ == "__main__":
    main()
