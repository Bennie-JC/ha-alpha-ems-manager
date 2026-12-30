"""One frozen decision per quarter: the LP row plus the reserve-recovery rule.

Pure: no Home Assistant import, no I/O, no clock. The floor is an input read
from the single reserve rule (``emergency_reserve.runtime``); it is never
recomputed here. The reserve guard's refusal ("below the reserve") is a veto
reason folded into the same decision, not a second decider: below the floor
with a recovery target the decision is a recovery charge.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import TYPE_CHECKING

from ...const import (
    EXECUTION_TARGET_TOLERANCE_KWH,
    HOLD_NOT_EXECUTABLE,
    MIN_SAFETY_BUY_KWH,
    REASON_BELOW_RESERVE,
    PurchaseClass,
)
from .purchase_class import PurchaseMarket, purchase_verdict, recovery_verdict
from .translate import (
    ACTION_CHARGE,
    ACTION_DISCHARGE,
    ACTION_EXPORT,
    ACTION_HOLD,
    ACTION_SELF_CONSUME,
    BELOW_MINIMUM,
    STEP_H,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from datetime import datetime

    from .translate import RowSpec

QUARTER = timedelta(minutes=15)


@dataclass(frozen=True, slots=True)
class QuarterDecision:
    """What one quarter does and why; never changes once built."""

    start: datetime
    action: str
    power_kw: float
    reason: str | None
    purchase_class: PurchaseClass | None
    floor_kwh: float
    plan_id: str | None
    #: Named reason when the purchase rule refused the charge, else ``None``.
    refusal: str | None = None
    #: Cause of a plain hold the executor cannot write (``hold_not_executable``),
    #: kept apart from ``reason`` while ``action`` is the executable one.
    hold_reason: str | None = None


def _finite(value: float | None) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return float(value)


def _trading(row: RowSpec) -> bool:
    return row.grid_export_target_kwh > 0 or row.grid_export_caused_kwh > 0


def mark_recovery_rows(
    rows: Iterable[RowSpec], shortfall_kwh: float
) -> tuple[RowSpec, ...]:
    """Mark the earliest executable charge rows that fit the shortfall as recovery.

    Rows are taken in time order while shortfall budget is left. A row that
    exceeds the budget by no more than the minimum buy is recovery too (its tail
    is trimmed when published); a larger row is a trade row, and marking stops
    there. A row that also trades (export) is never recovery. Later charge rows
    stay trade rows, whatever their price. Without a finite shortfall nothing is
    marked.
    """
    remaining = shortfall_kwh if math.isfinite(shortfall_kwh) else 0.0
    out = []
    for row in rows:
        if row.action == ACTION_CHARGE and not row.not_executable:
            if (
                remaining > 1e-9
                and not _trading(row)
                and row.battery_kwh <= remaining + MIN_SAFETY_BUY_KWH
            ):
                remaining -= row.battery_kwh
                row = replace(row, recovery=True)
            else:
                remaining = 0.0
        out.append(row)
    return tuple(out)


def _hold_met_runs(
    rows: list[RowSpec], *, floor_kwh: float, soc_kwh: float | None
) -> tuple[RowSpec, ...]:
    """Second pass: a charge run execution treats as target met becomes a hold.

    Runs are grouped like ``lp_target_classified`` (with a recovery row: the
    recovery rows and the rest apart, else one group). A recovery run is cut to
    the shortfall; another run is the sum of its pass-1 kept energy. At or below
    ``EXECUTION_TARGET_TOLERANCE_KWH`` (same ``<=`` as ``demand_for``) every
    decision of the run is a ``below_minimum_delivery`` hold of 0 kW; the
    purchase class stays for diagnostics. Refused rows are not part of a run.
    """
    charging = [
        i
        for i, r in enumerate(rows)
        if r.action == ACTION_CHARGE
        and not r.not_executable
        and r.decision is not None
        and r.decision.action == ACTION_CHARGE
        and r.decision.refusal is None
    ]
    marked = any(rows[i].recovery for i in charging)
    groups: dict[bool, list[int]] = {}
    for i in charging:
        groups.setdefault(rows[i].recovery if marked else False, []).append(i)
    floor = max(0.0, _finite(floor_kwh) or 0.0)
    soc = _finite(soc_kwh)
    for recovery, indexes in groups.items():
        if recovery:
            energy = sum(rows[i].battery_kwh for i in indexes)
            if soc is not None:
                energy = min(energy, max(0.0, floor - soc))
        else:
            energy = sum(rows[i].decision.power_kw * STEP_H for i in indexes)
        if energy > EXECUTION_TARGET_TOLERANCE_KWH:
            continue
        for i in indexes:
            old = rows[i].decision
            rows[i] = replace(
                rows[i],
                decision=replace(
                    old,
                    action=ACTION_HOLD,
                    power_kw=0.0,
                    reason=BELOW_MINIMUM,
                    refusal=None,
                ),
            )
    return tuple(rows)


def decide_quarter(
    row: RowSpec,
    *,
    floor_kwh: float,
    soc_kwh: float | None,
    plan_id: str | None = None,
    market: PurchaseMarket | None = None,
    capacity_kwh: float | None = None,
) -> QuarterDecision:
    """Fold the LP ``row`` and the reserve floor into one decision.

    Above the floor (or with an unknown SoC) the decision equals the LP row.
    Below the floor an executable charge row is classified like the published
    target (``classify_purchase``): a recovery charge cut to the shortfall, or a
    larger financial buy kept whole; without a charge row the quarter holds,
    with ``below_reserve`` as the veto reason. ``floor_kwh`` is the
    already-resolved reserve floor. With a ``market`` a charge that is neither
    recovery nor financially justified is refused (held, with ``refusal`` set).
    """
    floor = max(0.0, _finite(floor_kwh) or 0.0)
    soc = _finite(soc_kwh)
    charging = row.action == ACTION_CHARGE and not row.not_executable
    power = row.battery_kwh / STEP_H if charging else 0.0
    if row.action in (ACTION_DISCHARGE, ACTION_EXPORT) and not row.not_executable:
        # Shown beside the action; the magnitude is unsigned, as for a charge.
        power = abs(row.battery_kwh) / STEP_H
    purchase_class = None
    if charging:
        if row.recovery:
            # Marked by the shortfall budget: never judged as a trade.
            verdict = recovery_verdict(row.battery_kwh, row.battery_kwh)
        else:
            verdict = purchase_verdict(
                soc,
                floor,
                row.battery_kwh,
                market,
                trading=_trading(row),
                capacity_kwh=capacity_kwh,
            )
        purchase_class, kept = verdict.purchase_class, verdict.kept_kwh
        if purchase_class is PurchaseClass.PRECAUTIONARY_BLOCKED:
            return QuarterDecision(
                row.start,
                ACTION_HOLD,
                0.0,
                str(purchase_class),
                purchase_class,
                floor,
                plan_id,
                verdict.refusal,
            )
        power = kept / STEP_H
    below = soc is not None and soc < floor
    if below and not charging:
        return QuarterDecision(
            row.start, ACTION_HOLD, 0.0, REASON_BELOW_RESERVE, None, floor, plan_id
        )
    reason = row.not_executable or (
        str(purchase_class) if purchase_class is not None else None
    )
    return QuarterDecision(
        row.start,
        row.action,
        power,
        reason,
        purchase_class,
        floor,
        plan_id,
        hold_reason=row.hold_reason,
    )


def attach_decisions(
    rows: Iterable[RowSpec],
    *,
    floor_kwh: float,
    soc_kwh: float | None,
    plan_id: str | None = None,
    markets: Mapping[datetime, PurchaseMarket] | None = None,
    capacity_kwh: float | None = None,
) -> tuple[RowSpec, ...]:
    """Return ``rows`` with exactly one frozen decision on each.

    The measured SoC belongs to the first quarter only; later quarters have no
    measurement and follow the LP row. A row that already has a decision keeps it.
    ``markets`` maps a quarter start to the prices its purchase is judged on.
    """
    out = []
    for index, row in enumerate(rows):
        if row.decision is None:
            row = replace(
                row,
                decision=decide_quarter(
                    row,
                    floor_kwh=floor_kwh,
                    soc_kwh=soc_kwh if index == 0 else None,
                    plan_id=plan_id,
                    market=None if markets is None else markets.get(row.start),
                    capacity_kwh=capacity_kwh,
                ),
            )
        out.append(row)
    return _hold_met_runs(out, floor_kwh=floor_kwh, soc_kwh=soc_kwh)


def decision_at(
    decisions: Iterable[QuarterDecision], now: datetime
) -> QuarterDecision | None:
    """Return the frozen decision whose quarter contains ``now``, else ``None``."""
    for decision in decisions:
        if decision.start <= now < decision.start + QUARTER:
            return decision
    return None


def signed_power_kw(decision: QuarterDecision) -> float:
    """Return the shown battery power: charge positive, discharge negative."""
    if decision.action == ACTION_CHARGE:
        return decision.power_kw
    if decision.action in (ACTION_DISCHARGE, ACTION_EXPORT):
        return -decision.power_kw
    return 0.0


EFFECTIVE_HOLD_BY_RESERVE = "hold_by_reserve"
EFFECTIVE_HOLD_CHARGE_TAIL = "charge_tail_running"
# Charge power (kW) from which a battery counts as still charging.
CHARGE_TAIL_MIN_KW = 0.1


def charge_tail_label(
    hold_reason: str | None, battery_charge_kw: float | None
) -> str | None:
    """Return ``charge_tail_running`` for a not-executable hold that still charges.

    Display only: the previous charge dispatch has not timed out yet (dead-man
    timer), so the battery charges although the quarter is a hold.
    """
    if hold_reason != HOLD_NOT_EXECUTABLE or battery_charge_kw is None:
        return None
    if battery_charge_kw >= CHARGE_TAIL_MIN_KW:
        return EFFECTIVE_HOLD_CHARGE_TAIL
    return None


def readback_holds_soc(readback_pct: float, soc_pct: float) -> bool:
    """Whether a reserve read-back holds the battery at the SoC.

    The writer rounds the reserve down (``floor(min(target, soc))``), so a
    reserve that holds the battery sits at ``floor(SoC)``: the read-back
    (rounded to a whole percent) holds when it is at or above ``floor(SoC)``.
    """
    return round(readback_pct) >= math.floor(soc_pct)


def effective_hold_label(
    hold_reason: str | None,
    readback_pct: float | None,
    soc_pct: float | None,
    battery_charge_kw: float | None = None,
) -> str | None:
    """Return ``hold_by_reserve`` when the backup reserve really holds the battery.

    A battery that still charges (``charge_tail_label``) is not held: that label
    takes precedence.

    Only for a not-executable hold, with a fresh register read-back (percent)
    at or above ``floor(SoC)`` (percent). Display only: never the target, never a
    policy floor; ``action`` is untouched.
    """
    if hold_reason != HOLD_NOT_EXECUTABLE:
        return None
    tail = charge_tail_label(hold_reason, battery_charge_kw)
    if tail is not None:
        return tail
    if readback_pct is None or soc_pct is None:
        return None
    if readback_holds_soc(readback_pct, soc_pct):
        return EFFECTIVE_HOLD_BY_RESERVE
    return None


def is_hold_decision(decision: QuarterDecision | None) -> bool:
    """Return whether a decision is a hold: ``hold``, or a not-executable hold.

    A not-executable hold is ``self_consume`` carrying ``HOLD_NOT_EXECUTABLE``.
    Plain self-consume, charge, discharge and ``None`` are not holds.
    """
    if decision is None:
        return False
    if decision.action == ACTION_HOLD:
        return True
    return (
        decision.action == ACTION_SELF_CONSUME
        and decision.hold_reason == HOLD_NOT_EXECUTABLE
    )


def as_view(
    decision: QuarterDecision, effective_hold: str | None = None
) -> dict[str, object]:
    """Return the one display form every consumer publishes of a decision."""
    return {
        "start": decision.start.isoformat(),
        "action": decision.action,
        "power_kw": round(signed_power_kw(decision), 3),
        "reason": decision.reason,
        "refusal": decision.refusal,
        "hold_reason": decision.hold_reason,
        "effective_hold": effective_hold,
        "plan_id": decision.plan_id,
    }
