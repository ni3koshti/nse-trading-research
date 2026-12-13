"""Offline tests for the isolated Angel One provider pilot."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
NSE_DIR = ROOT / "nse-trader"
if str(NSE_DIR) not in sys.path:
    sys.path.insert(0, str(NSE_DIR))

from provider_pilot.angel_adapter import AngelOneReadOnlyClient
from provider_pilot.mapping import map_universe
from provider_pilot.validator import validate_candles
from provider_pilot.nse_crosscheck import crosscheck_symbol


class ProviderPilotTests(unittest.TestCase):
    def test_mapping_uses_isin_before_symbol(self):
        with tempfile.TemporaryDirectory() as directory:
            universe = pd.DataFrame([
                {"Symbol": "RELIANCE", "ISIN Code": "INE002A01018",
                 "Company Name": "Reliance Industries", "Industry": "Energy"},
                {"Symbol": "ABC", "ISIN Code": "INE000000000",
                 "Company Name": "Ambiguous", "Industry": "Test"},
            ])
            path = Path(directory) / "universe.csv"
            universe.to_csv(path, index=False)
            master = [
                {"token": "1", "symbol": "RELIANCE", "name": "Reliance",
                 "isin": "INE002A01018", "instrumenttype": "EQ",
                 "exch_seg": "NSE", "expiry": ""},
            ]
            mapped = map_universe(path, master)
            reliance = mapped.loc[mapped.symbol.eq("RELIANCE")].iloc[0]
            ambiguous = mapped.loc[mapped.symbol.eq("ABC")].iloc[0]
            self.assertEqual(reliance.mapping_status, "MAPPED")
            self.assertEqual(reliance.mapping_source, "ISIN")
            self.assertEqual(reliance.angel_token, "1")
            self.assertEqual(ambiguous.mapping_status, "UNMAPPED")

    def test_candle_validation_rejects_invalid_ohlc(self):
        candles = [
            ["2026-01-01T00:00:00+05:30", 100, 99, 101, 100, 1000],
            ["2026-01-02T00:00:00+05:30", 100, 105, 95, 102, 0],
        ]
        quality = validate_candles(candles)
        self.assertEqual(quality["observations"], 2)
        self.assertEqual(quality["invalid_rows"], 1)
        self.assertEqual(quality["zero_volume_rows"], 1)
        self.assertIn("INVALID_OHLCV", quality["issues"])

    def test_duplicate_observations_are_reported(self):
        candles = [
            ["2026-01-01T00:00:00+05:30", 100, 105, 95, 102, 1000],
            ["2026-01-01T00:00:00+05:30", 100, 105, 95, 102, 1000],
        ]
        quality = validate_candles(candles)
        self.assertGreaterEqual(quality["duplicates"], 2)
        self.assertIn("DUPLICATE_OBSERVATIONS", quality["issues"])

    def test_adapter_exposes_no_broker_execution_methods(self):
        client = AngelOneReadOnlyClient(api_key="test", client_code="test")
        forbidden = ("place_order", "modify_order", "cancel_order", "create_gtt",
                     "modify_gtt", "cancel_gtt")
        for name in forbidden:
            self.assertFalse(hasattr(client, name))

    def test_official_nse_fixture_crosscheck_can_be_loaded(self):
        fixture = NSE_DIR / "paper_trading" / "tests" / "fixtures" / (
            "BhavCopy_NSE_CM_0_0_0_20261204_F_0000.csv.zip"
        )
        if fixture.exists():
            report = crosscheck_symbol(
                fixture,
                "RELIANCE",
                [["2026-12-04T00:00:00+05:30", 100, 105, 95, 102, 1000]],
                expected_session="2026-12-04",
            )
            self.assertEqual(report["source_sha256"],
                             "cb12f47b2b9924e993f110fdf6434f67419f4dd9f7d62b0d4ea13a6cf9ec73d5")


if __name__ == "__main__":
    unittest.main()
