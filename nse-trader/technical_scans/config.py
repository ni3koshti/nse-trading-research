"""Strict JSON scan-profile loading and validation (no executable expressions)."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

from indicators import INDICATOR_SPECS


class ScanConfigError(ValueError):
    pass


ROOT_KEYS = {"schema_version", "name", "version", "evaluation", "minimum_valid_observations",
             "zero_volume_policy", "conditions"}
OPS = {"gt", "gte", "lt", "lte", "eq", "ne", "between", "outside",
       "crosses_above", "crosses_below"}
FIELDS = {"Open", "High", "Low", "Close", "Volume", *INDICATOR_SPECS}
ROLLING_FIELDS = {"Open", "High", "Low", "Close", "Volume"}
MAX_CONDITION_DEPTH = 8
MAX_CONDITION_COUNT = 100
MAX_OFFSET = 2520
MAX_WINDOW = 2520
MAX_PROFILE_BYTES = 1_000_000


def _exact_keys(obj: dict, required: set[str], optional: set[str], where: str) -> None:
    missing = required - obj.keys()
    extra = obj.keys() - required - optional
    if missing or extra:
        raise ScanConfigError(f"{where}: missing={sorted(missing)}, unsupported={sorted(extra)}")


def _number(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ScanConfigError(f"{where} must be numeric")
    try:
        result = float(value)
    except (OverflowError, ValueError):
        raise ScanConfigError(f"{where} must be finite") from None
    if not math.isfinite(result):
        raise ScanConfigError(f"{where} must be finite")
    return result


def validate_operand(value: Any, where: str = "operand") -> dict:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return {"literal": _number(value, where)}
    if not isinstance(value, dict):
        raise ScanConfigError(f"{where}: expected a numeric literal or operand object")
    if "literal" in value:
        _exact_keys(value, {"literal"}, set(), where)
        return {"literal": _number(value["literal"], f"{where}.literal")}
    if "pct_change" in value:
        _exact_keys(value, {"pct_change"}, set(), where)
        change = value["pct_change"]
        if not isinstance(change, dict):
            raise ScanConfigError(f"{where}.pct_change must be an object")
        _exact_keys(change, {"field", "period"}, set(), f"{where}.pct_change")
        field, period = change["field"], change["period"]
        if not isinstance(field, str) or field not in FIELDS:
            raise ScanConfigError(f"{where}.pct_change.field: unsupported field {field!r}")
        if not isinstance(period, int) or isinstance(period, bool) or not 1 <= period <= MAX_OFFSET:
            raise ScanConfigError(f"{where}.pct_change.period must be an integer from 1 to {MAX_OFFSET}")
        return {"pct_change": {"field": field, "period": period}}
    if "pct_distance" in value:
        _exact_keys(value, {"pct_distance"}, set(), where)
        distance = value["pct_distance"]
        if not isinstance(distance, dict):
            raise ScanConfigError(f"{where}.pct_distance must be an object")
        _exact_keys(distance, {"field", "reference"}, set(), f"{where}.pct_distance")
        for key in ("field", "reference"):
            field = distance[key]
            if not isinstance(field, str) or field not in FIELDS:
                raise ScanConfigError(f"{where}.pct_distance.{key}: unsupported field {field!r}")
        return {"pct_distance": {"field": distance["field"],
                                 "reference": distance["reference"]}}
    if "field" in value:
        if "rolling" in value:
            _exact_keys(value, {"rolling", "field", "window"}, {"offset"}, where)
            if (not isinstance(value["rolling"], str) or value["rolling"] not in {"max", "min"}
                    or not isinstance(value["field"], str) or value["field"] not in ROLLING_FIELDS):
                raise ScanConfigError(f"{where}: rolling supports max/min over OHLCV fields only")
            window, offset = value["window"], value.get("offset", 0)
            if not isinstance(window, int) or isinstance(window, bool) or not 1 <= window <= MAX_WINDOW:
                raise ScanConfigError(f"{where}.window must be an integer from 1 to {MAX_WINDOW}")
            if not isinstance(offset, int) or isinstance(offset, bool) or not 0 <= offset <= MAX_OFFSET:
                raise ScanConfigError(f"{where}.offset must be an integer from 0 to {MAX_OFFSET}")
            return {"rolling": value["rolling"], "field": value["field"],
                    "window": window, "offset": offset}
        _exact_keys(value, {"field"}, {"offset"}, where)
        if not isinstance(value["field"], str) or value["field"] not in FIELDS:
            raise ScanConfigError(f"{where}: unsupported field {value['field']!r}")
        offset = value.get("offset", 0)
        if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0 or offset > MAX_OFFSET:
            raise ScanConfigError(f"{where}.offset must be an integer from 0 to {MAX_OFFSET}")
        return {"field": value["field"], "offset": offset}
    raise ScanConfigError(f"{where}: operand must contain field, rolling, or literal")


def validate_condition(node: Any, path: str = "conditions", *, depth: int = 1,
                       count: list[int] | None = None, ids: set[str] | None = None) -> dict:
    if count is None: count = [0]
    if ids is None: ids = set()
    if depth > MAX_CONDITION_DEPTH:
        raise ScanConfigError(f"{path}: condition tree exceeds depth {MAX_CONDITION_DEPTH}")
    if not isinstance(node, dict):
        raise ScanConfigError(f"{path}: condition must be an object")
    groups = [key for key in ("all", "any") if key in node]
    if groups:
        _exact_keys(node, {groups[0]}, set(), path)
        children = node[groups[0]]
        if not isinstance(children, list) or not children:
            raise ScanConfigError(f"{path}.{groups[0]} must be a non-empty list")
        return {groups[0]: [validate_condition(child, f"{path}.{groups[0]}[{i}]",
                                               depth=depth + 1, count=count, ids=ids)
                            for i, child in enumerate(children)]}
    if "not" in node:
        _exact_keys(node, {"not"}, set(), path)
        return {"not": validate_condition(node["not"], f"{path}.not",
                                           depth=depth + 1, count=count, ids=ids)}
    count[0] += 1
    if count[0] > MAX_CONDITION_COUNT:
        raise ScanConfigError(f"{path}: condition count exceeds {MAX_CONDITION_COUNT}")
    if "op" not in node:
        _exact_keys(node, {"id", "op", "left", "right"}, set(), path)
    if not isinstance(node["op"], str) or node["op"] not in OPS:
        raise ScanConfigError(f"{path}.op is unsupported")
    cross = node["op"] in {"crosses_above", "crosses_below"}
    _exact_keys(node, {"id", "op", "left", "right"}, {"lookback"} if cross else set(), path)
    if not isinstance(node["id"], str) or not node["id"].strip():
        raise ScanConfigError(f"{path}.id must be a non-empty string")
    if node["id"] in ids:
        raise ScanConfigError(f"{path}.id must be unique: {node['id']!r}")
    ids.add(node["id"])
    left = validate_operand(node["left"], f"{path}.left")
    if node["op"] in {"between", "outside"}:
        bounds = node["right"]
        if not isinstance(bounds, dict):
            raise ScanConfigError(f"{path}.right must contain a two-operand range")
        _exact_keys(bounds, {"range"}, set(), f"{path}.right")
        if not isinstance(bounds["range"], list) or len(bounds["range"]) != 2:
            raise ScanConfigError(f"{path}.right.range must contain [lower, upper]")
        lower = validate_operand(bounds["range"][0], f"{path}.right.range[0]")
        upper = validate_operand(bounds["range"][1], f"{path}.right.range[1]")
        if ("literal" in lower and "literal" in upper and
                lower["literal"] > upper["literal"]):
            raise ScanConfigError(f"{path}.right.range lower bound exceeds upper bound")
        right = {"range": [lower, upper]}
    else:
        right = validate_operand(node["right"], f"{path}.right")
    if cross and ("literal" in left or "literal" in right):
        raise ScanConfigError(f"{path}: crossovers require two time-varying operands")
    result = {"id": node["id"], "op": node["op"], "left": left, "right": right}
    if cross and "lookback" in node:
        lookback = node["lookback"]
        if not isinstance(lookback, int) or isinstance(lookback, bool) or not 1 <= lookback <= MAX_OFFSET:
            raise ScanConfigError(f"{path}.lookback must be an integer from 1 to {MAX_OFFSET}")
        result["lookback"] = lookback
    return result


def validate_profile(profile: Any) -> dict:
    if not isinstance(profile, dict):
        raise ScanConfigError("Profile root must be an object")
    _exact_keys(profile, ROOT_KEYS, set(), "profile")
    if profile["schema_version"] != 1:
        raise ScanConfigError("Only scan profile schema_version 1 is supported")
    if isinstance(profile["schema_version"], bool) or not isinstance(profile["schema_version"], int):
        raise ScanConfigError("schema_version must be integer 1")
    for name in ("name", "version"):
        if not isinstance(profile[name], str) or not profile[name].strip():
            raise ScanConfigError(f"profile.{name} must be a non-empty string")
    evaluation = profile["evaluation"]
    if not isinstance(evaluation, dict):
        raise ScanConfigError("profile.evaluation must be an object")
    _exact_keys(evaluation, {"mode"}, {"cutoff_session"}, "profile.evaluation")
    if not isinstance(evaluation["mode"], str) or evaluation["mode"] != "completed_session":
        raise ScanConfigError("Only completed_session evaluation is supported")
    cutoff = evaluation.get("cutoff_session")
    if cutoff is not None:
        try:
            from datetime import date
            if not isinstance(cutoff, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", cutoff):
                raise ValueError
            date.fromisoformat(cutoff)
        except (TypeError, ValueError):
            raise ScanConfigError("cutoff_session must be YYYY-MM-DD") from None
    minimum = profile.get("minimum_valid_observations")
    if not isinstance(minimum, int) or isinstance(minimum, bool) or not 2 <= minimum <= 20000:
        raise ScanConfigError("minimum_valid_observations must be an integer from 2 to 20000")
    zero_policy = profile.get("zero_volume_policy")
    if not isinstance(zero_policy, str) or zero_policy not in {"reject", "allow_price_only"}:
        raise ScanConfigError("zero_volume_policy must be reject or allow_price_only")
    conditions = validate_condition(profile["conditions"])
    volume_confirmed = _uses_volume(conditions)
    if volume_confirmed and zero_policy == "allow_price_only":
        raise ScanConfigError("Volume-confirmed profiles cannot allow zero-volume cutoff bars")
    return {"schema_version": 1, "name": profile["name"].strip(),
            "version": profile["version"].strip(),
            "evaluation": dict(evaluation),
            "minimum_valid_observations": minimum,
            "zero_volume_policy": zero_policy,
            "conditions": conditions}


def _uses_volume(node: dict) -> bool:
    if "all" in node or "any" in node:
        return any(_uses_volume(child) for child in node.get("all", node.get("any", [])))
    if "not" in node:
        return _uses_volume(node["not"])
    for operand in (node["left"], node["right"]):
        if any(field == "Volume" or INDICATOR_SPECS.get(field, {}).get("volume_required", False)
               for field in operand_fields(operand)):
            return True
    return False


def operand_fields(operand: dict) -> tuple[str, ...]:
    if "field" in operand:
        return (operand["field"],)
    if "rolling" in operand:
        return (operand["field"],)
    if "pct_change" in operand:
        return (operand["pct_change"]["field"],)
    if "pct_distance" in operand:
        return (operand["pct_distance"]["field"], operand["pct_distance"]["reference"])
    if "range" in operand:
        return tuple(field for bound in operand["range"] for field in operand_fields(bound))
    return ()


def _object_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ScanConfigError(f"Duplicate JSON key: {key!r}")
        result[key] = value
    return result


def _reject_constant(value: str):
    raise ScanConfigError(f"Non-finite JSON number is forbidden: {value}")


def load_profile(path: str | Path) -> dict:
    try:
        path = Path(path)
        if path.stat().st_size > MAX_PROFILE_BYTES:
            raise ScanConfigError(f"Profile exceeds {MAX_PROFILE_BYTES} bytes")
        raw = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_object_pairs,
                         parse_constant=_reject_constant)
    except (OSError, json.JSONDecodeError) as exc:
        raise ScanConfigError(f"Cannot read JSON profile {path}: {exc}") from exc
    return validate_profile(raw)

