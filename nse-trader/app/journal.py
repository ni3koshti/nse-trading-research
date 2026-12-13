"""Local SQLite persistence for the dashboard watchlist and manual trade journal."""
from __future__ import annotations

from datetime import date, datetime, timezone
import math
from pathlib import Path
import sqlite3
from typing import Any

import pandas as pd

VALID_OUTCOMES = ("OPEN", "WIN", "LOSS", "BREAKEVEN", "CANCELLED")
VALID_STRATEGIES = ("MOMENTUM_BREAKOUT", "EMA20_PULLBACK", "MANUAL_OTHER")

WATCHLIST_COLUMNS = [
    "symbol",
    "isin",
    "company_name",
    "strategy",
    "planned_entry",
    "planned_stop",
    "planned_target",
    "notes",
    "created_at_utc",
    "updated_at_utc",
]

JOURNAL_COLUMNS = [
    "entry_id",
    "symbol",
    "company_name",
    "strategy",
    "entry_date",
    "entry_price",
    "quantity",
    "stop_price",
    "target_price",
    "exit_date",
    "exit_price",
    "costs",
    "realized_pnl",
    "outcome",
    "notes",
    "created_at_utc",
    "updated_at_utc",
]

JOURNAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS watchlist (
    symbol TEXT PRIMARY KEY,
    isin TEXT NOT NULL DEFAULT '',
    company_name TEXT NOT NULL DEFAULT '',
    strategy TEXT NOT NULL DEFAULT '',
    planned_entry REAL,
    planned_stop REAL,
    planned_target REAL,
    notes TEXT NOT NULL DEFAULT '',
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS trade_journal (
    entry_id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    company_name TEXT NOT NULL DEFAULT '',
    strategy TEXT NOT NULL,
    entry_date TEXT NOT NULL,
    entry_price REAL NOT NULL,
    quantity INTEGER NOT NULL,
    stop_price REAL,
    target_price REAL,
    exit_date TEXT NOT NULL DEFAULT '',
    exit_price REAL,
    costs REAL NOT NULL DEFAULT 0.0,
    realized_pnl REAL,
    outcome TEXT NOT NULL DEFAULT 'OPEN',
    notes TEXT NOT NULL DEFAULT '',
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);
"""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clean_symbol(symbol: str) -> str:
    cleaned = str(symbol or "").strip().upper()
    if not cleaned:
        raise ValueError("Symbol is required")
    return cleaned


def _optional_positive_float(value: Any, name: str) -> float | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a valid number") from None
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{name} must be positive")
    return number


def _required_positive_float(value: Any, name: str) -> float:
    parsed = _optional_positive_float(value, name)
    if parsed is None:
        raise ValueError(f"{name} is required and must be positive")
    return parsed


def _non_negative_float(value: Any, name: str) -> float:
    if value is None or (isinstance(value, str) and not value.strip()):
        return 0.0
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a valid number") from None
    if not math.isfinite(number) or number < 0:
        raise ValueError(f"{name} cannot be negative")
    return number


def _valid_iso_date(value: str, name: str, *, required: bool = False) -> str:
    text = str(value or "").strip()
    if not text:
        if required:
            raise ValueError(f"{name} is required (YYYY-MM-DD)")
        return ""
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise ValueError(f"{name} must use YYYY-MM-DD format") from None


def init_journal_schema(db_path: str | Path) -> Path:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    try:
        connection.executescript(JOURNAL_SCHEMA)
        connection.commit()
    finally:
        connection.close()
    return path


def add_or_update_watchlist(
    db_path: str | Path,
    *,
    symbol: str,
    isin: str = "",
    company_name: str = "",
    strategy: str = "",
    planned_entry: Any = None,
    planned_stop: Any = None,
    planned_target: Any = None,
    notes: str = "",
) -> dict[str, Any]:
    clean_symbol = _clean_symbol(symbol)
    entry_val = _optional_positive_float(planned_entry, "Planned entry")
    stop_val = _optional_positive_float(planned_stop, "Planned stop")
    target_val = _optional_positive_float(planned_target, "Planned target")
    if entry_val is not None and stop_val is not None and stop_val >= entry_val:
        raise ValueError("Planned stop must be below planned entry for long swing trades")
    if entry_val is not None and target_val is not None and target_val <= entry_val:
        raise ValueError("Planned target must be above planned entry for long swing trades")

    path = init_journal_schema(db_path)
    now = _utc_now()
    connection = sqlite3.connect(path)
    try:
        existing = connection.execute(
            "SELECT created_at_utc FROM watchlist WHERE symbol=?",
            (clean_symbol,),
        ).fetchone()
        created = existing[0] if existing else now
        connection.execute(
            """
            INSERT INTO watchlist (
                symbol, isin, company_name, strategy, planned_entry, planned_stop,
                planned_target, notes, created_at_utc, updated_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol) DO UPDATE SET
                isin=excluded.isin,
                company_name=excluded.company_name,
                strategy=excluded.strategy,
                planned_entry=excluded.planned_entry,
                planned_stop=excluded.planned_stop,
                planned_target=excluded.planned_target,
                notes=excluded.notes,
                updated_at_utc=excluded.updated_at_utc
            """,
            (
                clean_symbol,
                str(isin or "").strip().upper(),
                str(company_name or "").strip(),
                str(strategy or "").strip(),
                entry_val,
                stop_val,
                target_val,
                str(notes or "").strip(),
                created,
                now,
            ),
        )
        connection.commit()
    finally:
        connection.close()
    return {
        "symbol": clean_symbol,
        "isin": str(isin or "").strip().upper(),
        "company_name": str(company_name or "").strip(),
        "strategy": str(strategy or "").strip(),
        "planned_entry": entry_val,
        "planned_stop": stop_val,
        "planned_target": target_val,
        "notes": str(notes or "").strip(),
        "updated_at_utc": now,
    }


def remove_watchlist_item(db_path: str | Path, symbol: str) -> bool:
    clean_symbol = _clean_symbol(symbol)
    path = Path(db_path)
    if not path.is_file():
        return False
    init_journal_schema(path)
    connection = sqlite3.connect(path)
    try:
        cursor = connection.execute(
            "DELETE FROM watchlist WHERE symbol=?",
            (clean_symbol,),
        )
        connection.commit()
        return cursor.rowcount > 0
    finally:
        connection.close()


def list_watchlist(db_path: str | Path) -> pd.DataFrame:
    path = Path(db_path)
    if not path.is_file():
        return pd.DataFrame(columns=WATCHLIST_COLUMNS)
    init_journal_schema(path)
    connection = sqlite3.connect(path)
    try:
        frame = pd.read_sql_query(
            f"SELECT {', '.join(WATCHLIST_COLUMNS)} FROM watchlist ORDER BY updated_at_utc DESC, symbol ASC",
            connection,
        )
        return frame
    finally:
        connection.close()


def _compute_realized_pnl(
    entry_price: float,
    exit_price: float | None,
    quantity: int,
    costs: float,
    outcome: str,
) -> float | None:
    if exit_price is None or outcome in {"OPEN", "CANCELLED"}:
        return None
    return float((exit_price - entry_price) * quantity - costs)


def add_journal_entry(
    db_path: str | Path,
    *,
    symbol: str,
    company_name: str = "",
    strategy: str,
    entry_date: str,
    entry_price: Any,
    quantity: Any,
    stop_price: Any = None,
    target_price: Any = None,
    exit_date: str = "",
    exit_price: Any = None,
    costs: Any = 0.0,
    outcome: str = "OPEN",
    notes: str = "",
) -> int:
    clean_symbol = _clean_symbol(symbol)
    strategy_text = str(strategy or "").strip() or "MANUAL_OTHER"
    clean_entry_date = _valid_iso_date(entry_date, "Entry date", required=True)
    clean_exit_date = _valid_iso_date(exit_date, "Exit date", required=False)
    entry_val = _required_positive_float(entry_price, "Entry price")
    try:
        qty_val = int(quantity)
    except (TypeError, ValueError):
        raise ValueError("Quantity must be an integer") from None
    if qty_val <= 0:
        raise ValueError("Quantity must be positive")
    stop_val = _optional_positive_float(stop_price, "Stop price")
    target_val = _optional_positive_float(target_price, "Target price")
    if stop_val is not None and stop_val >= entry_val:
        raise ValueError("Stop price must be below entry price")
    if target_val is not None and target_val <= entry_val:
        raise ValueError("Target price must be above entry price")
    exit_val = _optional_positive_float(exit_price, "Exit price")
    costs_val = _non_negative_float(costs, "Trade costs")
    clean_outcome = str(outcome or "OPEN").strip().upper()
    if clean_outcome not in VALID_OUTCOMES:
        raise ValueError(f"Outcome must be one of {', '.join(VALID_OUTCOMES)}")
    if exit_val is not None and clean_outcome == "OPEN":
        if realized := (exit_val - entry_val) * qty_val - costs_val:
            clean_outcome = "WIN" if realized > 0 else "LOSS"
        else:
            clean_outcome = "BREAKEVEN"

    realized_pnl = _compute_realized_pnl(entry_val, exit_val, qty_val, costs_val, clean_outcome)
    path = init_journal_schema(db_path)
    now = _utc_now()
    connection = sqlite3.connect(path)
    try:
        cursor = connection.execute(
            """
            INSERT INTO trade_journal (
                symbol, company_name, strategy, entry_date, entry_price, quantity,
                stop_price, target_price, exit_date, exit_price, costs,
                realized_pnl, outcome, notes, created_at_utc, updated_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                clean_symbol,
                str(company_name or "").strip(),
                strategy_text,
                clean_entry_date,
                entry_val,
                qty_val,
                stop_val,
                target_val,
                clean_exit_date,
                exit_val,
                costs_val,
                realized_pnl,
                clean_outcome,
                str(notes or "").strip(),
                now,
                now,
            ),
        )
        connection.commit()
        return int(cursor.lastrowid)
    finally:
        connection.close()


