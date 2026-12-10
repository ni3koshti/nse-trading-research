"""Constrained condition compiler; only validated operations can be evaluated."""
from __future__ import annotations

from .config import validate_condition


def compile_conditions(condition: dict) -> dict:
    """Return a validated immutable-by-convention instruction tree."""
    return validate_condition(condition)

