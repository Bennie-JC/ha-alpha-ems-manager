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
from typing import TYPE_CHECKING

from ...const import REASON_BELOW_RESERVE, PurchaseClass
from .purchase_class import classify_purchase
from .translate import ACTION_CHARGE, ACTION_HOLD, STEP_H

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import datetime

    from .translate import RowSpec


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


def _finite(value: float | None) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return float(value)


def decide_quarter(
    row: RowSpec,
    *,
    floor_kwh: float,
    soc_kwh: float | None,
    plan_id: str | None = None,
) -> QuarterDecision:
    """Fold the LP ``row`` and the reserve floor into one decision.

    Above the floor (or with an unknown SoC) the decision equals the LP row.
    Below the floor an executable charge row is a recovery charge, sized to the
    shortfall; without one the quarter holds, with ``below_reserve`` as the
    veto reason. ``floor_kwh`` is the already-resolved reserve floor.
    """
    floor = max(0.0, _finite(floor_kwh) or 0.0)
    soc = _finite(soc_kwh)
    charging = row.action == ACTION_CHARGE and not row.not_executable
    power = row.battery_kwh / STEP_H if charging else 0.0
    purchase_class = None
    if charging:
        purchase_class, kept = classify_purchase(soc, floor, row.battery_kwh)
        if purchase_class is PurchaseClass.PRECAUTIONARY_BLOCKED:
            return QuarterDecision(
                row.start,
                ACTION_HOLD,
                0.0,
                str(purchase_class),
                purchase_class,
                floor,
                plan_id,
            )
        power = kept / STEP_H
    below = soc is not None and soc < floor
    if below and not charging:
        return QuarterDecision(
            row.start, ACTION_HOLD, 0.0, REASON_BELOW_RESERVE, None, floor, plan_id
        )
    if below:
        shortfall = floor - soc
        purchase_class = PurchaseClass.RESERVE_RECOVERY
        power = min(row.battery_kwh, shortfall) / STEP_H
        return QuarterDecision(
            row.start,
            ACTION_CHARGE,
            power,
            str(purchase_class),
            purchase_class,
            floor,
            plan_id,
        )
    reason = row.not_executable or (
        str(purchase_class) if purchase_class is not None else None
    )
    return QuarterDecision(
        row.start, row.action, power, reason, purchase_class, floor, plan_id
    )


def attach_decisions(
    rows: Iterable[RowSpec],
    *,
    floor_kwh: float,
    soc_kwh: float | None,
    plan_id: str | None = None,
) -> tuple[RowSpec, ...]:
    """Return ``rows`` with exactly one frozen decision on each.

    The measured SoC belongs to the first quarter only; later quarters have no
    measurement and follow the LP row. A row that already has a decision keeps it.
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
                ),
            )
        out.append(row)
    return tuple(out)
