"""Fail-closed bridge from independently verified NSE history to strategies."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from .provenance import signal_eligibility
from .action_registry import approved_actions
from .corporate_actions import apply_as_of_adjustments


EXPECTED_BASIS = "NSE_RAW_AS_OF_VERIFIED_ACTIONS"


def strategy_input_rows(data_root: str | Path, *, symbol: str, as_of_date: str,
                        minimum_sessions: int = 252) -> list[dict]:
    """Return strategy rows only when persisted source and coverage evidence passes.

    The former ``corporate_action_history_verified`` boolean and caller rows/
    hashes were removable trust bypasses. This function re-hashes archived
    official NSE files and checks persisted symbol, calendar and action-coverage
    evidence itself. Missing evidence raises rather than minting eligibility.
    """
    proof = signal_eligibility(data_root, symbol, as_of_date=as_of_date,
                               minimum_sessions=minimum_sessions)
    if not proof.eligible:
        raise ValueError("Strategy input blocked: " + ";".join(proof.reasons))
    root = Path(data_root).resolve()
    registry = root / "corporate_actions.jsonl"
    actions = approved_actions(registry, archive_root=root / "source_files") if registry.exists() else []
    indicator_bars = apply_as_of_adjustments(proof.bars, actions,
                                             as_of_date=as_of_date, symbol=symbol)
    result = []
    for count, row in enumerate(indicator_bars, 1):
        result.append({"Date": row["date"], "Open": Decimal(row["open"]),
                       "High": Decimal(row["high"]), "Low": Decimal(row["low"]),
                       "Close": Decimal(row["close"]), "Volume": Decimal(row["volume"]),
                       "valid_price_observation": True, "valid_session_count": count,
                       "strategy_signal_eligible": count >= minimum_sessions,
                       "volume_signal_eligible": not row["zero_volume"],
                       "price_basis": EXPECTED_BASIS,
                       "raw_source_hashes": ";".join(proof.source_hashes),
                       "applied_action_ids": ";".join(row.get("applied_action_ids", []))})
    return result
