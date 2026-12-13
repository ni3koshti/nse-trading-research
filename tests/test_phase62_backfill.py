"""Phase 6.2 tests for official NSE historical backfill, corporate actions, ISIN mapping, and scanner isolation."""
from __future__ import annotations

import csv
from datetime import date, timedelta
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

import numpy as np
import pandas as pd
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
NSE_DIR = ROOT / "nse-trader"
if str(NSE_DIR) not in sys.path:
    sys.path.insert(0, str(NSE_DIR))

from app.services import AppPaths, default_paths, execute_swing_scan, get_data_status_report
from automation.backfill import (
    BASIS_BLOCKED_CA,
    BASIS_NO_CA,
    BASIS_SPLIT_BONUS,
    ingest_udiff_compat_bhavcopy,
    legacy_cm_bhavcopy_url,
    load_legacy_cm_bhavcopy,
    parse_nse_corporate_action,
    run_official_nse_backfill,
)
from automation.daily_job import (
    NSE_INDEX_BASIS,
    NSE_UNADJUSTED_BASIS,
    _resolve_scan_target,
    import_official_nifty_index,
)
from free_data_pipeline.pipeline import sha256_file
from paper_trading.ingest import DataValidationError


def _make_legacy_zip(session_iso: str, rows: list[dict[str, str]]) -> bytes:
    dt_str = date.fromisoformat(session_iso).strftime("%d-%b-%Y").upper()
    buf = io.StringIO()
    cols = [
        "SYMBOL", "SERIES", "OPEN", "HIGH", "LOW", "CLOSE", "LAST",
        "PREVCLOSE", "TOTTRDQTY", "TOTTRDVAL", "TIMESTAMP", "TOTALTRADES", "ISIN",
    ]
    writer = csv.DictWriter(buf, fieldnames=cols)
    writer.writeheader()
    for r in rows:
        writer.writerow({
            "SYMBOL": r["SYMBOL"],
            "SERIES": r["SERIES"],
            "OPEN": r["OPEN"],
            "HIGH": r["HIGH"],
            "LOW": r["LOW"],
            "CLOSE": r["CLOSE"],
            "LAST": r["CLOSE"],
            "PREVCLOSE": r["OPEN"],
            "TOTTRDQTY": r.get("TOTTRDQTY", "10000"),
            "TOTTRDVAL": "1000000",
            "TIMESTAMP": dt_str,
            "TOTALTRADES": "100",
            "ISIN": r["ISIN"],
        })
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"cm{date.fromisoformat(session_iso).strftime('%d%b%Y').upper()}bhav.csv", buf.getvalue())
    return zbuf.getvalue()


def _make_udiff_zip(session_iso: str, rows: list[dict[str, str]]) -> bytes:
    buf = io.StringIO()
    cols = [
        "TradDt", "BizDt", "Sgmt", "Src", "FinInstrmTp", "FinInstrmId", "ISIN",
        "TckrSymb", "SctySrs", "XpryDt", "FininstrmActlXpryDt", "StrkPric", "OptnTp",
        "FinInstrmNm", "OpnPric", "HghPric", "LwPric", "ClsPric", "LastPric",
        "PrvsClsgPric", "UndrlygPric", "SttlmPric", "OpnIntrst", "ChngInOpnIntrst",
        "TtlTradgVol", "TtlTrfVal", "TtlNbOfTxsExctd", "SsnId", "NewBrdLotQty",
        "Rmks", "Rsvd1", "Rsvd2", "Rsvd3", "Rsvd4",
    ]
    writer = csv.DictWriter(buf, fieldnames=cols)
    writer.writeheader()
    for idx, r in enumerate(rows, start=1):
        row = {c: "" for c in cols}
        row.update({
            "TradDt": session_iso,
            "BizDt": session_iso,
            "Sgmt": "CM",
            "Src": "NSE",
            "FinInstrmTp": "STK",
            "FinInstrmId": str(idx),
            "ISIN": r["ISIN"],
            "TckrSymb": r["SYMBOL"],
            "SctySrs": r["SERIES"],
            "FinInstrmNm": r["SYMBOL"],
            "OpnPric": r["OPEN"],
            "HghPric": r["HIGH"],
            "LwPric": r["LOW"],
            "ClsPric": r["CLOSE"],
            "LastPric": r["CLOSE"],
            "PrvsClsgPric": r["OPEN"],
            "SttlmPric": r["CLOSE"],
            "TtlTradgVol": r.get("TOTTRDQTY", "10000"),
            "TtlTrfVal": "1000000",
            "TtlNbOfTxsExctd": "100",
            "SsnId": "F1",
            "NewBrdLotQty": "1",
        })
        writer.writerow(row)
    zbuf = io.BytesIO()
    ymd = session_iso.replace("-", "")
    with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"BhavCopy_NSE_CM_0_0_0_{ymd}_F_0000.csv", buf.getvalue())
    return zbuf.getvalue()


