"""Phase 5 tests for the Streamlit dashboard, service layer, and journal persistence."""
from __future__ import annotations

import ast
import csv
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

import numpy as np
import pandas as pd
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
NSE_DIR = ROOT / "nse-trader"
if str(NSE_DIR) not in sys.path:
    sys.path.insert(0, str(NSE_DIR))

from app.journal import (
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
    get_dashboard_overview,
    get_data_status_report,
    import_screener_csv_to_db,
    load_fundamental_universe,
    load_simulated_historical_fills,
    load_stock_analysis,
    run_on_demand_backtest,
    scan_results_to_dataframe,
)
from backtest.config import BacktestConfig
from backtest.costs import transaction_costs
from free_data_pipeline.registry import Registry
from fundamentals import generate_fundamental_snapshots
from trade_planning import TradePlanConfig, calculate_position_size, calculate_trade_plan


def _synthetic_history(n: int = 265, *, breakout: bool = False) -> pd.DataFrame:
    dates = pd.bdate_range("2024-01-01", periods=n)
    close = np.linspace(100.0, 180.0, n)
    if breakout:
        close[-2] = close[-3] * 1.01
        close[-1] = close[-2] * 1.08
    volume = np.full(n, 200_000.0)
    if breakout:
        volume[-1] = 500_000.0
    high = close + 1.5
    low = close - 1.5
    open_ = close - 0.3
    return pd.DataFrame({
        "Date": dates.strftime("%Y-%m-%d"),
        "Open": open_,
        "High": high,
        "Low": low,
        "Close": close,
        "Volume": volume,
        "valid_price_observation": True,
        "valid_session_count": np.arange(1, n + 1),
    })


def _make_temp_workspace(base: Path) -> AppPaths:
    data_dir = base / "data"
    processed = data_dir / "processed"
    history = data_dir / "history"
    reports = base / "reports"
    processed.mkdir(parents=True, exist_ok=True)
    history.mkdir(parents=True, exist_ok=True)
    reports.mkdir(parents=True, exist_ok=True)

    universe = data_dir / "nifty500_universe.csv"
    with universe.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=["Company Name", "Industry", "Symbol", "Series", "ISIN Code", "Yahoo Symbol"],
        )
        writer.writeheader()
        writer.writerow({
            "Company Name": "Alpha Industries Ltd.",
            "Industry": "Capital Goods",
            "Symbol": "ALPHA",
            "Series": "EQ",
            "ISIN Code": "INE000A01001",
            "Yahoo Symbol": "ALPHA.NS",
        })
        writer.writerow({
            "Company Name": "Beta Bank Ltd.",
            "Industry": "Financial Services",
            "Symbol": "BETABANK",
            "Series": "EQ",
            "ISIN Code": "INE000B01002",
            "Yahoo Symbol": "BETABANK.NS",
        })
        writer.writerow({
            "Company Name": "Broken Corp Ltd.",
            "Industry": "Chemicals",
            "Symbol": "BROKEN",
            "Series": "EQ",
            "ISIN Code": "INE000C01003",
            "Yahoo Symbol": "BROKEN.NS",
        })

    nifty = _synthetic_history(265, breakout=False)
    nifty.to_csv(processed / "NIFTY50.csv", index=False)
    nifty.to_csv(history / "NIFTY50.csv", index=False)
    pd.DataFrame({"Date": nifty["Date"]}).to_csv(
        processed / "nse_trading_calendar.csv", index=False
    )

    alpha = _synthetic_history(265, breakout=True)
    alpha.to_csv(processed / "ALPHA.NS.csv", index=False)
    alpha.to_csv(history / "ALPHA.NS.csv", index=False)

    beta = _synthetic_history(100, breakout=False)  # Insufficient history (<252)
    beta.to_csv(processed / "BETABANK.NS.csv", index=False)
    beta.to_csv(history / "BETABANK.NS.csv", index=False)

    (processed / "BROKEN.NS.csv").write_text("Date,Close\nbad_date,NaN\n", encoding="utf-8")

    return default_paths(
        nse_dir=base,
        fundamental_db=data_dir / "free_nse" / "nse_pipeline.sqlite3",
        journal_db=data_dir / "free_nse" / "nse_pipeline.sqlite3",
        processed_dir=processed,
        history_dir=history,
        universe_file=universe,
        reports_dir=reports,
        scanner_cache_path=data_dir / "free_nse" / "last_swing_scan.json",
    )


