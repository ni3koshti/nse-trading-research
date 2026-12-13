"""Research-only completed-session scanner with explicit data eligibility."""
from __future__ import annotations

import hashlib
import json
import platform
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from indicators import INDICATOR_SPECS

from . import __version__
from .compiler import compile_conditions
from .config import load_profile, operand_fields
from .market_data import (SessionCalendar, SymbolHistory, canonical_symbol,
                          load_calendar, load_symbol_history, sha256_file)

NSE_DIR = Path(__file__).resolve().parents[1]
PACKAGE_DIR = Path(__file__).resolve().parent
STRATEGY_COMMON = NSE_DIR / "strategies" / "common.py"
SESSION_INDICATOR_VERSION = "indicators.calculate_indicators;calendar-aligned-v4;expressions-v2"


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


def _operand_series(operand: dict, frame: pd.DataFrame,
                    cache: dict[str, pd.Series | float] | None = None) -> pd.Series | float:
    if cache is None:
        cache = {}
    key = json.dumps(operand, sort_keys=True, separators=(",", ":"), allow_nan=False)
    if key in cache:
        return cache[key]
    if "literal" in operand:
        result: pd.Series | float = float(operand["literal"])
    elif "field" in operand:
        result = frame[operand["field"]].shift(operand["offset"])
    elif "rolling" in operand:
        series = frame[operand["field"]].shift(operand["offset"])
        rolling = series.rolling(operand["window"], min_periods=operand["window"])
        result = rolling.max() if operand["rolling"] == "max" else rolling.min()
    elif "pct_change" in operand:
        spec = operand["pct_change"]
        series = frame[spec["field"]]
        current = pd.to_numeric(series, errors="coerce").to_numpy(dtype=float)
        previous = pd.to_numeric(series.shift(spec["period"]), errors="coerce").to_numpy(dtype=float)
        values = np.full(len(frame), np.nan, dtype=float)
        valid = np.isfinite(current) & np.isfinite(previous) & (previous != 0)
        with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
            np.divide(current, previous, out=values, where=valid)
            values = (values - 1.0) * 100.0
        values[~np.isfinite(values)] = np.nan
        result = pd.Series(values, index=frame.index)
    elif "pct_distance" in operand:
        spec = operand["pct_distance"]
        value = pd.to_numeric(frame[spec["field"]], errors="coerce").to_numpy(dtype=float)
        reference = pd.to_numeric(frame[spec["reference"]], errors="coerce").to_numpy(dtype=float)
        values = np.full(len(frame), np.nan, dtype=float)
        valid = np.isfinite(value) & np.isfinite(reference) & (reference != 0)
        with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
            np.divide(value - reference, reference, out=values, where=valid)
            values *= 100.0
        values[~np.isfinite(values)] = np.nan
        result = pd.Series(values, index=frame.index)
    else:
        raise ValueError(f"Unsupported compiled operand: {operand!r}")
    cache[key] = result
    return result


def _item(value: pd.Series | float, index: int) -> float | None:
    return _safe_value(value.iloc[index] if isinstance(value, pd.Series) else value)


def _leaf_result(node: dict, frame: pd.DataFrame, index: int,
                 cache: dict[str, pd.Series | float] | None = None) -> tuple[str, dict]:
    left = _operand_series(node["left"], frame, cache)
    op = node["op"]
    if op in {"between", "outside"}:
        lv = _item(left, index)
        lower = _operand_series(node["right"]["range"][0], frame, cache)
        upper = _operand_series(node["right"]["range"][1], frame, cache)
        lower_value, upper_value = _item(lower, index), _item(upper, index)
        right_value = ([lower_value, upper_value]
                       if lower_value is not None and upper_value is not None else None)
        rv = None
        right = None
    else:
        right = _operand_series(node["right"], frame, cache)
        lv, rv = _item(left, index), _item(right, index)
        lower_value = upper_value = None
    previous_left = _item(left, index - 1) if index > 0 and isinstance(left, pd.Series) else None
    previous_right = (_item(right, index - 1)
                      if index > 0 and op not in {"between", "outside"} and
                      isinstance(right, pd.Series) else None)
    requires_previous = op in {"crosses_above", "crosses_below"}
    crossed_offsets = []
    cross_unknown = False
    if requires_previous:
        lookback = node.get("lookback", 1)
        first_pair = max(1, index - lookback + 1)
        for current_index in range(first_pair, index + 1):
            left_now, right_now = _item(left, current_index), _item(right, current_index)
            left_before = _item(left, current_index - 1)
            right_before = _item(right, current_index - 1)
            if None in (left_now, right_now, left_before, right_before):
                cross_unknown = True
                continue
            crossed = ((left_before <= right_before and left_now > right_now)
                       if op == "crosses_above" else
                       (left_before >= right_before and left_now < right_now))
            if crossed:
                crossed_offsets.append(index - current_index)
        if crossed_offsets:
            state, reason = "PASS", None
        elif cross_unknown or first_pair > index:
            state, reason = "UNKNOWN_DATA", "MISSING_OR_WARMUP_INPUT"
        else:
            state, reason = "FAIL", None
    elif op in {"between", "outside"}:
        if lv is None or lower_value is None or upper_value is None:
            state, reason = "UNKNOWN_DATA", "MISSING_OR_WARMUP_INPUT"
        elif lower_value > upper_value:
            state, reason = "UNKNOWN_DATA", "INVALID_RANGE_BOUND_ORDER"
        else:
            passed = (lower_value <= lv <= upper_value if op == "between"
                      else lv < lower_value or lv > upper_value)
            state, reason = ("PASS", None) if passed else ("FAIL", None)
    elif lv is None or rv is None:
        state, reason = "UNKNOWN_DATA", "MISSING_OR_WARMUP_INPUT"
    else:
        if op == "gt": passed = lv > rv
        elif op == "gte": passed = lv >= rv
        elif op == "lt": passed = lv < rv
        elif op == "lte": passed = lv <= rv
        elif op == "eq": passed = lv == rv
        elif op == "ne": passed = lv != rv
        else:
            raise ValueError(f"Unsupported compiled operation: {op}")
        state, reason = ("PASS", None) if passed else ("FAIL", None)
    detail = {"id": node["id"], "op": op, "status": state,
              "left": node["left"], "right": node["right"],
              "left_value": lv,
              "right_value": right_value if op in {"between", "outside"} else rv,
              "previous_left_value": previous_left,
              "previous_right_value": previous_right, "reason": reason}
    if requires_previous and node.get("lookback", 1) > 1:
        detail["lookback"] = node["lookback"]
        detail["crossed_session_offsets"] = crossed_offsets
    return state, detail