def _make_index_csv(session_iso: str, *, close: float = 25921.8, volume: str = "295644523") -> bytes:
    dt_str = date.fromisoformat(session_iso).strftime("%d-%m-%Y")
    return (
        "Index Name,Index Date,Open Index Value,High Index Value,Low Index Value,Closing Index Value,Points Change,Change(%),Volume,Turnover (Rs. Cr.),P/E,P/B,Div Yield\n"
        f"Nifty 50,{dt_str},{close - 50:.2f},{close + 20:.2f},{close - 80:.2f},{close:.2f},100.0,0.4,{volume},25000,21.1,3.2,1.3\n"
    ).encode("utf-8")


class _FakeResp:
    def __init__(self, status_code: int, content: bytes = b"", json_data=None):
        self.status_code = status_code
        self.ok = 200 <= status_code < 300
        self.content = content
        self._json = json_data

    def json(self):
        return self._json


class _RoutingSession:
    def __init__(self, router):
        self.router = router
        self.calls: list[str] = []

    def get(self, url, **kwargs):
        self.calls.append(url)
        return self.router(url, **kwargs)


class Phase62BackfillTests(unittest.TestCase):
    def test_legacy_cm_bhavcopy_parsing_sme_series_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            zpath = Path(tmp) / "cm13DEC2021bhav.csv.zip"
            zpath.write_bytes(
                _make_legacy_zip(
                    "2021-12-13",
                    [
                        {"SYMBOL": "ALPHA", "SERIES": "EQ", "OPEN": "100", "HIGH": "105", "LOW": "99", "CLOSE": "104", "ISIN": "INE001A01001"},
                        {"SYMBOL": "SMESTOCK", "SERIES": "SM", "OPEN": "50", "HIGH": "52", "LOW": "49", "CLOSE": "51", "ISIN": "INE002S01002"},
                        {"SYMBOL": "IGNOREST", "SERIES": "ST", "OPEN": "20", "HIGH": "21", "LOW": "19", "CLOSE": "20", "ISIN": "INE003S01003"},
                        {"SYMBOL": "BEIGNORE", "SERIES": "BE", "OPEN": "30", "HIGH": "31", "LOW": "29", "CLOSE": "30", "ISIN": "INE004A01004"},
                        {"SYMBOL": "LIQUIDETF", "SERIES": "EQ", "OPEN": "100", "HIGH": "100", "LOW": "100", "CLOSE": "100", "ISIN": "INF740KA1UM0"},
                    ],
                )
            )
            parsed = load_legacy_cm_bhavcopy(zpath, expected_session="2021-12-13")
            self.assertEqual(parsed.excluded_series_rows, 3)
            self.assertEqual([r.symbol for r in parsed.rows], ["ALPHA", "SMESTOCK"])
            self.assertEqual([r.series for r in parsed.rows], ["EQ", "SM"])

            # Invalid OHLC relationship must fail cleanly.
            bad_zip = Path(tmp) / "bad_ohlc.zip"
            bad_zip.write_bytes(
                _make_legacy_zip(
                    "2021-12-13",
                    [{"SYMBOL": "ALPHA", "SERIES": "EQ", "OPEN": "100", "HIGH": "95", "LOW": "99", "CLOSE": "98", "ISIN": "INE001A01001"}],
                )
            )
            with self.assertRaises(DataValidationError):
                load_legacy_cm_bhavcopy(bad_zip, expected_session="2021-12-13")

            # Duplicate ISIN/series row must raise.
            dup_zip = Path(tmp) / "dup.zip"
            dup_zip.write_bytes(
                _make_legacy_zip(
                    "2021-12-13",
                    [
                        {"SYMBOL": "ALPHA", "SERIES": "EQ", "OPEN": "100", "HIGH": "105", "LOW": "99", "CLOSE": "104", "ISIN": "INE001A01001"},
                        {"SYMBOL": "ALPHA", "SERIES": "EQ", "OPEN": "100", "HIGH": "105", "LOW": "99", "CLOSE": "104", "ISIN": "INE001A01001"},
                    ],
                )
            )
            with self.assertRaises(DataValidationError):
                load_legacy_cm_bhavcopy(dup_zip, expected_session="2021-12-13")

    def test_early_2024_udiff_rsvd01_trailing_comma_compat(self):
        with tempfile.TemporaryDirectory() as tmp:
            header = (
                "TradDt,BizDt,Sgmt,Src,FinInstrmTp,FinInstrmId,ISIN,TckrSymb,SctySrs,"
                "XpryDt,FininstrmActlXpryDt,StrkPric,OptnTp,FinInstrmNm,OpnPric,HghPric,"
                "LwPric,ClsPric,LastPric,PrvsClsgPric,UndrlygPric,SttlmPric,OpnIntrst,"
                "ChngInOpnIntrst,TtlTradgVol,TtlTrfVal,TtlNbOfTxsExctd,SsnId,"
                "NewBrdLotQty,Rmks,Rsvd01,Rsvd02,Rsvd03,Rsvd04,"
            )
            row_eq = (
                "2024-01-01,2024-01-01,CM,NSE,STK,11394,INE358U01012,ZOTA,EQ,,,,,"
                "ZOTA HEALTH CARE LIMITED,473.00,483.95,471.45,480.60,480.95,472.45,,"
                "480.60,,,20854,9941670.15,1906,F1,1,,,,,"
            )
            row_sm = (
                "2024-01-01,2024-01-01,CM,NSE,STK,99999,INE999S01019,SMETEST,SM,,,,,"
                "SME TEST LTD,100.00,105.00,99.00,104.00,104.00,100.00,,"
                "104.00,,,5000,520000.00,50,F1,1000,,,,,"
            )
            zpath = Path(tmp) / "BhavCopy_NSE_CM_0_0_0_20240101_F_0000.csv.zip"
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr("BhavCopy_NSE_CM_0_0_0_20240101_F_0000.csv", f"{header}\n{row_eq}\n{row_sm}\n")
            rep = ingest_udiff_compat_bhavcopy(
                zpath, Path(tmp) / "free_nse", trade_date="2024-01-01"
            )
            self.assertEqual(rep["valid_bars"], 2)
            self.assertEqual(rep["new_bars"], 2)
            self.assertEqual(rep["source_sha256"], sha256_file(zpath))

    def test_corporate_action_classification(self):
        split_ca = parse_nse_corporate_action({
            "isin": "INE001A01001",
            "symbol": "ALPHA",
            "series": "EQ",
            "exDate": "10-Oct-2025",
            "subject": "Face Value Split (Sub-Division) - From Rs 10/- Per Share To Rs 2/- Per Share",
        })
        self.assertTrue(split_ca["resolved"])
        self.assertEqual(split_ca["action_class"], "SPLIT")
        self.assertEqual(str(split_ca["price_factor"]), "0.2")

        bonus_ca = parse_nse_corporate_action({
            "isin": "INE001A01001",
            "symbol": "ALPHA",
            "series": "EQ",
            "exDate": "10-Oct-2025",
            "subject": "Bonus 1:1",
        })
        self.assertTrue(bonus_ca["resolved"])
        self.assertEqual(bonus_ca["action_class"], "BONUS")
        self.assertEqual(str(bonus_ca["price_factor"]), "0.5")

        demerger_ca = parse_nse_corporate_action({
            "isin": "INE002A01002",
            "symbol": "BETA",
            "series": "EQ",
            "exDate": "01-Jul-2026",
            "subject": "Demerger - Resulting Company Listing",
        })
        self.assertFalse(demerger_ca["resolved"])
        self.assertEqual(demerger_ca["action_class"], "COMPLEX_UNRESOLVED")

    def test_end_to_end_backfill_isin_mapping_ca_special_sessions_and_no_stale_yahoo(self):
        with tempfile.TemporaryDirectory() as tmp_raw:
            tmp = Path(tmp_raw)
            nse_dir = tmp / "nse-trader"
            data_dir = nse_dir / "data"
            legacy_proc = data_dir / "processed"
            legacy_hist = data_dir / "history"
            reports_dir = nse_dir / "reports"
            for d in (legacy_proc, legacy_hist, reports_dir):
                d.mkdir(parents=True, exist_ok=True)

            # Seed stale legacy Yahoo dataset ending 2026-12-04 to confirm zero mixing / no silent fallback.
            stale_dates = pd.bdate_range("2025-11-01", "2026-12-04").strftime("%Y-%m-%d")
            pd.DataFrame({
                "Date": stale_dates,
                "Open": 25000.0,
                "High": 25100.0,
                "Low": 24900.0,
                "Close": 25050.0,
                "Volume": 1000000,
                "valid_price_observation": True,
                "strategy_signal_eligible": True,
                "volume_signal_eligible": True,
                "price_adjustment_status": "auto_adjust_requested_unverified",
            }).to_csv(legacy_proc / "NIFTY50.csv", index=False)

            yahoo_rel_path = legacy_hist / "ALPHA.NS.csv"
            pd.DataFrame({
                "Date": ["2026-12-04"],
                "Open": [100.0],
                "High": [101.0],
                "Low": [99.0],
                "Close": [100.5],
                "Volume": [10000],
            }).to_csv(yahoo_rel_path, index=False)
            yahoo_sha_before = sha256_file(yahoo_rel_path)

            uni_file = data_dir / "nifty500_universe.csv"
            pd.DataFrame([
                {"Company Name": "Alpha Ltd", "Symbol": "ALPHA", "Yahoo Symbol": "ALPHA.NS", "ISIN Code": "INE001A01001", "Industry": "IT", "Series": "EQ"},
                {"Company Name": "Beta Complex Ltd", "Symbol": "BETA", "Yahoo Symbol": "BETA.NS", "ISIN Code": "INE002A01002", "Industry": "Finance", "Series": "EQ"},
            ]).to_csv(uni_file, index=False)

            paths = default_paths(
                nse_dir=nse_dir,
                fundamental_db=data_dir / "free_nse" / "nse_pipeline.sqlite3",
                journal_db=data_dir / "free_nse" / "nse_pipeline.sqlite3",
                processed_dir=legacy_proc,
                history_dir=legacy_hist,
                universe_file=uni_file,
                reports_dir=reports_dir,
                scanner_cache_path=data_dir / "free_nse" / "last_swing_scan.json",
            )

            # Build mocked official NSE responses spanning pre-UDiFF (2023-12-28..29),
            # UDiFF transition (2024-01-01..2024-01-02), Muhurat special session (2024-11-01),
            # a 404 holiday (2024-01-03), and 2026-12-11 catch-up, plus >=252 regular bars overall
            # Wait: let's include 260 regular days ending 2026-12-11 so >=252 threshold is tested cleanly!
            # We also test a legacy day 2023-12-29 + 2025-12-12..2026-12-11.
            reg_dates = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2025-12-10", "2026-12-11")]
            all_dates = ["2023-12-29", "2024-11-01"] + reg_dates  # 2024-11-01 is Muhurat special session!

            # 265+ sessions total? Ensure len(reg_dates) >= 260
            self.assertGreaterEqual(len(reg_dates), 260)

            equity_master_csv = (
                "SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, PAID UP VALUE, MARKET LOT, ISIN NUMBER, FACE VALUE\n"
                "ALPHA,Alpha Ltd,EQ,01-JAN-2010,2,1,INE001A01001,2\n"
                "BETA,Beta Complex Ltd,EQ,01-JAN-2010,10,1,INE002A01002,10\n"
                "REUSED,New Reused Ltd,EQ,01-JAN-2015,10,1,INE004A01004,10\n"
            ).encode("utf-8")
            sme_master_csv = (
                "SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, PAID UP VALUE, MARKET LOT, ISIN NUMBER, FACE VALUE\n"
                "SMESTOCK,SME Stock Ltd,SM,01-JAN-2023,10,1000,INE003S01003,10\n"
                "**THIS FILE IS UPDATED AT 10:30 AM EVERYDAY.\n"
            ).encode("utf-8")
            ca_payload = [
                {
                    "isin": "INE001A01001",
                    "symbol": "ALPHA",
                    "series": "EQ",
                    "exDate": "01-Jul-2026",
                    "subject": "Face Value Split (Sub-Division) - From Rs 10/- Per Share To Rs 2/- Per Share",
                },
                {
                    "isin": "INE002A01002",
                    "symbol": "BETA",
                    "series": "EQ",
                    "exDate": "01-Sep-2026",
                    "subject": "Demerger",
                },
            ]

            def router(url, **kwargs):
                if "EQUITY_L.csv" in url:
                    return _FakeResp(200, equity_master_csv)
                if "SME_EQUITY_L.csv" in url:
                    return _FakeResp(200, sme_master_csv)
                if "corporates-corporateActions" in url:
                    idx_t = (kwargs.get("params") or {}).get("index")
                    return _FakeResp(200, json_data=ca_payload if idx_t == "equities" else [])
                if "nseindia.com/" == url.rstrip("/") + "/":
                    return _FakeResp(200, b"ok")
                if "ind_close_all_" in url:
                    tag = url.rsplit("_", 1)[-1].split(".")[0]
                    dt_iso = f"{tag[4:8]}-{tag[2:4]}-{tag[0:2]}"
                    if dt_iso == "2026-01-01":
                        return _FakeResp(404)
                    # Test hyphen volume on 2023-12-29 as well.
                    vol_str = "-" if dt_iso == "2023-12-29" else "295644523"
                    idx_i = reg_dates.index(dt_iso) if dt_iso in reg_dates else 0
                    close_v = 23000.0 + idx_i * 12.0
                    return _FakeResp(200, _make_index_csv(dt_iso, close=close_v, volume=vol_str))
                if "cm" in url and "bhav.csv.zip" in url:
                    if "29DEC2023" in url:
                        return _FakeResp(
                            200,
                            _make_legacy_zip(
                                "2023-12-29",
                                [
                                    {"SYMBOL": "ALPHA_OLD", "SERIES": "EQ", "OPEN": "1000", "HIGH": "1010", "LOW": "990", "CLOSE": "1005", "ISIN": "INE001A01001"},
                                    {"SYMBOL": "REUSED", "SERIES": "EQ", "OPEN": "40", "HIGH": "41", "LOW": "39", "CLOSE": "40", "ISIN": "INE999A01999"},
                                ],
                            ),
                        )
                    return _FakeResp(404)
                if "BhavCopy_NSE_CM_0_0_0_" in url:
                    ymd = url.split("BhavCopy_NSE_CM_0_0_0_")[1][:8]
                    dt_iso = f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:8]}"
                    if dt_iso == "2026-01-01":
                        return _FakeResp(404)
                    if dt_iso == "2024-11-01":
                        return _FakeResp(
                            200,
                            _make_udiff_zip(
                                dt_iso,
                                [{"SYMBOL": "ALPHA", "SERIES": "EQ", "OPEN": "500", "HIGH": "505", "LOW": "495", "CLOSE": "502", "ISIN": "INE001A01001"}],
                            ),
                        )
                    if dt_iso in reg_dates:
                        i = reg_dates.index(dt_iso)
                        # ALPHA experiences a 1:5 split on 2026-07-01: unadjusted drops from 1000 -> 200 on exDate,
                        # and then ramps higher smoothly on 2026-12-11.
                        if dt_iso < "2026-07-01":
                            a_close = 950.0 + i * 0.5
                        else:
                            a_close = (950.0 + i * 0.5) * 0.2
                        if dt_iso == "2026-12-11":
                            a_close += 20.0
                        rows = [
                            {
                                "SYMBOL": "ALPHA",
                                "SERIES": "EQ",
                                "OPEN": f"{a_close - 1:.2f}",
                                "HIGH": f"{a_close + 2:.2f}",
                                "LOW": f"{a_close - 2:.2f}",
                                "CLOSE": f"{a_close:.2f}",
                                "TOTTRDQTY": "1000000" if dt_iso == "2026-12-11" else "250000",
                                "ISIN": "INE001A01001",
                            },
                            {
                                "SYMBOL": "BETA",
                                "SERIES": "EQ",
                                "OPEN": "300",
                                "HIGH": "310",
                                "LOW": "295",
                                "CLOSE": "308",
                                "TOTTRDQTY": "500000",
                                "ISIN": "INE002A01002",
                            },
                            {
                                "SYMBOL": "SMESTOCK",
                                "SERIES": "SM",
                                "OPEN": "80",
                                "HIGH": "82",
                                "LOW": "79",
                                "CLOSE": "81",
                                "TOTTRDQTY": "20000",
                                "ISIN": "INE003S01003",
                            },
                            {
                                "SYMBOL": "REUSED",
                                "SERIES": "EQ",
                                "OPEN": "120",
                                "HIGH": "122",
                                "LOW": "119",
                                "CLOSE": "121",
                                "TOTTRDQTY": "50000",
                                "ISIN": "INE004A01004",
                            },
                        ]
                        return _FakeResp(200, _make_udiff_zip(dt_iso, rows))
                    return _FakeResp(404)
                return _FakeResp(404)

            fake_sess = _RoutingSession(router)
            # Test pre-UDiFF + special session + 2025-12-10..2026-12-11 cleanly:
            # 1) First backfill 2023-12-29 -> 2023-12-29 and 2024-11-01 -> 2024-11-01, or a contiguous window?
            # Wait: running 2025-12-10..2026-12-11 + seeding 2023-12-29 & 2024-11-01 via ingest_legacy/backfill works in <3s!
            from automation.backfill import ingest_legacy_cm_bhavcopy, _download_and_ingest_one_bhavcopy
            z23 = Path(tmp) / "cm29DEC2023bhav.csv.zip"
            z23.write_bytes(fake_sess.get(legacy_cm_bhavcopy_url(date(2023, 12, 29))).content)
            ingest_legacy_cm_bhavcopy(z23, data_dir / "free_nse", trade_date="2023-12-29", universe_path=uni_file)
            import_official_nifty_index(
                unadjusted_dir=data_dir / "free_nse" / "unadjusted_history",
                session_date=date(2023, 12, 29),
                download_daily_nse_index=True,
                http_session=fake_sess,
            )
            # Ingest Muhurat 2024-11-01
            _download_and_ingest_one_bhavcopy(date(2024, 11, 1), data_dir / "free_nse", uni_file, fake_sess)

            # Now run full run_official_nse_backfill for 2025-12-10 .. 2026-12-11
            res = run_official_nse_backfill(
                paths,
                start_date="2025-12-10",
                end_date="2026-12-11",
                sleep_seconds=0.0,
                http_session=fake_sess,
            )
            self.assertEqual(res["status"], "SUCCESS")
            self.assertEqual(res["coverage_summary"]["latest_available_date"], "2026-12-11")
            self.assertGreaterEqual(res["missing_or_exchange_holiday_dates"], 1)  # 2026-01-01 missing 404 logged!

            # 1) Legacy Yahoo file remained completely untouched!
            self.assertEqual(sha256_file(yahoo_rel_path), yahoo_sha_before)

            # 2) Special session 2024-11-01 saved separately & excluded from unadjusted/processed regular CSVs.
            sp_csv = data_dir / "free_nse" / "special_session_bars.csv"
            self.assertTrue(sp_csv.is_file())
            self.assertIn("2024-11-01", set(pd.read_csv(sp_csv)["Date"].astype(str)))

            unadj_alpha = pd.read_csv(data_dir / "free_nse" / "unadjusted_history" / "ALPHA.NS.csv")
            self.assertNotIn("2024-11-01", set(unadj_alpha["Date"].astype(str)))
            # Pre-2024 legacy ALPHA_OLD merged cleanly by ISIN INE001A01001 into ALPHA.NS.csv!
            self.assertIn("2023-12-29", set(unadj_alpha["Date"].astype(str)))
            # Unadjusted Close before split stays unadjusted (~1005.0), while processed_nse is split-adjusted (~201.0).
            self.assertGreater(float(unadj_alpha.loc[unadj_alpha["Date"] == "2023-12-29", "Close"].iloc[0]), 900.0)
            proc_alpha = pd.read_csv(data_dir / "free_nse" / "processed_nse" / "ALPHA.NS.csv")
            self.assertIn(BASIS_SPLIT_BONUS, set(proc_alpha["price_adjustment_status"]))
            self.assertLess(float(proc_alpha.loc[proc_alpha["Date"] == "2023-12-29", "Close"].iloc[0]), 250.0)

            # 3) Reused symbol REUSED across INE004A01004 vs INE999A01999 disambiguated cleanly (never mixed!).
            self.assertTrue((data_dir / "free_nse" / "unadjusted_history" / "REUSED.NS.csv").is_file())
            self.assertTrue((data_dir / "free_nse" / "unadjusted_history" / "REUSED__INE999A01999.NS.csv").is_file())

            # 4) BETA has unresolved Demerger -> blocked in coverage & normalized CSV -> blocked in scanner!
            cov = pd.read_csv(data_dir / "free_nse" / "reports" / "security_coverage_report.csv")
            beta_row = cov.loc[cov["isin"] == "INE002A01002"].iloc[0]
            self.assertFalse(bool(beta_row["scanner_eligible"]))
            self.assertIn("UNRESOLVED_CORPORATE_ACTION", str(beta_row["block_reason"]))
            sme_row = cov.loc[cov["isin"] == "INE003S01003"].iloc[0]
            self.assertEqual(str(sme_row["exchange_series"]), "SM")
            self.assertEqual(str(sme_row["segment"]), "SME")

            # 5) _resolve_scan_target never falls back silently to stale Yahoo 2026-12-04!
            scan_paths, cutoff, selected_basis, _ = _resolve_scan_target(
                paths, requested_date="2026-12-11", scan_basis="auto"
            )
            self.assertEqual(cutoff, "2026-12-11")
            self.assertEqual(selected_basis, NSE_UNADJUSTED_BASIS)

            # 6) Scanner evaluates ALPHA cleanly, isolates BETA (BLOCKED) and delisted REUSED__INE999A01999 (BLOCKED), cutoff == 2026-12-11!
            scan = execute_swing_scan(
                scan_paths,
                scan_mode="technical-development",
                cutoff="2026-12-11",
                symbols=["ALPHA.NS", "BETA.NS", "REUSED__INE999A01999.NS"],
                save_cache=False,
            )
            by_sym = {r["symbol"]: r for r in scan["all_results"]}
            self.assertEqual(by_sym["ALPHA.NS"]["scan_date"], "2026-12-11")
            self.assertEqual(by_sym["ALPHA.NS"]["data_quality_status"], "VALID")
            self.assertEqual(by_sym["BETA.NS"]["data_quality_status"], "BLOCKED")
            self.assertFalse(by_sym["BETA.NS"]["breakout_match"])
            self.assertFalse(by_sym["BETA.NS"]["pullback_match"])
            self.assertEqual(by_sym["REUSED__INE999A01999.NS"]["data_quality_status"], "BLOCKED")
            self.assertIn("NO_OBSERVATION_ON_CUTOFF:2026-12-11", by_sym["REUSED__INE999A01999.NS"]["reason"])

            # 7) Idempotent rerun does NOT duplicate bars in SQLite or files.
            con = sqlite3.connect(paths.journal_db)
            before_bars = con.execute("SELECT COUNT(*) FROM daily_bars").fetchone()[0]
            con.close()
            rerun = run_official_nse_backfill(
                paths,
                start_date="2026-12-09",
                end_date="2026-12-11",
                sleep_seconds=0.0,
                http_session=fake_sess,
            )
            self.assertEqual(rerun["bhavcopy_imported"], 0)
            self.assertEqual(rerun["bhavcopy_already_present"], 3)
            con = sqlite3.connect(paths.journal_db)
            after_bars = con.execute("SELECT COUNT(*) FROM daily_bars").fetchone()[0]
            con.close()
            self.assertEqual(after_bars, before_bars)

            # 8) Data Status report shows official NSE coverage and 2026-12-11 latest session.
            dq_status = get_data_status_report(scan_paths, run_live_validation=False)
            self.assertEqual(dq_status["latest_trading_session"], "2026-12-11")
            self.assertIn("Official NSE", dq_status["ohlcv_source"])
            self.assertEqual(dq_status["coverage_summary"]["sme_count"], 1)

            # 9) Dashboard renders cleanly with default_paths() pointed at temp workspace.
            env_backup = {k: os.environ.get(k) for k in (
                "NSE_TRADER_DIR", "NSE_TRADER_DATA_DIR", "NSE_TRADER_FUNDAMENTAL_DB",
                "NSE_TRADER_JOURNAL_DB", "NSE_TRADER_UNIVERSE_FILE", "NSE_TRADER_REPORTS_DIR",
                "NSE_TRADER_SCANNER_CACHE", "NSE_TRADER_PROCESSED_DIR", "NSE_TRADER_HISTORY_DIR",
            )}
            os.environ["NSE_TRADER_DIR"] = str(nse_dir)
            os.environ["NSE_TRADER_DATA_DIR"] = str(data_dir)
            os.environ["NSE_TRADER_FUNDAMENTAL_DB"] = str(paths.fundamental_db)
            os.environ["NSE_TRADER_JOURNAL_DB"] = str(paths.journal_db)
            os.environ["NSE_TRADER_UNIVERSE_FILE"] = str(uni_file)
            os.environ["NSE_TRADER_REPORTS_DIR"] = str(reports_dir)
            os.environ["NSE_TRADER_SCANNER_CACHE"] = str(paths.scanner_cache_path)
            os.environ.pop("NSE_TRADER_PROCESSED_DIR", None)
            os.environ.pop("NSE_TRADER_HISTORY_DIR", None)
            try:
                at = AppTest.from_file(str(NSE_DIR / "app" / "dashboard.py"), default_timeout=25)
                at.run()
                self.assertFalse(at.exception)
                nav = next(r for r in at.sidebar.radio if r.label == "Navigation")
                nav.set_value("Data Status")
                at.run()
                self.assertFalse(at.exception)
                rendered = " ".join(str(m.value) for m in at.markdown)
                metric_vals = [str(m.value) for m in at.metric]
                self.assertIn("Official NSE", rendered)
                self.assertIn("2026-12-11", metric_vals)
            finally:
                for k, v in env_backup.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

    def test_missing_bars_vs_unexpected_errors_and_corrupted_csv_classification(self):
        with tempfile.TemporaryDirectory() as tmp_raw:
            tmp = Path(tmp_raw)
            nse_dir = tmp / "nse-trader"
            data_dir = nse_dir / "data"
            free_nse = data_dir / "free_nse"
            proc_nse = free_nse / "processed_nse"
            unadj_nse = free_nse / "unadjusted_history"
            nse_rep = free_nse / "reports"
            reports_dir = nse_dir / "reports"
            for d in (proc_nse, unadj_nse, nse_rep, reports_dir):
                d.mkdir(parents=True, exist_ok=True)

            dates = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2025-12-01", "2026-12-11")]
            nifty_df = pd.DataFrame({
                "Date": dates,
                "Open": np.linspace(24000.0, 25800.0, len(dates)),
                "High": np.linspace(24100.0, 25950.0, len(dates)),
                "Low": np.linspace(23900.0, 25750.0, len(dates)),
                "Close": np.linspace(24050.0, 25921.8, len(dates)),
                "Volume": 300_000_000,
                "valid_price_observation": True,
                "valid_session_count": range(1, len(dates) + 1),
                "price_adjustment_status": NSE_INDEX_BASIS,
            })
            nifty_df.to_csv(proc_nse / "NIFTY50.csv", index=False)

            valid_df = pd.DataFrame({
                "Date": dates,
                "Open": np.linspace(100.0, 200.0, len(dates)),
                "High": np.linspace(102.0, 204.0, len(dates)),
                "Low": np.linspace(99.0, 198.0, len(dates)),
                "Close": np.linspace(101.0, 203.0, len(dates)),
                "Volume": 500_000,
                "valid_price_observation": True,
                "valid_session_count": range(1, len(dates) + 1),
                "price_adjustment_status": BASIS_NO_CA,
            })
            valid_df.to_csv(proc_nse / "VALID.NS.csv", index=False)
            # Corrupted CSV with malformed schema/missing columns.
            (proc_nse / "CORRUPT.NS.csv").write_text("bad_col1,bad_col2\nfoo,bar\n", encoding="utf-8")
            # File exists on disk for PermissionError test.
            (proc_nse / "LOCKED.NS.csv").write_text("Date,Close\n", encoding="utf-8")
            # NOTE: NOBARS.NS.csv intentionally absent AND recorded as NO_OFFICIAL_NSE_BARS;
            # LOSTFILE.NS.csv intentionally absent DESPITE valid_observations=260 (genuine error).

            pd.DataFrame([
                {
                    "isin": "INE001A01001", "symbol": "VALID", "yahoo_symbol": "VALID.NS",
                    "exchange_series": "EQ", "segment": "MAIN_BOARD",
                    "valid_observations": len(dates), "corporate_action_status": "NO_SPLIT_BONUS_COMPLEX_ACTION",
                    "price_basis": BASIS_NO_CA, "data_source": "NSE_OFFICIAL_CM_BHAVCOPY",
                    "scanner_eligible": True, "block_reason": "",
                },
                {
                    "isin": "INE002A01002", "symbol": "NOBARS", "yahoo_symbol": "NOBARS.NS",
                    "exchange_series": "BE", "segment": "MAIN_BOARD",
                    "valid_observations": 0, "corporate_action_status": "NO_PRICE_DATA",
                    "price_basis": NSE_UNADJUSTED_BASIS, "data_source": "NSE_OFFICIAL_CM_BHAVCOPY",
                    "scanner_eligible": False, "block_reason": "NO_OFFICIAL_NSE_BARS",
                },
                {
                    "isin": "INE003A01003", "symbol": "LOSTFILE", "yahoo_symbol": "LOSTFILE.NS",
                    "exchange_series": "EQ", "segment": "MAIN_BOARD",
                    "valid_observations": len(dates), "corporate_action_status": "NO_SPLIT_BONUS_COMPLEX_ACTION",
                    "price_basis": BASIS_NO_CA, "data_source": "NSE_OFFICIAL_CM_BHAVCOPY",
                    "scanner_eligible": True, "block_reason": "",
                },
                {
                    "isin": "INE004A01004", "symbol": "CORRUPT", "yahoo_symbol": "CORRUPT.NS",
                    "exchange_series": "EQ", "segment": "MAIN_BOARD",
                    "valid_observations": len(dates), "corporate_action_status": "NO_SPLIT_BONUS_COMPLEX_ACTION",
                    "price_basis": BASIS_NO_CA, "data_source": "NSE_OFFICIAL_CM_BHAVCOPY",
                    "scanner_eligible": True, "block_reason": "",
                },
                {
                    "isin": "INE005A01005", "symbol": "LOCKED", "yahoo_symbol": "LOCKED.NS",
                    "exchange_series": "EQ", "segment": "MAIN_BOARD",
                    "valid_observations": len(dates), "corporate_action_status": "NO_SPLIT_BONUS_COMPLEX_ACTION",
                    "price_basis": BASIS_NO_CA, "data_source": "NSE_OFFICIAL_CM_BHAVCOPY",
                    "scanner_eligible": True, "block_reason": "",
                },
            ]).to_csv(nse_rep / "security_coverage_report.csv", index=False)

            paths = default_paths(
                nse_dir=nse_dir,
                fundamental_db=free_nse / "nse_pipeline.sqlite3",
                journal_db=free_nse / "nse_pipeline.sqlite3",
                processed_dir=proc_nse,
                history_dir=unadj_nse,
                reports_dir=reports_dir,
                scanner_cache_path=free_nse / "last_swing_scan.json",
            )

            real_read_csv = pd.read_csv

            def guarded_read_csv(filepath, *args, **kwargs):
                if Path(filepath).name == "LOCKED.NS.csv":
                    raise PermissionError("Simulated OS permission denied")
                return real_read_csv(filepath, *args, **kwargs)

            with mock.patch("app.services.pd.read_csv", side_effect=guarded_read_csv):
                scan = execute_swing_scan(
                    paths,
                    scan_mode="technical-development",
                    cutoff="2026-12-11",
                    symbols=["VALID.NS", "NOBARS.NS", "LOSTFILE.NS", "CORRUPT.NS", "LOCKED.NS"],
                    save_cache=False,
                )

            by_sym = {r["symbol"]: r for r in scan["all_results"]}
            self.assertIn(by_sym["VALID.NS"]["result_status"], {"MATCHED", "NOT_MATCHED"})
            self.assertEqual(by_sym["VALID.NS"]["data_quality_status"], "VALID")

            # Expected missing CSV with zero official bars -> INELIGIBLE / NO_OFFICIAL_NSE_BARS.
            self.assertEqual(by_sym["NOBARS.NS"]["result_status"], "INELIGIBLE")
            self.assertEqual(by_sym["NOBARS.NS"]["reason"], "NO_OFFICIAL_NSE_BARS")
            self.assertEqual(by_sym["NOBARS.NS"]["data_quality_status"], "BLOCKED")

            # Unexpected missing CSV where valid bars were expected -> UNKNOWN_DATA / FileNotFoundError.
            self.assertEqual(by_sym["LOSTFILE.NS"]["result_status"], "UNKNOWN_DATA")
            self.assertEqual(by_sym["LOSTFILE.NS"]["reason"], "INPUT_ERROR:FileNotFoundError")
            self.assertEqual(by_sym["LOSTFILE.NS"]["data_quality_status"], "BLOCKED")

            # Corrupted CSV -> UNKNOWN_DATA / INPUT_ERROR.
            self.assertEqual(by_sym["CORRUPT.NS"]["result_status"], "UNKNOWN_DATA")
            self.assertEqual(by_sym["CORRUPT.NS"]["reason"], "INPUT_ERROR:ValueError")
            self.assertEqual(by_sym["CORRUPT.NS"]["data_quality_status"], "BLOCKED")

            # Permission/OS error -> UNKNOWN_DATA / PermissionError.
            self.assertEqual(by_sym["LOCKED.NS"]["result_status"], "UNKNOWN_DATA")
            self.assertEqual(by_sym["LOCKED.NS"]["reason"], "INPUT_ERROR:PermissionError")
            self.assertEqual(by_sym["LOCKED.NS"]["data_quality_status"], "BLOCKED")


if __name__ == "__main__":
    unittest.main()