class Phase5DashboardTests(unittest.TestCase):
    def test_dashboard_startup_and_navigation_with_empty_db(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = _make_temp_workspace(Path(tmp))
            env_backup = {k: os.environ.get(k) for k in (
                "NSE_TRADER_DIR",
                "NSE_TRADER_DATA_DIR",
                "NSE_TRADER_FUNDAMENTAL_DB",
                "NSE_TRADER_JOURNAL_DB",
                "NSE_TRADER_PROCESSED_DIR",
                "NSE_TRADER_HISTORY_DIR",
                "NSE_TRADER_UNIVERSE_FILE",
                "NSE_TRADER_REPORTS_DIR",
                "NSE_TRADER_SCANNER_CACHE",
            )}
            os.environ["NSE_TRADER_DIR"] = str(paths.nse_dir)
            os.environ["NSE_TRADER_DATA_DIR"] = str(paths.data_dir)
            os.environ["NSE_TRADER_FUNDAMENTAL_DB"] = str(paths.fundamental_db)
            os.environ["NSE_TRADER_JOURNAL_DB"] = str(paths.journal_db)
            os.environ["NSE_TRADER_PROCESSED_DIR"] = str(paths.processed_dir)
            os.environ["NSE_TRADER_HISTORY_DIR"] = str(paths.history_dir)
            os.environ["NSE_TRADER_UNIVERSE_FILE"] = str(paths.universe_file)
            os.environ["NSE_TRADER_REPORTS_DIR"] = str(paths.reports_dir)
            os.environ["NSE_TRADER_SCANNER_CACHE"] = str(paths.scanner_cache_path)
            try:
                at = AppTest.from_file(str(NSE_DIR / "app" / "dashboard.py"), default_timeout=20)
                at.run()
                self.assertFalse(at.exception)
                self.assertTrue(any("Dashboard Overview" in h.value for h in at.header))

                for page_name in (
                    "Fundamental Universe",
                    "Swing Scanner",
                    "Stock Analysis",
                    "Trade Planner",
                    "Backtesting",
                    "Watchlist and Journal",
                    "Data Status",
                ):
                    at.sidebar.radio[0].set_value(page_name).run()
                    self.assertFalse(at.exception, f"Page {page_name} raised exception: {at.exception}")
            finally:
                for k, v in env_backup.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

    def test_data_loading_and_empty_fundamental_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = _make_temp_workspace(Path(tmp))
            overview = get_dashboard_overview(paths)
            self.assertEqual(overview["total_securities"], 3)
            self.assertEqual(overview["valid_historical_count"], 1)
            self.assertEqual(overview["fundamental_qualified_count"], 0)
            self.assertEqual(overview["fundamental_review_count"], 0)
            self.assertEqual(overview["latest_nse_date"], "2025-01-03")

            fund = load_fundamental_universe(paths)
            self.assertTrue(fund["records"].empty)
            self.assertFalse(fund["database_supports_500"])
            self.assertEqual(fund["counts"], {"QUALIFIED": 0, "REVIEW": 0, "DISQUALIFIED": 0})

    def test_fundamental_universe_with_real_records_and_screener_import(self):
        phase21_db = NSE_DIR / "data" / "fundamental_validation" / "phase21.sqlite3"
        if phase21_db.is_file():
            real_paths = default_paths(fundamental_db=phase21_db)
            real_fund = load_fundamental_universe(real_paths)
            self.assertGreaterEqual(len(real_fund["records"]), 1)
            self.assertFalse(real_fund["database_supports_500"])
            self.assertIn("BANK", set(real_fund["records"]["financial_category"]))

        with tempfile.TemporaryDirectory() as tmp:
            paths = _make_temp_workspace(Path(tmp))
            csv_path = Path(tmp) / "screener.csv"
            with csv_path.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(
                    fh,
                    fieldnames=["NSE Code", "ISIN", "ROE", "Debt / Equity", "P/E", "Custom Note"],
                )
                writer.writeheader()
                writer.writerow({
                    "NSE Code": "ALPHA",
                    "ISIN": "INE000A01001",
                    "ROE": "18.5%",
                    "Debt / Equity": "0.4",
                    "P/E": "21.0",
                    "Custom Note": "extra",
                })
                writer.writerow({
                    "NSE Code": "UNKNOWNCO",
                    "ISIN": "",
                    "ROE": "bad_value",
                    "Debt / Equity": "0.2",
                    "P/E": "15.0",
                    "Custom Note": "extra",
                })
            report = import_screener_csv_to_db(
                csv_path,
                filename="screener.csv",
                db_path=paths.fundamental_db,
                universe_file=paths.universe_file,
            )
            self.assertEqual(report["imported_rows"], 2)
            self.assertEqual(len(report["unmapped_companies"]), 1)
            self.assertEqual(report["unmapped_companies"][0]["symbol"], "UNKNOWNCO")
            self.assertEqual(len(report["observation_errors"]), 1)
            self.assertIn("Custom Note", report["unmapped_columns"])

            loaded = load_fundamental_universe(paths)
            self.assertFalse(loaded["records"].empty)
            alpha_row = loaded["records"].loc[loaded["records"]["symbol"] == "ALPHA"].iloc[0]
            self.assertAlmostEqual(float(alpha_row["roe"]), 18.5)
            self.assertTrue(pd.isna(alpha_row["gnpa"]))  # Unavailable stays NaN

    def test_swing_scanner_execution_isolation_and_csv_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = _make_temp_workspace(Path(tmp))
            tech_report = execute_swing_scan(
                paths,
                scan_mode="technical-development",
                cutoff="2025-01-03",
                save_cache=True,
            )
            self.assertEqual(tech_report["symbols_evaluated"], 3)
            self.assertGreaterEqual(tech_report["symbols_blocked"], 2)
            df = scan_results_to_dataframe(tech_report["all_results"])
            blocked_rows = df.loc[df["data_quality_status"] != "VALID"]
            self.assertFalse(blocked_rows["breakout_match"].any())
            self.assertFalse(blocked_rows["pullback_match"].any())

            csv_text = df.to_csv(index=False)
            self.assertIn("ALPHA.NS", csv_text)
            self.assertIn("data_quality_status", csv_text)

            # Fundamental-qualified mode rejects non-QUALIFIED ALPHA.NS
            qual_report = execute_swing_scan(
                paths,
                scan_mode="fundamental-qualified",
                cutoff="2025-01-03",
                save_cache=False,
            )
            self.assertEqual(qual_report["breakout_matches"], 0)
            self.assertEqual(qual_report["pullback_matches"], 0)

            with self.assertRaises(ValueError):
                execute_swing_scan(paths, scan_mode="invalid-mode")
            with self.assertRaises(ValueError):
                execute_swing_scan(paths, cutoff="2099-01-01")

    def test_trade_planner_integration_matches_engine(self):
        plan_out = build_manual_trade_plan(
            symbol="ALPHA.NS",
            strategy="MOMENTUM_BREAKOUT",
            entry_reference=200.0,
            atr=5.0,
            stop_method="ATR",
            atr_multiplier=2.0,
            reward_risk_multiple=2.0,
            capital=500_000.0,
            cash=500_000.0,
            risk_per_trade=0.01,
        )
        direct_plan = calculate_trade_plan(
            symbol="ALPHA.NS",
            strategy="MOMENTUM_BREAKOUT",
            entry_reference=200.0,
            atr=5.0,
            config=TradePlanConfig(stop_method="ATR", atr_multiplier=2.0, reward_risk_multiple=2.0),
        )
        direct_sized = calculate_position_size(
            direct_plan,
            capital=500_000.0,
            risk_per_trade=0.01,
            cash=500_000.0,
            backtest_config=BacktestConfig(starting_capital=500_000.0, risk_per_trade=0.01),
        )
        expected_buy_cost = transaction_costs("buy", direct_sized.quantity, 200.0, BacktestConfig().cost)
        self.assertEqual(plan_out["recommended_quantity"], direct_sized.quantity)
        self.assertAlmostEqual(plan_out["stop_loss"], direct_sized.stop_price)
        self.assertAlmostEqual(plan_out["target_price"], direct_sized.target_price)
        self.assertAlmostEqual(plan_out["estimated_buy_costs"], expected_buy_cost["total"])

        rejected = build_manual_trade_plan(
            symbol="ALPHA.NS",
            strategy="EMA20_PULLBACK",
            entry_reference=100.0,
            atr=5.0,
            stop_method="EMA20",
            atr_multiplier=1.5,
            reward_risk_multiple=2.0,
            capital=100_000.0,
            cash=100_000.0,
            risk_per_trade=0.01,
            ema20=105.0,
        )
        self.assertFalse(rejected["is_valid"])
        self.assertIn("INVALID_STOP_LOSS", rejected["rejection_reasons"])

        with self.assertRaises(ValueError):
            build_manual_trade_plan(
                symbol="ALPHA.NS",
                strategy="MOMENTUM_BREAKOUT",
                entry_reference=-10.0,
                atr=5.0,
                stop_method="ATR",
                atr_multiplier=2.0,
                reward_risk_multiple=2.0,
                capital=100_000.0,
                cash=100_000.0,
                risk_per_trade=0.01,
            )

    def test_backtest_integration_and_modes_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = _make_temp_workspace(Path(tmp))
            tech_bt = run_on_demand_backtest(
                paths,
                strategy="BREAKOUT",
                mode="technical-development",
                start_date="2024-01-01",
                end_date="2025-01-06",
                stop_method="ATR",
                atr_multiplier=2.0,
                reward_risk_multiple=2.0,
                starting_capital=500_000.0,
            )
            self.assertEqual(tech_bt["summary"]["mode"], "technical-development")
            self.assertFalse(tech_bt["equity"].empty)
            self.assertIn("total_trades", tech_bt["summary"])
            self.assertIn("average_r_multiple", tech_bt["summary"])
            self.assertIn("expectancy", tech_bt["summary"])

            qual_bt = run_on_demand_backtest(
                paths,
                strategy="BREAKOUT",
                mode="fundamental-qualified",
                start_date="2024-01-01",
                end_date="2025-01-06",
                stop_method="ATR",
                atr_multiplier=2.0,
                reward_risk_multiple=2.0,
                starting_capital=500_000.0,
            )
            self.assertEqual(qual_bt["summary"]["mode"], "fundamental-qualified")
            self.assertEqual(qual_bt["summary"]["qualified_universe_count"], 0)
            self.assertEqual(qual_bt["summary"]["total_trades"], 0)

            with self.assertRaises(ValueError):
                run_on_demand_backtest(
                    paths,
                    strategy="BREAKOUT",
                    mode="technical-development",
                    start_date="2025-01-03",
                    end_date="2024-01-01",
                )

    def test_dashboard_ui_interactive_scan_and_populated_fundamentals(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = _make_temp_workspace(Path(tmp))
            csv_path = Path(tmp) / "screener.csv"
            with csv_path.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(fh, fieldnames=["NSE Code", "ISIN", "ROE", "Debt / Equity", "P/E"])
                writer.writeheader()
                writer.writerow({
                    "NSE Code": "ALPHA",
                    "ISIN": "INE000A01001",
                    "ROE": "18.5%",
                    "Debt / Equity": "0.4",
                    "P/E": "21.0",
                })
            import_screener_csv_to_db(
                csv_path,
                filename="screener.csv",
                db_path=paths.fundamental_db,
                universe_file=paths.universe_file,
            )

            env_backup = {k: os.environ.get(k) for k in (
                "NSE_TRADER_DIR",
                "NSE_TRADER_DATA_DIR",
                "NSE_TRADER_FUNDAMENTAL_DB",
                "NSE_TRADER_JOURNAL_DB",
                "NSE_TRADER_PROCESSED_DIR",
                "NSE_TRADER_HISTORY_DIR",
                "NSE_TRADER_UNIVERSE_FILE",
                "NSE_TRADER_REPORTS_DIR",
                "NSE_TRADER_SCANNER_CACHE",
            )}
            os.environ["NSE_TRADER_DIR"] = str(paths.nse_dir)
            os.environ["NSE_TRADER_DATA_DIR"] = str(paths.data_dir)
            os.environ["NSE_TRADER_FUNDAMENTAL_DB"] = str(paths.fundamental_db)
            os.environ["NSE_TRADER_JOURNAL_DB"] = str(paths.journal_db)
            os.environ["NSE_TRADER_PROCESSED_DIR"] = str(paths.processed_dir)
            os.environ["NSE_TRADER_HISTORY_DIR"] = str(paths.history_dir)
            os.environ["NSE_TRADER_UNIVERSE_FILE"] = str(paths.universe_file)
            os.environ["NSE_TRADER_REPORTS_DIR"] = str(paths.reports_dir)
            os.environ["NSE_TRADER_SCANNER_CACHE"] = str(paths.scanner_cache_path)
            try:
                at = AppTest.from_file(str(NSE_DIR / "app" / "dashboard.py"), default_timeout=20)
                at.run()
                self.assertFalse(at.exception)

                # Fundamental Universe page with real DB rows
                at.sidebar.radio[0].set_value("Fundamental Universe").run()
                self.assertFalse(at.exception)
                self.assertGreater(len(at.dataframe), 0)

                # Run Swing Scanner interactively
                at.sidebar.radio[0].set_value("Swing Scanner").run()
                self.assertFalse(at.exception)
                run_btn = next(b for b in at.button if b.key == "run_swing_scan_btn")
                run_btn.click().run()
                self.assertFalse(at.exception)
                self.assertTrue(paths.scanner_cache_path.is_file())
            finally:
                for k, v in env_backup.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

    def test_watchlist_and_journal_persistence_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "journal.sqlite3"
            add_or_update_watchlist(
                db_path,
                symbol="ALPHA.NS",
                isin="INE000A01001",
                company_name="Alpha Ltd",
                strategy="MOMENTUM_BREAKOUT",
                planned_entry=180.0,
                planned_stop=170.0,
                planned_target=200.0,
                notes="Watch breakout",
            )
            wl = list_watchlist(db_path)
            self.assertEqual(len(wl), 1)
            self.assertEqual(wl.iloc[0]["symbol"], "ALPHA.NS")

            with self.assertRaises(ValueError):
                add_or_update_watchlist(
                    db_path,
                    symbol="ALPHA.NS",
                    planned_entry=180.0,
                    planned_stop=190.0,
                )

            self.assertTrue(remove_watchlist_item(db_path, "ALPHA.NS"))
            self.assertTrue(list_watchlist(db_path).empty)

            entry_id = add_journal_entry(
                db_path,
                symbol="ALPHA.NS",
                strategy="MOMENTUM_BREAKOUT",
                entry_date="2025-01-02",
                entry_price=180.0,
                quantity=10,
                stop_price=170.0,
                target_price=200.0,
                notes="Initial fill",
            )
            jr = list_journal_entries(db_path)
            self.assertEqual(len(jr), 1)
            self.assertEqual(jr.iloc[0]["outcome"], "OPEN")

            self.assertTrue(
                update_journal_entry(
                    db_path,
                    entry_id,
                    exit_date="2025-01-06",
                    exit_price=200.0,
                    costs=25.0,
                    outcome="WIN",
                    notes="Hit target",
                )
            )
            jr_updated = list_journal_entries(db_path)
            self.assertAlmostEqual(float(jr_updated.iloc[0]["realized_pnl"]), 175.0)

            with self.assertRaises(ValueError):
                add_journal_entry(
                    db_path,
                    symbol="ALPHA.NS",
                    strategy="MOMENTUM_BREAKOUT",
                    entry_date="not-a-date",
                    entry_price=180.0,
                    quantity=10,
                )

            self.assertTrue(delete_journal_entry(db_path, entry_id))
            self.assertTrue(list_journal_entries(db_path).empty)

    def test_missing_data_handling_in_stock_analysis_and_data_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = _make_temp_workspace(Path(tmp))
            missing = load_stock_analysis(paths, "NONEXISTENT.NS")
            self.assertTrue(missing["indicators"].empty)
            self.assertIn("not found", missing["price_error"])

            alpha = load_stock_analysis(paths, "ALPHA.NS")
            self.assertFalse(alpha["indicators"].empty)
            self.assertEqual(alpha["latest_trading_date"], "2025-01-03")

            dq = get_data_status_report(paths, run_live_validation=True)
            self.assertEqual(dq["latest_trading_session"], "2025-01-03")
            self.assertGreaterEqual(dq["valid_history_securities"], 1)
            self.assertFalse(dq["per_company_warnings"].empty)

            fills = load_simulated_historical_fills(paths)
            self.assertTrue(fills.empty)

    def test_no_duplicate_trading_calculations_in_ui_layer(self):
        app_dir = NSE_DIR / "app"
        forbidden_calls = {"ewm", "pct_change", "rolling", "simulate_portfolio"}
        # charts.py and services.py may read columns or call engine functions,
        # while dashboard.py / charts.py must not recompute indicators or portfolio math.
        for filename in ("dashboard.py", "charts.py"):
            source = (app_dir / filename).read_text(encoding="utf-8")
            tree = ast.parse(source)
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute):
                    self.assertNotIn(
                        node.attr,
                        forbidden_calls,
                        f"Unexpected calculation attribute {node.attr} in {filename}",
                    )
                if isinstance(node, ast.ImportFrom) and node.module:
                    if filename == "dashboard.py":
                        self.assertNotIn("indicators", node.module)

    def test_trade_planner_symbol_switch_refreshes_and_preserves_manual_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            nse_dir = base / "nse-trader"
            data_dir = nse_dir / "data"
            hist_dir = data_dir / "history"
            proc_dir = data_dir / "processed"
            reports_dir = nse_dir / "reports"
            for d in (hist_dir, proc_dir, reports_dir):
                d.mkdir(parents=True, exist_ok=True)

            dates = pd.bdate_range("2025-12-01", periods=265)
            cal_df = pd.DataFrame({"Date": dates.strftime("%Y-%m-%d")})
            cal_df.to_csv(proc_dir / "nse_trading_calendar.csv", index=False)

            def _write_proc(name: str, closes: np.ndarray, spread: float = 2.0) -> None:
                pd.DataFrame({
                    "Date": dates.strftime("%Y-%m-%d"),
                    "Open": closes - spread * 0.3,
                    "High": closes + spread,
                    "Low": closes - spread,
                    "Close": closes,
                    "Volume": 300_000,
                    "valid_price_observation": True,
                    "valid_session_count": np.arange(1, len(dates) + 1),
                    "price_adjustment_status": "NSE_OFFICIAL_UNADJUSTED_NO_SPLIT_BONUS",
                }).to_csv(proc_dir / f"{name}.csv", index=False)

            _write_proc("NIFTY50", np.linspace(23000.0, 25921.8, len(dates)), spread=100.0)
            _write_proc("20MICRONS.NS", np.linspace(130.0, 172.71, len(dates)), spread=3.0)
            _write_proc("SALSTEEL.NS", np.linspace(55.0, 91.09, len(dates)), spread=2.5)
            _write_proc("GAMMA.NS", np.linspace(400.0, 515.40, len(dates)), spread=6.0)

            uni_file = data_dir / "nifty500_universe.csv"
            pd.DataFrame([
                {"Company Name": "20 Microns Ltd", "Symbol": "20MICRONS", "Yahoo Symbol": "20MICRONS.NS", "ISIN Code": "INE144J01027", "Industry": "Chemicals", "Series": "EQ"},
                {"Company Name": "SAL Steel Ltd", "Symbol": "SALSTEEL", "Yahoo Symbol": "SALSTEEL.NS", "ISIN Code": "INE658G01014", "Industry": "Metals", "Series": "EQ"},
                {"Company Name": "Gamma Corp", "Symbol": "GAMMA", "Yahoo Symbol": "GAMMA.NS", "ISIN Code": "INE003A01003", "Industry": "IT", "Series": "EQ"},
                {"Company Name": "No Data Corp", "Symbol": "NODATA", "Yahoo Symbol": "NODATA.NS", "ISIN Code": "INE004A01004", "Industry": "IT", "Series": "BE"},
            ]).to_csv(uni_file, index=False)

            paths = default_paths(
                nse_dir=nse_dir,
                fundamental_db=data_dir / "free_nse" / "nse_pipeline.sqlite3",
                journal_db=data_dir / "free_nse" / "nse_pipeline.sqlite3",
                processed_dir=proc_dir,
                history_dir=hist_dir,
                universe_file=uni_file,
                reports_dir=reports_dir,
                scanner_cache_path=data_dir / "free_nse" / "last_swing_scan.json",
            )

            def _expected_defaults(sym: str) -> tuple[float, float, float, float, float]:
                ind = load_stock_analysis(paths, sym)["indicators"]
                last = ind.iloc[-1]
                return (
                    round(float(last["Close"]), 2),
                    max(0.01, round(float(last["ATR14"]), 2)),
                    max(0.01, round(float(ind["Low"].tail(5).min()), 2)),
                    max(0.01, round(float(last["EMA20"]), 2)),
                    max(0.01, round(float(last["PRIOR_20_SESSION_HIGH"]), 2)),
                )

            exp_20 = _expected_defaults("20MICRONS.NS")
            exp_sal = _expected_defaults("SALSTEEL.NS")
            exp_gam = _expected_defaults("GAMMA.NS")

            env_backup = {k: os.environ.get(k) for k in (
                "NSE_TRADER_DIR", "NSE_TRADER_DATA_DIR", "NSE_TRADER_FUNDAMENTAL_DB",
                "NSE_TRADER_JOURNAL_DB", "NSE_TRADER_PROCESSED_DIR", "NSE_TRADER_HISTORY_DIR",
                "NSE_TRADER_UNIVERSE_FILE", "NSE_TRADER_REPORTS_DIR", "NSE_TRADER_SCANNER_CACHE",
            )}
            os.environ["NSE_TRADER_DIR"] = str(nse_dir)
            os.environ["NSE_TRADER_DATA_DIR"] = str(data_dir)
            os.environ["NSE_TRADER_FUNDAMENTAL_DB"] = str(paths.fundamental_db)
            os.environ["NSE_TRADER_JOURNAL_DB"] = str(paths.journal_db)
            os.environ["NSE_TRADER_PROCESSED_DIR"] = str(proc_dir)
            os.environ["NSE_TRADER_HISTORY_DIR"] = str(hist_dir)
            os.environ["NSE_TRADER_UNIVERSE_FILE"] = str(uni_file)
            os.environ["NSE_TRADER_REPORTS_DIR"] = str(reports_dir)
            os.environ["NSE_TRADER_SCANNER_CACHE"] = str(paths.scanner_cache_path)

            try:
                at = AppTest.from_file(str(NSE_DIR / "app" / "dashboard.py"), default_timeout=25)
                at.run()
                self.assertFalse(at.exception)

                nav = next(r for r in at.sidebar.radio if r.label == "Navigation")
                nav.set_value("Trade Planner")
                at.run()
                self.assertFalse(at.exception)

                def _read_inputs() -> tuple[float, float, float, float, float]:
                    return (
                        float(at.number_input(key="tp_entry").value),
                        float(at.number_input(key="tp_atr").value),
                        float(at.number_input(key="tp_swing_low").value),
                        float(at.number_input(key="tp_ema20").value),
                        float(at.number_input(key="tp_breakout_lvl").value),
                    )

                # Test A: Initial selection (20MICRONS.NS)
                self.assertEqual(at.selectbox(key="tp_symbol").value, "20MICRONS.NS")
                self.assertEqual(at.session_state["tp_prev_symbol"], "20MICRONS.NS")
                self.assertEqual(_read_inputs(), exp_20)

                # Test B: Change company to SALSTEEL.NS -> all 5 inputs refresh immediately
                at.selectbox(key="tp_symbol").set_value("SALSTEEL.NS")
                at.run()
                self.assertFalse(at.exception)
                self.assertEqual(at.session_state["tp_prev_symbol"], "SALSTEEL.NS")
                self.assertEqual(_read_inputs(), exp_sal)
                self.assertEqual(at.number_input(key="tp_entry").value, 91.09)
                self.assertNotIn(exp_20[0], _read_inputs())

                # Test C: Preserve manual edit across another parameter change on same company
                manual_entry = 95.50
                at.number_input(key="tp_entry").set_value(manual_entry)
                at.run()
                at.selectbox(key="tp_rr").set_value(2.5)
                at.run()
                self.assertFalse(at.exception)
                self.assertEqual(float(at.number_input(key="tp_entry").value), manual_entry)
                self.assertEqual(at.session_state["tp_prev_symbol"], "SALSTEEL.NS")

                # Test D: Switch company again to GAMMA.NS -> all 5 fields refresh
                at.selectbox(key="tp_symbol").set_value("GAMMA.NS")
                at.run()
                self.assertFalse(at.exception)
                self.assertEqual(at.session_state["tp_prev_symbol"], "GAMMA.NS")
                self.assertEqual(_read_inputs(), exp_gam)
                self.assertNotIn(manual_entry, _read_inputs())
                self.assertNotIn(exp_sal[0], _read_inputs())

                # Test E: Missing-indicator company never inherits previous company's values
                at.selectbox(key="tp_symbol").set_value("NODATA.NS")
                at.run()
                self.assertFalse(at.exception)
                self.assertGreater(len(at.warning), 0)
                nodata_inputs = _read_inputs()
                self.assertEqual(nodata_inputs, (100.0, 5.0, 92.0, 95.0, 96.0))
                self.assertNotIn(exp_gam[0], nodata_inputs)
                self.assertNotIn(exp_sal[0], nodata_inputs)
            finally:
                for k, v in env_backup.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
