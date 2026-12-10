"""Build indicator history solely from verified archived NSE raw bars."""
from __future__ import annotations

import csv
import hashlib
import os
from pathlib import Path

from .action_registry import approved_actions
from .corporate_actions import apply_as_of_adjustments
from .provenance import signal_eligibility


def write_adjusted_indicator_history(data_root: str | Path, *, as_of_date: str,
                                     output: str | Path, symbol: str,
                                     minimum_sessions: int = 252) -> Path:
    """Write an immutable derived series only after persisted evidence passes.

    No caller-supplied OHLC arrays, source hashes, basis labels, or verification
    booleans are accepted. Unknown action coverage, absent security identity,
    absent official calendar, or <252 valid official sessions blocks writing.
    """
    root, output = Path(data_root).resolve(), Path(output)
    proof = signal_eligibility(root, symbol, as_of_date=as_of_date,
                               minimum_sessions=minimum_sessions)
    if not proof.eligible:
        raise ValueError("Adjusted history blocked: " + ";".join(proof.reasons))
    registry = root / "corporate_actions.jsonl"
    actions = approved_actions(registry, archive_root=root / "source_files") if registry.exists() else []
    adjusted = apply_as_of_adjustments(proof.bars, actions, as_of_date=as_of_date, symbol=symbol)
    fields = ["date", "symbol", "open", "high", "low", "close", "volume", "price_basis",
              "as_of_date", "raw_source_hashes", "applied_action_ids"]
    rows = [{"date": str(b["date"])[:10], "symbol": symbol,
             **{k: b[k] for k in ("open", "high", "low", "close", "volume")},
             "price_basis": "NSE_RAW_AS_OF_VERIFIED_ACTIONS", "as_of_date": as_of_date,
             "raw_source_hashes": ";".join(proof.source_hashes),
             "applied_action_ids": ";".join(b.get("applied_action_ids", []))} for b in adjusted]
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.with_name(output.name + f".{os.getpid()}.tmp")
    with temp.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        writer.writeheader(); writer.writerows(rows)
    if output.exists():
        if hashlib.sha256(output.read_bytes()).digest() != hashlib.sha256(temp.read_bytes()).digest():
            temp.unlink(missing_ok=True)
            raise FileExistsError(f"Refusing to overwrite adjusted history: {output}")
        temp.unlink(missing_ok=True)
        return output
    os.replace(temp, output)
    return output
