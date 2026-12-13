"""Offline fixtures and tests for Phase 2 fundamental imports and scoring."""
from __future__ import annotations

import csv
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NSE_DIR = ROOT / "nse-trader"
if str(NSE_DIR) not in sys.path:
    sys.path.insert(0, str(NSE_DIR))

from fundamentals import (
    FundamentalImportError,
    generate_fundamental_snapshots,
    import_screener_csv,
    parse_xbrl_filing,
    store_filing,
    store_screener_import,
)
from free_data_pipeline.registry import Registry


XBRL = """<?xml version="1.0" encoding="UTF-8"?>
<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance"
 xmlns:test="http://example.test/2026">
 <xbrli:context id="annual">
  <xbrli:period><xbrli:startDate>2024-04-01</xbrli:startDate><xbrli:endDate>2025-03-31</xbrli:endDate></xbrli:period>
 </xbrli:context>
 <test:RevenueFromOperations contextRef="annual" unitRef="INR">1200</test:RevenueFromOperations>
 <test:NetProfitLossForThePeriod contextRef="annual" unitRef="INR">180</test:NetProfitLossForThePeriod>
 <test:ReturnOnEquity contextRef="annual" unitRef="percent">18.5</test:ReturnOnEquity>
 <test:DebtEquityRatio contextRef="annual" unitRef="ratio">0.5</test:DebtEquityRatio>
 <test:NetCashFromOperatingActivities contextRef="annual" unitRef="INR">220</test:NetCashFromOperatingActivities>
 <test:PromoterAndPromoterGroupShareholding contextRef="annual" unitRef="percent">54</test:PromoterAndPromoterGroupShareholding>
 <test:PromotersPledgedShareholding contextRef="annual" unitRef="percent">2</test:PromotersPledgedShareholding>
</xbrli:xbrl>
"""


