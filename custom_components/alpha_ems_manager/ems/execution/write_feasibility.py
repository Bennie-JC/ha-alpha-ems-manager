"""Write-budget feasibility of the planned holds (pure, shadow only).

No Home Assistant import, no I/O, no clock: ``assess`` replays the hold gate of
the execution layer (``backup_reserve.py`` and the hold-skip decision in the
coordinator) over the holds of a plan and reports which ones the writer could
not carry out. Every gate constant is read from ``backup_reserve``; nothing is
copied here. Nothing consumes the result for steering: the plan, the budgets
and all writes stay as they are.

Gate order per hold, as in the live gate: daily budget (reserved restore and
charge-protect slots, last slot only for a worthy hold), then the minimum
benefit, then the minimum number of quarters. The minimum write interval
delays a write; a hold whose window ends before the interval allows its write
is infeasible as ``hold_interval_blocked`` (the live gate records no skip for
this case).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from ...backup_reserve import (
    financial_plan_slots,
    would_be_worthy,
    write_gate_rules,
)
from .financial_reserve_target import HOLD_EPSILON_KW, _instant, _is_hold, _number

REASON_BUDGET_SPENT = "hold_budget_spent"
REASON_LAST_SLOT_RESERVED = "hold_last_slot_reserved"
REASON_BELOW_MIN_BENEFIT = "hold_below_min_benefit"
REASON_TOO_SHORT = "hold_too_short"
REASON_INTERVAL_BLOCKED = "hold_interval_blocked"
REASON_BENEFIT_UNKNOWN = "hold_benefit_unknown"

_QUARTER_S = 15 * 60.0


@dataclass(frozen=True)
class PlannedHold:
    """One hold window of the plan (UTC epoch seconds)."""

    start_ts: float
    window_s: float
    benefit_eur: float | None = None
    hold_value_eur: float | None = None
    protects_charge: bool = False


@dataclass(frozen=True)
class AssessConfig:
    """Inputs the plan does not carry."""

    hold_value_worthy: bool = False
    #: End of the budget day (next local midnight, epoch s); None: 24 h horizon.
    day_end_ts: float | None = None
    #: Seconds before the first hold start since the last write; None unknown.
    seconds_since_last_write: float | None = None
    #: Reassert writes already used today (they share the raise cap).
    reasserts_used_today: int = 0
    now_ts: float = 0.0


@dataclass(frozen=True)
class HoldVerdict:
    start_ts: float
    feasible: bool
    reason: str | None


@dataclass(frozen=True)
class FeasibilityResult:
    verdicts: tuple[HoldVerdict, ...]
    writes_needed: int
    writes_used_today: int

    @property
    def infeasible(self) -> tuple[HoldVerdict, ...]:
        return tuple(v for v in self.verdicts if not v.feasible)

    @property
    def feasible(self) -> bool:
        return not self.infeasible

    def to_dict(self) -> dict[str, Any]:
        by_reason: dict[str, int] = {}
        for v in self.infeasible:
            by_reason[str(v.reason)] = by_reason.get(str(v.reason), 0) + 1
        return {
            "available": True,
            "holds_planned": len(self.verdicts),
            "writes_needed": self.writes_needed,
            "writes_used_today": self.writes_used_today,
            "feasible": self.feasible,
            "infeasible_total": len(self.infeasible),
            "infeasible_by_reason": by_reason,
            "infeasible": [
                {"start_ts": v.start_ts, "reason": v.reason} for v in self.infeasible
            ],
        }


def _known(value: Any) -> float | None:
    """A finite number as float; bool, NaN, inf and non-numbers are unknown."""
    if (
        isinstance(value, float | int)
        and not isinstance(value, bool)
        and math.isfinite(value)
    ):
        return float(value)
    return None


def hold_gate_benefit_choices(plan: Any, holding: Any) -> dict[str, float | None]:
    """The plan benefit, the holding value and the two gate choices.

    ``legacy_eur`` is the plan benefit, else the holding value. ``candidate_eur``
    is the holding value when the plan benefit is exactly 0.0 and the holding
    value is finite and greater, else the legacy choice.
    """
    plan_eur = _known(plan)
    holding_eur = _known(holding)
    legacy = plan_eur if plan_eur is not None else holding_eur
    candidate = legacy
    if (
        plan_eur is not None
        and plan_eur == 0.0
        and holding_eur is not None
        and holding_eur > plan_eur
    ):
        candidate = holding_eur
    return {
        "plan_benefit_eur": plan_eur,
        "holding_value_eur": holding_eur,
        "legacy_eur": legacy,
        "candidate_eur": candidate,
    }


def _gate_benefit(hold: PlannedHold, hold_value_worthy: bool = False) -> float | None:
    """Benefit the writer's gate judges: the plan benefit, else the holding figure.

    With ``hold_value_worthy`` a zero plan benefit yields to a greater holding value.
    """
    choices = hold_gate_benefit_choices(hold.benefit_eur, hold.hold_value_eur)
    return choices["candidate_eur" if hold_value_worthy else "legacy_eur"]


def assess(
    plan_holds: Sequence[PlannedHold],
    charges: Sequence[float],
    writes_used_today: int,
    config: AssessConfig,
) -> FeasibilityResult:
    """Replay the hold gate over ``plan_holds`` in start order.

    ``charges`` are charge start times (epoch s); a charge lying ahead of a hold
    (within the budget day) keeps a slot back unless that hold protects it.
    ``writes_used_today`` counts the financial raise writes already made today.
    """
    rules = write_gate_rules()
    used = int(writes_used_today)
    reasserts = int(config.reasserts_used_today)
    last_write_ts: float | None = (
        None
        if config.seconds_since_last_write is None
        else config.now_ts - config.seconds_since_last_write
    )
    verdicts: list[HoldVerdict] = []
    needed = 0
    for hold in sorted(plan_holds, key=lambda h: h.start_ts):
        end_ts = (
            config.day_end_ts
            if config.day_end_ts is not None
            else hold.start_ts + rules.charge_protect_horizon_s
        )
        ahead = any(hold.start_ts < c <= end_ts for c in charges)
        protects = ahead and hold.protects_charge
        worthy = would_be_worthy(protects, hold.benefit_eur, None, hold.window_s)[
            "worthy"
        ]
        if config.hold_value_worthy:
            worthy = would_be_worthy(
                protects, hold.benefit_eur, hold.hold_value_eur, hold.window_s
            )["would_be_worthy"]
        # The gate's benefit: the plan benefit, else the holding figure.
        gate_benefit = _gate_benefit(hold, bool(config.hold_value_worthy))
        slots = financial_plan_slots(ahead, protects)
        available = used + reasserts < rules.raise_cap_per_day and used < slots
        reason: str | None = None
        if not available:
            reason = REASON_BUDGET_SPENT
        elif not worthy and used >= slots - 1:
            reason = REASON_LAST_SLOT_RESERVED
        elif gate_benefit is not None and gate_benefit < rules.min_benefit_eur:
            reason = REASON_BELOW_MIN_BENEFIT
        elif hold.window_s < rules.min_quarters * _QUARTER_S:
            reason = REASON_TOO_SHORT
        elif gate_benefit is None:
            # Fail closed like the writer's gate: an unknown benefit never writes.
            reason = REASON_BENEFIT_UNKNOWN
        write_ts = hold.start_ts
        if reason is None and last_write_ts is not None:
            write_ts = max(hold.start_ts, last_write_ts + rules.min_interval_s)
            if write_ts >= hold.start_ts + hold.window_s:
                reason = REASON_INTERVAL_BLOCKED
        if reason is None:
            used += 1
            needed += 1
            last_write_ts = write_ts
        verdicts.append(HoldVerdict(hold.start_ts, reason is None, reason))
    return FeasibilityResult(tuple(verdicts), needed, int(writes_used_today))


def holds_from_rows(
    rows: Sequence[dict[str, Any]],
    now: datetime,
    day_end: datetime,
    benefit_eur: float | None,
    hold_value_eur: float | None,
) -> tuple[list[PlannedHold], list[float]]:
    """Hold windows and charge starts of the plan from ``now`` to ``day_end``.

    Every window carries the plan's overall benefit and hold value (the plan
    does not split them per window), so the shadow is an approximation there.
    """
    starts = [_instant(r.get("start")) if isinstance(r, dict) else None for r in rows]
    items = [(s, r) for s, r in zip(starts, rows, strict=True) if s is not None]
    holds: list[PlannedHold] = []
    charges: list[float] = []
    i = 0
    while i < len(items):
        start, row = items[i]
        row_end = items[i + 1][0] if i + 1 < len(items) else None
        power = _number(row.get("battery_kw"))
        if power is not None and power > HOLD_EPSILON_KW and now < start <= day_end:
            charges.append(start.timestamp())
        if _is_hold(row) and (row_end is None or row_end > now):
            j = i
            while j + 1 < len(items) and _is_hold(items[j + 1][1]):
                j += 1
            after = items[j + 1][1] if j + 1 < len(items) else None
            if j + 1 < len(items):
                window_end = items[j + 1][0]
            else:
                window_end = items[j][0] + timedelta(seconds=_QUARTER_S)
            begin = max(start, now)
            if begin < day_end:
                after_power = _number(after.get("battery_kw")) if after else None
                holds.append(
                    PlannedHold(
                        start_ts=begin.timestamp(),
                        window_s=(window_end - begin).total_seconds(),
                        benefit_eur=benefit_eur,
                        hold_value_eur=hold_value_eur,
                        protects_charge=(
                            after_power is not None and after_power > HOLD_EPSILON_KW
                        ),
                    )
                )
            i = j + 1
            continue
        i += 1
    return holds, charges