def update_journal_entry(
    db_path: str | Path,
    entry_id: int,
    *,
    exit_date: str = "",
    exit_price: Any = None,
    stop_price: Any = None,
    target_price: Any = None,
    costs: Any = 0.0,
    outcome: str = "OPEN",
    notes: str = "",
) -> bool:
    path = Path(db_path)
    if not path.is_file():
        return False
    init_journal_schema(path)
    clean_exit_date = _valid_iso_date(exit_date, "Exit date", required=False)
    exit_val = _optional_positive_float(exit_price, "Exit price")
    stop_val = _optional_positive_float(stop_price, "Stop price")
    target_val = _optional_positive_float(target_price, "Target price")
    costs_val = _non_negative_float(costs, "Trade costs")
    clean_outcome = str(outcome or "OPEN").strip().upper()
    if clean_outcome not in VALID_OUTCOMES:
        raise ValueError(f"Outcome must be one of {', '.join(VALID_OUTCOMES)}")

    connection = sqlite3.connect(path)
    try:
        row = connection.execute(
            "SELECT entry_price, quantity FROM trade_journal WHERE entry_id=?",
            (int(entry_id),),
        ).fetchone()
        if not row:
            return False
        entry_val, qty_val = float(row[0]), int(row[1])
        if stop_val is not None and stop_val >= entry_val:
            raise ValueError("Stop price must be below entry price")
        if target_val is not None and target_val <= entry_val:
            raise ValueError("Target price must be above entry price")
        if exit_val is not None and clean_outcome == "OPEN":
            pnl = (exit_val - entry_val) * qty_val - costs_val
            clean_outcome = "WIN" if pnl > 0 else ("LOSS" if pnl < 0 else "BREAKEVEN")
        realized_pnl = _compute_realized_pnl(entry_val, exit_val, qty_val, costs_val, clean_outcome)
        connection.execute(
            """
            UPDATE trade_journal
            SET exit_date=?,
                exit_price=?,
                stop_price=?,
                target_price=?,
                costs=?,
                realized_pnl=?,
                outcome=?,
                notes=?,
                updated_at_utc=?
            WHERE entry_id=?
            """,
            (
                clean_exit_date,
                exit_val,
                stop_val,
                target_val,
                costs_val,
                realized_pnl,
                clean_outcome,
                str(notes or "").strip(),
                _utc_now(),
                int(entry_id),
            ),
        )
        connection.commit()
        return True
    finally:
        connection.close()


def delete_journal_entry(db_path: str | Path, entry_id: int) -> bool:
    path = Path(db_path)
    if not path.is_file():
        return False
    init_journal_schema(path)
    connection = sqlite3.connect(path)
    try:
        cursor = connection.execute(
            "DELETE FROM trade_journal WHERE entry_id=?",
            (int(entry_id),),
        )
        connection.commit()
        return cursor.rowcount > 0
    finally:
        connection.close()


def list_journal_entries(db_path: str | Path) -> pd.DataFrame:
    path = Path(db_path)
    if not path.is_file():
        return pd.DataFrame(columns=JOURNAL_COLUMNS)
    init_journal_schema(path)
    connection = sqlite3.connect(path)
    try:
        return pd.read_sql_query(
            f"SELECT {', '.join(JOURNAL_COLUMNS)} FROM trade_journal ORDER BY entry_date DESC, entry_id DESC",
            connection,
        )
    finally:
        connection.close()