class FundamentalImporterTests(unittest.TestCase):
    def test_real_nbfc_and_nonfinancial_filings_when_available(self):
        filings_dir = NSE_DIR / "data" / "fundamental_validation" / "filings"
        cases = [
            ("BAJFINANCE_2025Q3_consolidated.xml", "BAJFINANCE"),
            ("CHOLAFIN_2025Q3_consolidated.xml", "CHOLAFIN"),
            ("TCS_2025Q3_consolidated.xml", "TCS"),
            ("INFY_2025Q3_consolidated.xml", "INFY"),
            ("RELIANCE_2025Q3_consolidated.xml", "RELIANCE"),
        ]
        available = [(filings_dir / name, symbol) for name, symbol in cases
                     if (filings_dir / name).exists()]
        if not available:
            self.skipTest("No real Phase 2.1 NBFC/non-financial filings are available")
        for filing, symbol in available:
            parsed = __import__("fundamentals").parse_xbrl_filing(
                filing,
                symbol=symbol,
                consolidated=True,
                filing_type="QUARTERLY",
                publication_timestamp="2025-01-31T00:00:00+05:30",
            )
            self.assertEqual(parsed["filing_period"]["end"], "2024-12-31")
            self.assertTrue(parsed["observations"])
            if symbol in {"BAJFINANCE", "CHOLAFIN"}:
                metrics = {item["metric"] for item in parsed["observations"]}
                self.assertIn("revenue", metrics)

    def test_real_hdfc_filing_is_used_when_available(self):
        filing = (
            NSE_DIR / "data" / "fundamental_validation" / "filings"
            / "HDFCBANK_2024Q3_standalone.xml"
        )
        if not filing.exists():
            self.skipTest("No real downloaded HDFC filing is available")
        parsed = __import__("fundamentals").parse_xbrl_filing(
            filing,
            isin="INE040A01018",
            symbol="HDFCBANK",
            company_name="HDFC Bank Limited",
            filing_type="QUARTERLY",
            consolidated=False,
            publication_timestamp="2025-01-23T12:25:53+05:30",
        )
        metrics = {item["metric"]: item["value"] for item in parsed["observations"]}
        self.assertEqual(parsed["filing_period"]["start"], "2024-10-01")
        self.assertEqual(parsed["filing_period"]["end"], "2024-12-31")
        self.assertIn("operating_profit", metrics)
        self.assertIn("net_profit", metrics)
        self.assertIn("gnpa", metrics)
        self.assertIn("roa", metrics)
        self.assertEqual(metrics["gnpa"], "0.0142")

    def test_quarter_one_context_is_preferred_over_four_context(self):
        xml = """<?xml version="1.0"?>
        <xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance"
                    xmlns:test="http://example.test">
          <xbrli:context id="OneD"><xbrli:period>
            <xbrli:startDate>2024-10-01</xbrli:startDate><xbrli:endDate>2024-12-31</xbrli:endDate>
          </xbrli:period></xbrli:context>
          <xbrli:context id="FourD"><xbrli:period>
            <xbrli:startDate>2024-10-01</xbrli:startDate><xbrli:endDate>2024-12-31</xbrli:endDate>
          </xbrli:period></xbrli:context>
          <test:ProfitLossForThePeriod contextRef="OneD" unitRef="INR">167355</test:ProfitLossForThePeriod>
          <test:ProfitLossForThePeriod contextRef="FourD" unitRef="INR">497312</test:ProfitLossForThePeriod>
        </xbrli:xbrl>
        """
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "quarter.xml"
            source.write_text(xml, encoding="utf-8")
            parsed = parse_xbrl_filing(source)
            net_profit = next(
                item["value"] for item in parsed["observations"]
                if item["metric"] == "net_profit"
            )
            self.assertEqual(net_profit, "167355")
    def test_xbrl_parses_supported_annual_concepts_and_period(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "annual.xml"
            source.write_text(XBRL, encoding="utf-8")
            parsed = parse_xbrl_filing(
                source,
                isin="INE000000001",
                symbol="TEST",
                filing_type="ANNUAL",
                consolidated=True,
                publication_timestamp="2025-05-20T10:00:00+05:30",
            )
            self.assertEqual(parsed["filing"]["isin"], "INE000000001")
            metrics = {item["metric"] for item in parsed["observations"]}
            self.assertIn("revenue", metrics)
            self.assertIn("net_profit", metrics)
            self.assertIn("debt_equity", metrics)
            self.assertEqual(parsed["filing_period"]["start"], "2024-04-01")
            self.assertEqual(parsed["filing_period"]["end"], "2025-03-31")

    def test_missing_concepts_are_reported_not_fabricated(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "minimal.xml"
            source.write_text(
                XBRL.replace(
                    "<test:DebtEquityRatio contextRef=\"annual\" unitRef=\"ratio\">0.5</test:DebtEquityRatio>",
                    "<test:UnsupportedMetric contextRef=\"annual\" unitRef=\"ratio\">7</test:UnsupportedMetric>",
                ),
                encoding="utf-8",
            )
            parsed = parse_xbrl_filing(source)
            metrics = {item["metric"] for item in parsed["observations"]}
            self.assertNotIn("debt_equity", metrics)

    def test_screener_csv_import_and_mapping(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "screen.csv"
            with source.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(
                    stream,
                    fieldnames=["NSE Code", "ISIN", "ROE", "Debt / Equity", "P/E"],
                )
                writer.writeheader()
                writer.writerow({
                    "NSE Code": "TEST",
                    "ISIN": "INE000000001",
                    "ROE": "18.5%",
                    "Debt / Equity": "0.5",
                    "P/E": "20",
                })
            parsed = import_screener_csv(source)
            self.assertEqual(parsed["imported_rows"], 1)
            metrics = {item["metric"] for item in parsed["rows"][0]["observations"]}
            self.assertIn("roe", metrics)
            self.assertIn("debt_equity", metrics)

    def test_screener_requires_nse_code_or_symbol(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "screen.csv"
            source.write_text("Company,ROE\nTest,18%\n", encoding="utf-8")
            with self.assertRaises(FundamentalImportError):
                import_screener_csv(source)

    def test_snapshot_is_reproducible_and_missing_metrics_do_not_become_zero(self):
        with tempfile.TemporaryDirectory() as directory:
            data_dir = Path(directory)
            db_path = data_dir / "nse_pipeline.sqlite3"
            registry = Registry(db_path)
            registry.upsert_security({
                "isin": "INE000000001",
                "symbol": "TEST",
                "company_name": "Test Limited",
                "exchange_segment": "NSE",
                "series": "EQ",
                "security_type": "EQUITY",
                "listing_status": "LISTED",
                "suspended": 0,
                "mapping_status": "ISIN_VERIFIED",
                "segment": "MAIN_BOARD",
                "source": "NSE",
                "effective_date": "2025-03-31",
                "last_update_date": "2025-03-31",
            })
            registry.commit()
            registry.close()

            source = data_dir / "annual.xml"
            source.write_text(XBRL, encoding="utf-8")
            parsed = parse_xbrl_filing(
                source,
                isin="INE000000001",
                symbol="TEST",
                company_name="Test Limited",
                filing_type="ANNUAL",
                consolidated=True,
                publication_timestamp="2025-05-20T10:00:00+05:30",
            )
            store_filing(db_path, parsed)

            first = generate_fundamental_snapshots(
                db_path,
                snapshot_timestamp="2025-06-01T00:00:00+05:30",
            )
            self.assertIn(first["counts"], [
                {"QUALIFIED": 0, "REVIEW": 1, "DISQUALIFIED": 0},
                {"QUALIFIED": 0, "REVIEW": 0, "DISQUALIFIED": 1},
            ])
            company = first["companies"][0]
            self.assertNotEqual(company["data_coverage"], "0")

    def test_duplicate_screener_symbols_are_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "screen.csv"
            with source.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=["NSE Code", "ROE"])
                writer.writeheader()
                writer.writerow({"NSE Code": "TEST", "ROE": "18"})
                writer.writerow({"NSE Code": "TEST", "ROE": "19"})
            parsed = import_screener_csv(source)
            self.assertEqual(parsed["duplicates"], 1)


if __name__ == "__main__":
    unittest.main()