def _condition_result(node: dict, frame: pd.DataFrame, index: int,
                      cache: dict[str, pd.Series | float] | None = None) -> tuple[str, list[dict]]:
    if cache is None:
        cache = {}
    if "not" in node:
        child_state, child_details = _condition_result(node["not"], frame, index, cache)
        state = {"PASS": "FAIL", "FAIL": "PASS", "UNKNOWN_DATA": "UNKNOWN_DATA"}[child_state]
        return state, [{"group": "not", "status": state}, *child_details]
    if "all" not in node and "any" not in node:
        state, detail = _leaf_result(node, frame, index, cache)
        return state, [detail]
    key = "all" if "all" in node else "any"
    evaluated = [_condition_result(child, frame, index, cache) for child in node[key]]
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
    if "not" in node:
        return [{"group": "not", "status": "UNKNOWN_DATA"},
                *_not_evaluated_details(node["not"])]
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
    if "pct_change" in operand:
        field = operand["pct_change"]["field"]
        spec = INDICATOR_SPECS.get(field)
        return (spec["warmup"] if spec else 1) + operand["pct_change"]["period"]
    if "pct_distance" in operand:
        fields = operand["pct_distance"]
        return max((INDICATOR_SPECS.get(field, {}).get("warmup", 1)
                    for field in (fields["field"], fields["reference"])), default=1)
    spec = INDICATOR_SPECS.get(operand["field"])
    return (spec["warmup"] if spec else 1) + offset


def _required_warmup(node: dict) -> int:
    if "not" in node:
        return _required_warmup(node["not"])
    if "all" in node or "any" in node:
        return max((_required_warmup(child) for child in node.get("all", node.get("any", []))), default=1)
    right_operands = (node["right"]["range"] if node["op"] in {"between", "outside"}
                      else [node["right"]])
    extra = node.get("lookback", 1) if node["op"] in {"crosses_above", "crosses_below"} else 0
    return max(_operand_warmup(node["left"]),
               *(_operand_warmup(operand) for operand in right_operands)) + extra


def _requires_session_sequence(node: dict) -> bool:
    if "not" in node:
        return _requires_session_sequence(node["not"])
    if "all" in node or "any" in node:
        return any(_requires_session_sequence(child) for child in node.get("all", node.get("any", [])))
    if node["op"] in {"crosses_above", "crosses_below"}:
        return True
    operands = (node["left"], *(node["right"]["range"] if node["op"] in {"between", "outside"}
                                else [node["right"]]))
    return any("rolling" in operand or operand.get("offset", 0) > 0 or
               "pct_change" in operand or
               any(INDICATOR_SPECS.get(field, {}).get("session_required", False)
                   for field in operand_fields(operand))
               for operand in operands)


def _uses_volume(node: dict) -> bool:
    if "not" in node:
        return _uses_volume(node["not"])
    if "all" in node or "any" in node:
        return any(_uses_volume(child) for child in node.get("all", node.get("any", [])))
    return any(operand.get("field") == "Volume" or
               any(field == "Volume" or INDICATOR_SPECS.get(field, {}).get("volume_required", False)
                   for field in operand_fields(operand))
               for operand in (node["left"], *(node["right"]["range"] if node["op"] in {"between", "outside"}
                                                else [node["right"]])))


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
            "indicator_values": json.dumps(
                {field: None for field, spec in INDICATOR_SPECS.items() if spec["serialize"]},
                sort_keys=True, allow_nan=False),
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
        frame = add_indicators(history.frame, legacy_relative_volume_zero_denominator=False)
        matching = frame.index[frame.Date.eq(cutoff)] if not frame.empty else []
        if len(matching) != 1:
            rows.append(_result_row(symbol=path.stem, profile=profile, cutoff=cutoff_session,
                status="UNKNOWN_DATA", history=history, required=required,
                company_name=names.get(canon), extra_reason=["CUTOFF_SESSION_NOT_UNIQUELY_ALIGNED"]))
            continue
        index = int(matching[0])
        condition_state, details = _condition_result(compiled, frame, index, {})
        if condition_state == "UNKNOWN_DATA":
            status = "UNKNOWN_DATA"
        else:
            status = "MATCHED" if condition_state == "PASS" else "NOT_MATCHED"
        output = _result_row(symbol=path.stem, profile=profile, cutoff=cutoff_session,
            status=status, history=history, required=required, company_name=names.get(canon))
        indicator_fields = [field for field, spec in INDICATOR_SPECS.items()
                            if spec["serialize"]]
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
    code_paths.append(NSE_DIR / "indicators.py")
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
