"""SQLite security registry and incremental OHLCV storage."""
from __future__ import annotations

import sqlite3
from pathlib import Path


SCHEMA = """
CREATE TABLE IF NOT EXISTS securities (
    isin TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    company_name TEXT NOT NULL DEFAULT '',
    exchange_segment TEXT NOT NULL DEFAULT 'NSE',
    series TEXT NOT NULL,
    security_type TEXT NOT NULL DEFAULT 'STOCK',
    listing_status TEXT NOT NULL DEFAULT 'UNKNOWN',
    suspended INTEGER NOT NULL DEFAULT 0,
    mapping_status TEXT NOT NULL,
    segment TEXT NOT NULL,
    source TEXT NOT NULL,
    effective_date TEXT,
    last_update_date TEXT
);
CREATE TABLE IF NOT EXISTS daily_bars (
    isin TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    symbol TEXT NOT NULL,
    series TEXT NOT NULL,
    open TEXT NOT NULL,
    high TEXT NOT NULL,
    low TEXT NOT NULL,
    close TEXT NOT NULL,
    volume INTEGER NOT NULL,
    turnover TEXT,
    source_sha256 TEXT NOT NULL,
    source_filename TEXT NOT NULL,
    adjusted INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (isin, trade_date),
    FOREIGN KEY (isin) REFERENCES securities(isin)
);
CREATE TABLE IF NOT EXISTS source_inventory (
    sha256 TEXT PRIMARY KEY,
    source_type TEXT NOT NULL,
    source_url TEXT NOT NULL,
    source_filename TEXT NOT NULL,
    retrieval_time_utc TEXT NOT NULL,
    trade_date TEXT,
    parser_version TEXT NOT NULL,
    file_status TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingestion_runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_time_utc TEXT NOT NULL,
    source_sha256 TEXT,
    trade_date TEXT,
    status TEXT NOT NULL,
    new_bars INTEGER NOT NULL,
    duplicate_bars INTEGER NOT NULL,
    invalid_rows INTEGER NOT NULL,
    report_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_daily_bars_date ON daily_bars(trade_date);
CREATE INDEX IF NOT EXISTS idx_daily_bars_symbol ON daily_bars(symbol);
CREATE TABLE IF NOT EXISTS fundamental_filings (
    filing_id TEXT PRIMARY KEY,
    isin TEXT,
    symbol TEXT,
    company_name TEXT,
    filing_type TEXT,
    reporting_period_start TEXT,
    reporting_period_end TEXT,
    publication_timestamp TEXT,
    filing_revised INTEGER NOT NULL DEFAULT 0,
    consolidated INTEGER,
    source_url TEXT,
    retrieved_at_utc TEXT,
    source_sha256 TEXT,
    source_filename TEXT,
    validation_status TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS fundamental_observations (
    filing_id TEXT NOT NULL,
    metric TEXT NOT NULL,
    value TEXT,
    unit TEXT,
    reporting_period_start TEXT,
    reporting_period_end TEXT,
    publication_timestamp TEXT,
    source_value TEXT,
    validation_status TEXT NOT NULL,
    PRIMARY KEY (filing_id, metric),
    FOREIGN KEY (filing_id) REFERENCES fundamental_filings(filing_id)
);
CREATE TABLE IF NOT EXISTS fundamental_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    snapshot_timestamp TEXT NOT NULL,
    isin TEXT NOT NULL,
    symbol TEXT,
    company_name TEXT,
    sector TEXT,
    financial_category TEXT,
    market_cap_classification TEXT,
    fundamental_score TEXT,
    category_score TEXT,
    qualification_status TEXT,
    data_coverage TEXT,
    latest_reporting_date TEXT,
    latest_publication_timestamp TEXT,
    reason_codes TEXT,
    source_references TEXT
);
"""


class Registry:
    def __init__(self, db_path: str | Path) -> None:
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path)
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.executescript(SCHEMA)
        self.connection.commit()

    def close(self) -> None:
        self.connection.close()

    def upsert_security(self, row: dict) -> None:
        self.connection.execute(
            """
            INSERT INTO securities (
                isin, symbol, company_name, exchange_segment, series, security_type,
                listing_status, suspended, mapping_status, segment, source,
                effective_date, last_update_date
            ) VALUES (
                :isin, :symbol, :company_name, :exchange_segment, :series, :security_type,
                :listing_status, :suspended, :mapping_status, :segment, :source,
                :effective_date, :last_update_date
            )
            ON CONFLICT(isin) DO UPDATE SET
                symbol=excluded.symbol,
                company_name=excluded.company_name,
                exchange_segment=excluded.exchange_segment,
                series=excluded.series,
                security_type=excluded.security_type,
                mapping_status=excluded.mapping_status,
                segment=excluded.segment,
                source=excluded.source,
                effective_date=COALESCE(excluded.effective_date, securities.effective_date),
                last_update_date=excluded.last_update_date
            """,
            row,
        )

    def upsert_bar(self, row: dict) -> bool:
        before = self.connection.execute(
            "SELECT 1 FROM daily_bars WHERE isin=? AND trade_date=?",
            (row["isin"], row["trade_date"]),
        ).fetchone()
        self.connection.execute(
            """
            INSERT INTO daily_bars (
                isin, trade_date, symbol, series, open, high, low, close,
                volume, turnover, source_sha256, source_filename, adjusted
            ) VALUES (
                :isin, :trade_date, :symbol, :series, :open, :high, :low, :close,
                :volume, :turnover, :source_sha256, :source_filename, :adjusted
            )
            ON CONFLICT(isin, trade_date) DO UPDATE SET
                symbol=excluded.symbol,
                series=excluded.series,
                open=excluded.open,
                high=excluded.high,
                low=excluded.low,
                close=excluded.close,
                volume=excluded.volume,
                turnover=excluded.turnover,
                source_sha256=excluded.source_sha256,
                source_filename=excluded.source_filename,
                adjusted=excluded.adjusted
            """,
            row,
        )
        return before is None

    def record_source(self, row: dict) -> None:
        self.connection.execute(
            """
            INSERT INTO source_inventory (
                sha256, source_type, source_url, source_filename, retrieval_time_utc,
                trade_date, parser_version, file_status
            ) VALUES (
                :sha256, :source_type, :source_url, :source_filename, :retrieval_time_utc,
                :trade_date, :parser_version, :file_status
            )
            ON CONFLICT(sha256) DO UPDATE SET
                source_url=excluded.source_url,
                retrieval_time_utc=excluded.retrieval_time_utc,
                trade_date=excluded.trade_date,
                parser_version=excluded.parser_version,
                file_status=excluded.file_status
            """,
            row,
        )

    def record_run(self, row: dict) -> None:
        self.connection.execute(
            """
            INSERT INTO ingestion_runs (
                run_time_utc, source_sha256, trade_date, status, new_bars,
                duplicate_bars, invalid_rows, report_json
            ) VALUES (
                :run_time_utc, :source_sha256, :trade_date, :status, :new_bars,
                :duplicate_bars, :invalid_rows, :report_json
            )
            """,
            row,
        )

    def commit(self) -> None:
        self.connection.commit()
