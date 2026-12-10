"""Research-only completed-session scanner with explicit data eligibility."""
from __future__ import annotations

import hashlib
import json
import platform
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from . import __version__
from .compiler import compile_conditions
from .config import load_profile
from .market_data import (SessionCalendar, SymbolHistory, canonical_symbol,
                          load_calendar, load_symbol_history, sha256_file)

NSE_DIR = Path(__file__).resolve().parents[1]
PACKAGE_DIR = Path(__file__).resolve().parent
STRATEGY_COMMON = NSE_DIR / "strategies" / "common.py"
SESSION_INDICATOR_VERSION = "strategies.common.add_indicators;calendar-aligned-v2"


def _canonical_hash(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False, allow_nan=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _safe_value(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if np.isfinite(number) else None


def _operand_series(operand: dict, frame: pd.DataFrame) -> pd.Series | float:
    if "literal" in operand:
        return float(operand["literal"])
    if "field" in operand:
        return frame[operand["field"]].shift(operand["offset"])
    series = frame[operand["field"]].shift(operand["offset"])
    rolling = series.rolling(operand["window"], min_periods=operand["window"])
    return rolling.max() if operand["rolling"] == "max" else rolling.min()


def _item(value: pd.Series | float, index: int) -> float | None:
    return _safe_value(value.iloc[index] if isinstance(value, pd.Series) else value)


def _leaf_result(node: dict, frame: pd.DataFrame, index: int) -> tuple[str, dict]:
    left, right = _operand_series(node["left"], frame), _operand_series(node["right"], frame)
    lv, rv = _item(left, index), _item(right, index)
    previous_left = _item(left, index - 1) if index > 0 and isinstance(left, pd.Series) else None
    previous_right = _item(right, index - 1) if index > 0 and isinstance(right, pd.Series) else None
    op = node["op"]
    requires_previous = op in {"crosses_above", "crosses_below"}
    if lv is None or rv is None or (requires_previous and
            (previous_left is None or previous_right is None)):
        state = "UNKNOWN_DATA"
        reason = "MISSING_OR_WARMUP_INPUT"
    else:
        if op == "gt": passed = lv > rv
        elif op == "gte": passed = lv >= rv
        elif op == "lt": passed = lv < rv
        elif op == "lte": passed = lv <= rv
        elif op == "eq": passed = lv == rv
        elif op == "ne": passed = lv != rv
        elif op == "crosses_above": passed = previous_left <= previous_right and lv > rv
        elif op == "crosses_below": passed = previous_left >= previous_right and lv < rv
        else:
            raise ValueError(f"Unsupported compiled operation: {op}")
        state, reason = ("PASS", None) if passed else ("FAIL", None)
    return state, {"id": node["id"], "op": op, "status": state,
                   "left": node["left"], "right": node["right"],
                   "left_value": lv, "right_value": rv,
                   "previous_left_value": previous_left,
                   "previous_right_value": previous_right, "reason": reason}


def _condition_result(node: dict, frame: pd.DataFrame, index: int) -> tuple[str, list[dict]]:
    if "all" not in node and "any" not in node:
        state, detail = _leaf_result(node, frame, index)
        return state, [detail]
    key = "all" if "all" in node else "any"
    evaluated = [_condition_result(child, frame, index) for child in node[key]]
    states = [state for state, _ in evaluated]
    if key == "all":
        state = "FAIL" if "FAIL" in states else ("UNKNOWN_DATA" if "UNKNOWN_DATA" in states else "PASS")
    else:
        state = "PASS" if "PASS" in states else ("UNKNOWN_DATA" if "UNKNOWN_DATA" in states else "FAIL")
    details = [{"group": key, "status": state}]
    for _, child_details in evaluated:
        details.extend(child_details)
    return state, details


def _not_evaluated_details(node: dict) -> list[dict]:
    """Expose configured conditions without presenting bad data as a fail."""
    if "all" in node or "any" in node:
        key = "all" if "all" in node else "any"
        details = [{"group": key, "status": "UNKNOWN_DATA"}]
        for child in node[key]:
            details.extend(_not_evaluated_details(child))
        return details
    return [{"id": node["id"], "op": node["op"], "status": "UNKNOWN_DATA",
             "left": node["left"], "right": node["right"], "left_value": None,
             "right_value": None, "previous_left_value": None,
             "previous_right_value": None, "reason": "NOT_EVALUATED_DUE_TO_DATA_STATUS"}]


def _operand_warmup(operand: dict) -> int:
    offset = operand.get("offset", 0)
    if "literal" in operand:
        return 1
    if "rolling" in operand:
        return operand["window"] + offset
    field = operand["field"]
    warmups = {"EMA20": 20, "EMA50": 50, "RSI14": 15, "MACD": 34,
               "MACD_SIGNAL": 34, "RELATIVE_VOLUME": 21, "ATR14": 14}
    return warmups.get(field, 1) + offset


def _required_warmup(node: dict) -> int:
    if "all" in node or "any" in node:
        return max((_required_warmup(child) for child in node.get("all", node.get("any", []))), default=1)
    extra = 1 if node["op"] in {"crosses_above", "crosses_below"} else 0
    return max(_operand_warmup(node["left"]), _operand_warmup(node["right"])) + extra


def _requires_session_sequence(node: dict) -> bool:
    if "all" in node or "any" in node:
        return any(_requires_session_sequence(child) for child in node.get("all", node.get("any", [])))
    if node["op"] in {"crosses_above", "crosses_below"}:
        return True
    session_based_fields = {"EMA20", "EMA50", "RSI14", "MACD", "MACD_SIGNAL",
                            "RELATIVE_VOLUME", "ATR14"}
    return any("rolling" in operand or operand.get("offset", 0) > 0 or
               operand.get("field") in session_based_fields
               for operand in (node["left"], node["right"]))


def _uses_volume(node: dict) -> bool:
    if "all" in node or "any" in node:
        return any(_uses_volume(child) for child in node.get("all", node.get("any", [])))
    return any(operand.get("field") in {"Volume", "RELATIVE_VOLUME"}
               for operand in (node["left"], node["right"]))


def _quality_reason(history: SymbolHistory | None, extra: list[str] | None = None) -> str:
    reasons = list(extra or [])
    if history:
        reasons.extend(history.issues)
        if history.quality_flags:
            meaningful = [flag for flag in history.quality_flags if flag != "ZERO_VOLUME_REVIEW"]
            if meaningful:
                reasons.append("QUALITY_FLAGS:" + ";".join(meaningful))
        if history.zero_volume_count:
            reasons.append(f"ZERO_VOLUME_OBSERVATIONS:{history.zero_volume_count}")
    return ";".join(sorted(set(reasons))) or "NONE"


def _universe_details(universe_path: Path | None):
    if universe_path is None:
        return {}, None, None, None, set()
    if not universe_path.is_file():
        raise FileNotFoundError(universe_path)
    table = pd.read_csv(universe_path, dtype=str)
    symbol_column = "Yahoo Symbol" if "Yahoo Symbol" in table else "Symbol"
    if symbol_column not in table:
        raise ValueError("Universe file must have Yahoo Symbol or Symbol")
    names: dict[str, str] = {}
    allowed: set[str] = set()
    isins_by_symbol: dict[str, set[str]] = {}
    for _, row in table.iterrows():
        raw = str(row.get(symbol_column, "") or "").strip()
        if not raw or raw.lower() == "nan":
            continue
        canonical = canonical_symbol(raw)
        allowed.add(canonical)
        name = str(row.get("Company Name", "") or "").strip()
        if name and name.lower() != "nan":
            names[canonical] = name
        isin = str(row.get("ISIN Code", "") or "").strip().upper()
        if isin and isin.lower() != "nan":
            isins_by_symbol.setdefault(canonical, set()).add(isin)
    identity_conflicts = {symbol for symbol, isins in isins_by_symbol.items() if len(isins) > 1}
    canonical_hash = _canonical_hash(sorted(allowed))
    return names, sha256_file(universe_path), canonical_hash, allowed, identity_conflicts


def _result_row(*, symbol: str, profile: dict, cutoff: str, status: str,
                history: SymbolHistory | None, required: int, details: list[dict] | None = None,
                company_name: str | None = None, extra_reason: list[str] | None = None) -> dict:
    available = history.available_observations if history else 0
    invalid = history.invalid_observations if history else 0
    zeros = history.zero_volume_count if history else 0
    return {"symbol": symbol, "company_name": company_name,
            "profile": profile["name"], "profile_version": profile["version"],
            "evaluation_date": cutoff, "result_status": status,
            "matched": status == "MATCHED",
            "available_observations": available, "required_observations": required,
            "missing_expected_sessions": len(history.missing_sessions) if history else 0,
            "missing_session_dates": json.dumps(history.missing_sessions if history else []),
            "zero_volume_count": zeros, "invalid_observations": invalid,
            "data_quality_reason": _quality_reason(history, extra_reason),
            "price_basis": history.price_basis if history else "UNKNOWN_UNVERIFIED",
            "source": history.source_description if history else "No source file found",
            "source_file": history.source_file if history else None,
            "source_file_sha256": history.source_sha256 if history else None,
            "source_classification": "RESEARCH_SOURCE_UNVERIFIED",
            "indicator_values": json.dumps({field: None for field in
                ("EMA20", "EMA50", "RSI14", "MACD", "MACD_SIGNAL",
                 "RELATIVE_VOLUME", "ATR14")}, sort_keys=True, allow_nan=False),
            "conditions": json.dumps(details or [], sort_keys=True, separators=(",", ":"), allow_nan=False)}


def run_scan(profile_path: str | Path, data_dir: str | Path, output_dir: str | Path,
             *, cutoff_session: str, universe_path: str | Path | None = None,
             calendar_path: str | Path | None = None,
             calendar_sha256: str | None = None) -> tuple[pd.DataFrame, dict]:
    """Evaluate a profile on normalized research inputs with explicit data gates."""
    from strategies.common import add_indicators

    profile_file, data_dir, output_dir = Path(profile_path), Path(data_dir), Path(output_dir)
    profile = load_profile(profile_file)
    compiled = compile_conditions(profile["conditions"])
    if not isinstance(cutoff_session, str) or len(cutoff_session) != 10:
        raise ValueError("cutoff_session must be YYYY-MM-DD")
    try:
        cutoff = pd.Timestamp(cutoff_session)
    except ValueError:
        raise ValueError("cutoff_session must be YYYY-MM-DD") from None
    if cutoff.strftime("%Y-%m-%d") != cutoff_session:
        raise ValueError("cutoff_session must be YYYY-MM-DD")
    if profile["evaluation"].get("cutoff_session") not in (None, cutoff_session):
        raise ValueError("CLI cutoff conflicts with profile cutoff_session")
    calendar = load_calendar(calendar_path, calendar_sha256)
    if calendar and cutoff not in calendar.dates:
        raise ValueError("cutoff_session is not present in the hash-verified calendar")

    names, universe_hash, canonical_universe_hash, allowed, identity_conflicts = _universe_details(
        Path(universe_path) if universe_path else None)
    raw_files = sorted(p for p in data_dir.glob("*.csv") if p.name not in
                       {"NIFTY50.csv", "nse_trading_calendar.csv", "excluded_observations.csv"})
    file_groups: dict[str, list[Path]] = {}
    for path in raw_files:
        canon = canonical_symbol(path.stem)
        if allowed is None or canon in allowed:
            file_groups.setdefault(canon, []).append(path)
    rows: list[dict] = []
    data_hashes: dict[str, str] = {}
    required = max(profile["minimum_valid_observations"], _required_warmup(compiled))
    needs_calendar = (_requires_session_sequence(compiled) or
                      profile["minimum_valid_observations"] >= 252)
    for canon, paths in sorted(file_groups.items()):
        if len(paths) > 1:
            for path in paths:
                try: digest = sha256_file(path); data_hashes[path.name] = digest
                except OSError: digest = None
                rows.append(_result_row(symbol=path.stem, profile=profile, cutoff=cutoff_session,
                    status="UNKNOWN_DATA", history=None, required=required, company_name=names.get(canon),
                    extra_reason=["CANONICAL_SYMBOL_COLLISION:" + ",".join(p.name for p in paths)]))
            continue
        path = paths[0]
        try:
            history = load_symbol_history(path, symbol=canon, cutoff=cutoff, calendar=calendar)
            data_hashes[path.name] = history.source_sha256
        except Exception as exc:
            try:
                data_hashes[path.name] = sha256_file(path)
            except OSError:
                pass
            rows.append(_result_row(symbol=path.stem, profile=profile, cutoff=cutoff_session,
                status="UNKNOWN_DATA", history=None, required=required, company_name=names.get(canon),
                extra_reason=[f"INPUT_ERROR:{type(exc).__name__}"]))
            continue
        reasons = list(history.issues)
        if history.quality_flags:
            blocking_flags = [flag for flag in history.quality_flags if flag != "ZERO_VOLUME_REVIEW"]
            if blocking_flags:
                reasons += ["QUALITY_FLAGS:" + ";".join(blocking_flags)]
        if canon in identity_conflicts:
            reasons.append("UNIVERSE_SYMBOL_HAS_CONFLICTING_ISIN_VALUES")
        if needs_calendar and calendar is None:
            reasons.append("HASH_VERIFIED_SESSION_CALENDAR_REQUIRED_FOR_SESSION_BASED_HISTORY")
        if history.missing_sessions:
            reasons.append("MISSING_EXPECTED_SECURITY_SESSIONS")
        if not history.cutoff_has_valid_bar:
            reasons.append("MISSING_OR_INVALID_CUTOFF_BAR")
        if reasons:
            rows.append(_result_row(symbol=path.stem, profile=profile, cutoff=cutoff_session,
                status="UNKNOWN_DATA", history=history, required=required,
                company_name=names.get(canon), extra_reason=reasons))
            continue
        if history.available_observations < required:
            rows.append(_result_row(symbol=path.stem, profile=profile, cutoff=cutoff_session,
                status="INELIGIBLE", history=history, required=required,
                company_name=names.get(canon),
                extra_reason=["INSUFFICIENT_VALID_HISTORY"]))
            continue
        if history.cutoff_zero_volume and profile["zero_volume_policy"] == "reject":
            rows.append(_result_row(symbol=path.stem, profile=profile, cutoff=cutoff_session,
                status="INELIGIBLE", history=history, required=required,
                company_name=names.get(canon), extra_reason=["ZERO_VOLUME_CUTOFF_REJECTED_BY_PROFILE"]))
            continue
        frame = add_indicators(history.frame)
        matching = frame.index[frame.Date.eq(cutoff)] if not frame.empty else []
        if len(matching) != 1:
            rows.append(_result_row(symbol=path.stem, profile=profile, cutoff=cutoff_session,
                status="UNKNOWN_DATA", history=history, required=required,
                company_name=names.get(canon), extra_reason=["CUTOFF_SESSION_NOT_UNIQUELY_ALIGNED"]))
            continue
        index = int(matching[0])
        condition_state, details = _condition_result(compiled, frame, index)
        if condition_state == "UNKNOWN_DATA":
            status = "UNKNOWN_DATA"
        else:
            status = "MATCHED" if condition_state == "PASS" else "NOT_MATCHED"
        output = _result_row(symbol=path.stem, profile=profile, cutoff=cutoff_session,
            status=status, history=history, required=required, company_name=names.get(canon))
        indicator_fields = ["EMA20", "EMA50", "RSI14", "MACD", "MACD_SIGNAL",
                            "RELATIVE_VOLUME", "ATR14"]
        indicator_values = {field: _safe_value(frame.iloc[index][field]) for field in indicator_fields}
        output["indicator_values"] = json.dumps(indicator_values, sort_keys=True, allow_nan=False)
        output["conditions"] = json.dumps(details, sort_keys=True, separators=(",", ":"), allow_nan=False)
        rows.append(output)

    if allowed is not None:
        present = set(file_groups)
        for symbol in sorted(allowed - present):
            rows.append(_result_row(symbol=symbol, profile=profile, cutoff=cutoff_session,
                status="UNKNOWN_DATA", history=None, required=required, company_name=names.get(symbol),
                extra_reason=["MISSING_UNIVERSE_SYMBOL_DATA_FILE"]))
    for row in rows:
        if row["conditions"] == "[]":
            row["conditions"] = json.dumps(_not_evaluated_details(compiled), sort_keys=True,
                                           separators=(",", ":"), allow_nan=False)
    result = pd.DataFrame(rows)
    if not result.empty:
        result = result.sort_values(["symbol", "source_file"], na_position="last").reset_index(drop=True)
    config_sha = _canonical_hash(profile)
    code_paths = [PACKAGE_DIR / name for name in
                  ("__init__.py", "config.py", "compiler.py", "market_data.py", "evaluator.py", "cli.py")]
    code_paths.append(STRATEGY_COMMON)
    module_hashes = {p.relative_to(NSE_DIR).as_posix(): sha256_file(p) for p in code_paths}
    manifest = {"scanner_version": __version__, "profile": profile["name"],
        "profile_version": profile["version"], "configuration_sha256": config_sha,
        "configuration_file_sha256": sha256_file(profile_file),
        "code_version": "sha256-source-manifest", "source_module_sha256": module_hashes,
        "universe_file_sha256": universe_hash,
        "canonical_universe_sha256": canonical_universe_hash,
        "universe_filter_applied": allowed is not None,
        "universe_symbols": len(allowed) if allowed is not None else None,
        "data_snapshot_sha256": dict(sorted(data_hashes.items())),
        "session_calendar_file": calendar.source_file if calendar else None,
        "session_calendar_sha256": calendar.sha256 if calendar else None,
        "session_calendar_status": calendar.status if calendar else "NOT_SUPPLIED",
        "cutoff_session": cutoff_session, "evaluation_mode": "completed_session",
        "indicator_implementation_version": SESSION_INDICATOR_VERSION,
        "price_data_classification": "RESEARCH_ONLY_NOT_VERIFIED_OFFICIAL_NSE",
        "paper_trading_eligible": False, "python_version": platform.python_version(),
        "pandas_version": pd.__version__, "numpy_version": np.__version__,
        "symbols_evaluated": len(result),
        "symbols_matched": int(result.result_status.eq("MATCHED").sum()) if not result.empty else 0,
        "result_status_counts": (result.result_status.value_counts().sort_index().to_dict()
                                  if not result.empty else {})}
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    result.to_csv(output_dir / "scan_results.csv", index=False)
    (output_dir / "run_manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    return result, manifest
