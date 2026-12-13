"""Focused tests for the versioned NSE calendar foundation."""
from __future__ import annotations

import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
NSE_DIR = ROOT / "nse-trader"
if str(NSE_DIR) not in sys.path:
    sys.path.insert(0, str(NSE_DIR))

import nse_calendar
from nse_calendar import (
    CALENDAR_FIELDS,
    CalendarRecord,
    CalendarValidationError,
    calendar_record_hash,
    load_versioned_calendar,
    migrate_legacy_calendar,
)
from technical_scans.market_data import load_calendar


def verified_record(date="2025-02-01", *, replacement_of="", version="NSE-CALENDAR-TEST"):
    values = {
        "trading_date": date,
        "session_type": "BUDGET",
        "session_status": "CONFIRMED",
        "source_type": "NSE_CIRCULAR",
        "source_id": "CMTR65729",
        "source_url": "https://nsearchives.nseindia.com/content/circulars/CMTR65729.pdf",
        "source_publication_date": "2025-01-31",
        "verification_status": "VERIFIED",
        "calendar_version": version,
        "source_record_hash": "a" * 64,
        "calendar_record_hash": "",
        "replacement_of": replacement_of,
    }
    record = nse_calendar.record_from_dict(values)
    return nse_calendar.record_from_dict({
        **values,
        "calendar_record_hash": calendar_record_hash(record),
    })


class NSECalendarTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.tmp = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_existing_calendar_migrates_without_losing_records(self):
        legacy = pd.read_csv(NSE_DIR / "data" / "processed" / "nse_trading_calendar.csv")
        records = migrate_legacy_calendar(legacy)
        self.assertEqual(len(records), len(legacy))
        self.assertEqual(records[0].trading_date, "2021-12-06")

    def legacy_frame(self):
        return pd.DataFrame([
            {"Date": "2024-01-19", "session_type": "regular_or_index_baseline",
             "is_special_session": False, "source": "NIFTY50.csv date baseline"},
            {"Date": "2024-01-20", "session_type": "special_live_trading",
             "is_special_session": True,
             "source": "https://nsearchives.nseindia.com/content/circulars/MSD60340.pdf"},
        ])

    def test_legacy_records_are_unverified_and_special_source_is_retained(self):
        records = migrate_legacy_calendar(self.legacy_frame())
        self.assertTrue(all(r.verification_status == "LEGACY_UNVERIFIED" for r in records))
        special = records[1]
        self.assertEqual(special.session_type, "SPECIAL_LIVE")
        self.assertEqual(special.source_id, "MSD60340")
        self.assertIn("MSD60340.pdf", special.source_url)

    def test_missing_source_metadata_is_empty_not_fabricated(self):
        records = migrate_legacy_calendar(self.legacy_frame())
        regular = records[0]
        self.assertEqual(regular.source_publication_date, "")
        self.assertEqual(regular.source_url, "")
        self.assertEqual(regular.source_id, "")

    def test_verified_record_requires_evidence_metadata(self):
        record = verified_record()
        nse_calendar.validate_record(record)
        for field in ("source_type", "source_id", "source_url", "source_publication_date"):
            values = record.to_dict()
            values[field] = ""
            incomplete = nse_calendar.record_from_dict({
                **values,
                "calendar_record_hash": "",
            })
            incomplete_hash = nse_calendar.record_from_dict({
                **values,
                "calendar_record_hash": calendar_record_hash(incomplete),
            })
            with self.assertRaises(CalendarValidationError):
                nse_calendar.validate_record(incomplete_hash)

    def test_duplicate_dates_rejected(self):
        record = verified_record("2025-02-01")
        with self.assertRaises(CalendarValidationError):
            nse_calendar.validate_calendar_records([record, record])

    def test_invalid_session_type_rejected(self):
        values = verified_record().to_dict()
        values.update(session_type="UNKNOWN", calendar_record_hash="")
        record = nse_calendar.record_from_dict(values)
        record = nse_calendar.record_from_dict({
            **values,
            "calendar_record_hash": calendar_record_hash(record),
        })
        with self.assertRaises(CalendarValidationError):
            nse_calendar.validate_record(record)

    def test_invalid_verification_status_rejected(self):
        values = verified_record().to_dict()
        values.update(verification_status="VERIFIED_FAKE", calendar_record_hash="")
        record = nse_calendar.record_from_dict(values)
        record = nse_calendar.record_from_dict({
            **values,
            "calendar_record_hash": calendar_record_hash(record),
        })
        with self.assertRaises(CalendarValidationError):
            nse_calendar.validate_record(record)

    def test_chronological_order_enforced(self):
        a = verified_record("2025-02-02")
        b = verified_record("2025-02-01")
        with self.assertRaises(CalendarValidationError):
            nse_calendar.validate_calendar_records([a, b])

    def test_deterministic_serialization_and_hash(self):
        records = [verified_record("2025-02-01")]
        first = nse_calendar.serialize_calendar(records)
        second = nse_calendar.serialize_calendar(records)
        self.assertEqual(first, second)
        self.assertEqual(nse_calendar.calendar_sha256(records),
                         hashlib.sha256(first.encode("utf-8")).hexdigest())

    def test_hash_mismatch_rejected(self):
        record = verified_record()
        values = record.to_dict()
        values["calendar_record_hash"] = "b" * 64
        bad = nse_calendar.record_from_dict(values)
        with self.assertRaises(CalendarValidationError):
            nse_calendar.validate_record(bad)

    def test_historical_calendar_version_remains_readable(self):
        path = self.tmp / "calendar.csv"
        record = verified_record(version="NSE-CALENDAR-HISTORY")
        path.write_text(nse_calendar.serialize_calendar([record]), encoding="utf-8")
        loaded = load_versioned_calendar(path)
        self.assertEqual(loaded[0].calendar_version, "NSE-CALENDAR-HISTORY")

    def test_supersession_reference_validated(self):
        old = verified_record("2025-02-01", version="NSE-CALENDAR-1")
        replacement = verified_record("2025-02-01",
                                      replacement_of="NSE-CALENDAR-1:2025-02-01",
                                      version="NSE-CALENDAR-2")
        nse_calendar.validate_calendar_records([replacement])
        bad = nse_calendar.record_from_dict({
            **replacement.to_dict(),
            "replacement_of": "NSE-CALENDAR-9",
            "calendar_record_hash": "",
        })
        bad = nse_calendar.record_from_dict({
            **bad.to_dict(),
            "calendar_record_hash": calendar_record_hash(bad),
        })
        with self.assertRaises(CalendarValidationError):
            nse_calendar.validate_record(bad)

    def test_legacy_calendar_loading_remains_compatible(self):
        legacy = self.legacy_frame()
        path = self.tmp / "legacy.csv"
        legacy.to_csv(path, index=False)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        calendar = load_calendar(path, digest)
        self.assertEqual(tuple(str(d.date()) for d in calendar.dates),
                         ("2024-01-19", "2024-01-20"))
        self.assertEqual(calendar.version, "NSE-CALENDAR-1")
        self.assertTrue(all(r.verification_status == "LEGACY_UNVERIFIED"
                            for r in calendar.records))

    def test_versioned_calendar_loading_and_file_hash_mismatch(self):
        path = self.tmp / "calendar_v1.csv"
        record = verified_record()
        path.write_text(nse_calendar.serialize_calendar([record]), encoding="utf-8")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        loaded = load_calendar(path, digest)
        self.assertEqual(loaded.dates, (pd.Timestamp("2025-02-01"),))
        with self.assertRaises(ValueError):
            load_calendar(path, "0" * 64)


if __name__ == "__main__":
    unittest.main()
