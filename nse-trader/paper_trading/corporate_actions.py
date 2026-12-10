"""Verified, as-of corporate-action adjustments for indicator-only bars.

Synthetic unit-test actions are not NSE records. Raw execution bars are never
mutated by these functions.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from typing import Iterable, Mapping
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


COMPLEX_ACTIONS = frozenset({"RIGHTS", "MERGER", "DEMERGER", "OTHER"})
SUPPORTED_ACTIONS = frozenset({"SPLIT", "BONUS", "DIVIDEND"})


class CorporateActionReviewError(ValueError):
    pass


@dataclass(frozen=True)
class CorporateAction:
    action_id: str
    symbol: str
    action_type: str
    announcement_date: str
    ex_date: str
    source: str
    approved_at: str | None = None
    # Public-availability evidence; ISO timestamp must include an explicit
    # UTC offset. Date-only announcements are conservatively available from
    # the next NSE session, never at the announcement-date close.
    public_announcement_at: str | None = None
    public_announcement_timezone: str | None = None
    official_source_reference: str | None = None
    official_source_sha256: str | None = None
    official_source_metadata_path: str | None = None
    reviewer: str | None = None
    reviewed_at: str | None = None
    # SPLIT/BONUS: new_shares and old_shares represent the post/pre share ratio.
    new_shares: Decimal | None = None
    old_shares: Decimal | None = None
    # DIVIDEND: rupees per share and an official previous close, both verified.
    cash_amount: Decimal | None = None
    verified_previous_close: Decimal | None = None
    # Optional for legacy pending records; required before adjustment/approval.
    isin: str | None = None
    fin_instrm_id: int | None = None
    source_record_id: str | None = None


@dataclass(frozen=True)
class CorporateActionCoverage:
    """Deprecated value shape retained for migration; never grants eligibility."""
    symbol: str
    from_date: str
    through_date: str
    source: str
    verified_at: str
    status: str


def dividend_adjustment_factor(previous_close: Decimal, dividend: Decimal) -> Decimal:
    """Documented cash-dividend price-continuity factor (no volume factor)."""
    previous_close, dividend = Decimal(previous_close), Decimal(dividend)
    if previous_close <= 0 or dividend < 0 or dividend >= previous_close:
        raise ValueError("Dividend and verified previous close must yield a positive factor")
    return (previous_close - dividend) / previous_close


def _validate_action(action: CorporateAction) -> None:
    if action.action_type in COMPLEX_ACTIONS:
        raise CorporateActionReviewError(f"{action.action_type} requires manual review; no adjustment applied")
    if action.action_type not in SUPPORTED_ACTIONS:
        raise CorporateActionReviewError(f"Unsupported action type: {action.action_type}")
    import re
    if (not action.isin or not re.fullmatch(r"IN[A-Z0-9]{10}", action.isin)
            or not isinstance(action.fin_instrm_id, int) or action.fin_instrm_id <= 0
            or not action.source_record_id):
        raise CorporateActionReviewError(f"Action {action.action_id} lacks verified security/source identity")
    if not action.source.strip() or not action.approved_at:
        raise CorporateActionReviewError(f"Action {action.action_id} is missing approved terms or source")
    if (not action.official_source_reference or not action.official_source_sha256
            or len(action.official_source_sha256) != 64
            or any(c not in "0123456789abcdef" for c in action.official_source_sha256.lower())
            or not action.official_source_metadata_path or not action.reviewer or not action.reviewed_at):
        raise CorporateActionReviewError(f"Action {action.action_id} lacks source-file and review provenance")
    for label, stamp in (("approved_at", action.approved_at), ("reviewed_at", action.reviewed_at)):
        try:
            parsed = datetime.fromisoformat(stamp)
        except (TypeError, ValueError):
            raise CorporateActionReviewError(f"Action {action.action_id} has an invalid {label}") from None
        if parsed.tzinfo is None:
            raise CorporateActionReviewError(f"Action {action.action_id} {label} must include timezone")
    if date.fromisoformat(action.announcement_date) > date.fromisoformat(action.ex_date):
        # Announcement may legitimately occur after ex-date. It cannot inform
        # prior signals; as-of construction excludes it until announcement.
        pass
    if action.action_type in {"SPLIT", "BONUS"}:
        if not action.new_shares or not action.old_shares or action.new_shares <= 0 or action.old_shares <= 0:
            raise CorporateActionReviewError(f"Action {action.action_id} lacks a verified share ratio")
    if action.action_type == "DIVIDEND":
        if action.cash_amount is None or action.verified_previous_close is None:
            raise CorporateActionReviewError(f"Action {action.action_id} lacks verified dividend terms")
        dividend_adjustment_factor(action.verified_previous_close, action.cash_amount)


def apply_as_of_adjustments(raw_bars: Iterable[Mapping], actions: Iterable[CorporateAction],
                            *, as_of_date: str, symbol: str | None = None) -> list[dict]:
    """Return a copy adjusted to the share/price basis effective on as-of date.

    Only actions whose ex-date and public announcement date are both no later
    than ``as_of_date`` apply. For each action, earlier OHLC values are scaled;
    earlier volume is scaled only for split/bonus share-count changes. No
    factors are inferred from observed price gaps.
    """
    asof = date.fromisoformat(as_of_date)
    bars = [dict(row) for row in raw_bars
            if date.fromisoformat(str(row["date"])[:10]) <= asof]
    normalized = []
    seen_economic_actions: set[tuple[str, str, str]] = set()
    candidate_actions = [action for action in actions if not symbol or action.symbol == symbol]
    for action in candidate_actions:
        duplicate_key = (action.symbol, action.action_type, action.ex_date)
        if duplicate_key in seen_economic_actions:
            raise CorporateActionReviewError(
                f"Duplicate/conflicting {action.action_type} records for {action.symbol} on {action.ex_date}")
        seen_economic_actions.add(duplicate_key)
    for action in candidate_actions:
        announcement = date.fromisoformat(action.announcement_date)
        ex_date = date.fromisoformat(action.ex_date)
        # Close-date cutoff: after-close announcements cannot affect that
        # session. If timestamp is absent/unreliable, only apply beginning
        # with the next NSE session; date-only is intentionally fail-closed.
        if action.public_announcement_at:
            public_at = datetime.fromisoformat(action.public_announcement_at)
            if public_at.tzinfo is None or not action.public_announcement_timezone:
                raise CorporateActionReviewError("Public announcement timestamp must include timezone")
            try:
                declared_zone = ZoneInfo(action.public_announcement_timezone)
            except ZoneInfoNotFoundError:
                raise CorporateActionReviewError("Unknown public announcement timezone") from None
            if public_at.utcoffset() != public_at.astimezone(declared_zone).utcoffset():
                raise CorporateActionReviewError("Announcement timestamp offset conflicts with its timezone")
            market_zone = ZoneInfo("Asia/Kolkata")
            public_at_local = public_at.astimezone(market_zone)
            if public_at_local.date() < announcement:
                raise CorporateActionReviewError("Public announcement timestamp predates its announcement date")
            # NSE cash market close used as the latest signal information
            # cutoff. Posts later than 15:30 IST belong to the next session.
            cutoff = datetime.combine(asof, time(15, 30), tzinfo=market_zone)
            available = public_at_local <= cutoff
        else:
            available = announcement < asof
        if not available or ex_date > asof:
            continue
        _validate_action(action)
        affected = [row for row in bars if date.fromisoformat(str(row["date"])[:10]) < ex_date]
        if any(row.get("isin") != action.isin or row.get("fin_instrm_id") != action.fin_instrm_id
               for row in affected):
            raise CorporateActionReviewError(
                f"Action {action.action_id} identity differs from one or more affected raw bars")
        normalized.append((ex_date, action))
    for ex_date, action in sorted(normalized, key=lambda item: (item[0], item[1].action_id)):
        if action.action_type in {"SPLIT", "BONUS"}:
            share_multiplier = Decimal(action.new_shares) / Decimal(action.old_shares)
            price_factor, volume_factor = Decimal(1) / share_multiplier, share_multiplier
        else:
            price_factor = dividend_adjustment_factor(action.verified_previous_close, action.cash_amount)
            volume_factor = Decimal(1)
        for row in bars:
            if date.fromisoformat(str(row["date"])[:10]) < ex_date:
                for field in ("open", "high", "low", "close"):
                    row[field] = Decimal(str(row[field])) * price_factor
                if action.action_type in {"SPLIT", "BONUS"} and "volume" in row:
                    row["volume"] = Decimal(str(row["volume"])) * volume_factor
                row.setdefault("applied_action_ids", []).append(action.action_id)
    return bars


def position_adjustment(action: CorporateAction, quantity: Decimal, entry_price: Decimal,
                        stop_price: Decimal) -> dict:
    """Represent mechanical per-share/quantity changes; flag fractional shares."""
    _validate_action(action)
    quantity, entry_price, stop_price = map(Decimal, (quantity, entry_price, stop_price))
    if action.action_type not in {"SPLIT", "BONUS"}:
        return {"quantity": quantity, "entry_price": entry_price, "stop_price": stop_price,
                "fractional_quantity": quantity != quantity.to_integral_value(),
                "requires_manual_review": action.action_type != "DIVIDEND"}
    multiplier = Decimal(action.new_shares) / Decimal(action.old_shares)
    adjusted_quantity = quantity * multiplier
    return {"quantity": adjusted_quantity, "entry_price": entry_price / multiplier,
            "stop_price": stop_price / multiplier,
            "fractional_quantity": adjusted_quantity != adjusted_quantity.to_integral_value(),
            "requires_manual_review": adjusted_quantity != adjusted_quantity.to_integral_value()}


def dividend_receivable(action: CorporateAction, quantity: Decimal) -> dict:
    """Return a separate gross entitlement; payment/tax handling stays unresolved."""
    _validate_action(action)
    if action.action_type != "DIVIDEND":
        raise ValueError("Dividend receivable requires a DIVIDEND action")
    quantity = Decimal(quantity)
    if quantity < 0:
        raise ValueError("Position quantity cannot be negative")
    return {"action_id": action.action_id, "symbol": action.symbol,
            "entitlement_date": action.ex_date, "quantity": quantity,
            "gross_receivable": quantity * Decimal(action.cash_amount),
            "payment_date": None, "tax_deducted": None,
            "status": "ENTITLEMENT_RECORDED_PAYMENT_UNCONFIRMED"}


def check_signal_eligibility(data_root: str, *, symbol: str, as_of_date: str,
                             minimum_sessions: int = 252) -> tuple[bool, tuple[str, ...]]:
    """Derive eligibility only from persisted source-backed evidence.

    Caller-supplied rows, coverage objects, hashes and verification booleans
    are deliberately no longer accepted.
    """
    from .provenance import signal_eligibility
    result = signal_eligibility(data_root, symbol, as_of_date=as_of_date,
                                minimum_sessions=minimum_sessions)
    return result.eligible, result.reasons
