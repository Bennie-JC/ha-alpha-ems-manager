"""Pure tariff-gate state: regime, status and safe behaviour of a plan window.

No Home Assistant imports and no clock. The caller passes the window's quarter
starts, the statutory field statuses per local date and the assessment outcome;
this module only derives words and counts from them. The state carries ids,
statuses, counts and reasons, never installation data. Nothing here feeds the
LP: ``ems_bridge`` keeps its own truncation and arbitrage block.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from typing import Literal

from .rule_status import FieldStatus
from .rules import DUTCH_RULES, RuleSet, netting_active_at

Regime = Literal["netting_2026", "post_netting_2027"]
TariffStatus = Literal["confirmed", "assumed", "announced", "missing"]
SafeBehaviour = Literal["none", "truncate_horizon", "block_arbitrage"]

REGIME_NETTING: Regime = "netting_2026"
REGIME_POST_NETTING: Regime = "post_netting_2027"


def regime_of(local_date: date) -> Regime:
    """Tariff regime of a local date (netting before 2027-01-01)."""
    return (
        REGIME_NETTING
        if netting_active_at(local_date, DUTCH_RULES)
        else REGIME_POST_NETTING
    )


# Worst last; a presentation order only.
_STATUS_ORDER: tuple[TariffStatus, ...] = (
    "confirmed",
    "assumed",
    "announced",
    "missing",
)
_STEP = timedelta(minutes=15)
_PROFILE_REASON = "unconfirmed_supplier_profile"


@dataclass(frozen=True)
class TariffGateState:
    """Derived state of the tariff gate over one plan window."""

    window_start: datetime
    window_end: datetime
    regime_start: Regime
    regime_end: Regime
    tariff_status: TariffStatus
    blocked_steps: int
    reasons: tuple[str, ...]
    safe_behaviour: SafeBehaviour
    # Leading confirmed quarters of the window, as given to build_tariff_gate.
    confirmed_steps: int | None = None
    # Local date of the first blocked plan step; None when nothing is blocked.
    first_blocked_date: date | None = None


def _field_status(state: str) -> TariffStatus:
    # An override is a value the owner entered: it counts as confirmed.
    if state in ("confirmed", "override"):
        return "confirmed"
    if state == "announced":
        return "announced"
    return "missing"


def _profile_status(reasons: Sequence[str]) -> TariffStatus:
    # Any unconfirmed supplier profile reason blocks arbitrage, so it never
    # reads as a softer status than "missing".
    for reason in reasons:
        if reason in (_PROFILE_REASON, "no_supplier_profile") or reason.startswith(
            _PROFILE_REASON + ":"
        ):
            return "missing"
    return "confirmed"


def _worst(statuses: Sequence[TariffStatus]) -> TariffStatus:
    return max(statuses, key=_STATUS_ORDER.index, default="confirmed")


def _safe_behaviour(
    window_steps: int,
    blocked_count: int,
    confirmed_steps: int | None,
    tariffs_confirmed: bool,
) -> SafeBehaviour:
    if tariffs_confirmed and blocked_count == 0:
        return "none"
    if confirmed_steps is not None and confirmed_steps < window_steps:
        return "truncate_horizon"
    return "block_arbitrage"


def build_tariff_gate(
    plan_starts: Sequence[datetime],
    tz: tzinfo,
    rule_statuses_by_date: Mapping[date, Sequence[FieldStatus]],
    reasons: Sequence[str],
    blocked: Sequence[bool],
    global_block: bool,
    confirmed_steps: int | None,
    tariffs_confirmed: bool,
    rules: RuleSet = DUTCH_RULES,
) -> TariffGateState | None:
    """The gate state of a window, or None for an empty window."""
    if not plan_starts:
        return None
    dates = [s.astimezone(tz).date() for s in plan_starts]
    statuses = [
        _field_status(f.status)
        for d in dict.fromkeys(dates)
        for f in rule_statuses_by_date.get(d, ())
    ]
    statuses.append(_profile_status(reasons))
    blocked_count = sum(1 for b in blocked if b)
    if global_block:
        blocked_count = max(blocked_count, len(plan_starts))
    first_blocked = dates[0] if global_block else None
    if first_blocked is None:
        first_blocked = next(
            (d for d, b in zip(dates, blocked, strict=False) if b), None
        )
    return TariffGateState(
        window_start=plan_starts[0],
        window_end=plan_starts[-1] + _STEP,
        regime_start=_regime(dates[0], rules),
        regime_end=_regime(dates[-1], rules),
        tariff_status=_worst(statuses),
        blocked_steps=blocked_count,
        reasons=tuple(sorted(set(reasons))),
        safe_behaviour=_safe_behaviour(
            len(plan_starts), blocked_count, confirmed_steps, tariffs_confirmed
        ),
        confirmed_steps=confirmed_steps,
        first_blocked_date=first_blocked,
    )


def _regime(local_date: date, rules: RuleSet) -> Regime:
    return (
        REGIME_NETTING if netting_active_at(local_date, rules) else REGIME_POST_NETTING
    )
