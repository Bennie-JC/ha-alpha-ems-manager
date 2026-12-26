"""Pure EV executor rules: hold/start per plan and when to replan.

Data only: nothing here sends a command. The caller records the decision and,
only when ``ev_control_stage`` is ``live``, hands the intent to the writer.

Units: power kW, energy kWh, current A, time as aware datetimes.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from .ev import MAX_CHARGER_A, MIN_CHARGER_A, EvIntent

#: Planned-versus-delivered energy (kWh) beyond which the EV plan is recomputed.
REPLAN_DEVIATION_KWH = 1.5
REPLAN_NEED_KWH = 0.5

#: Largest energy-need difference (kWh) at which a stored EV plan is restored.
EV_PLAN_RESTORE_NEED_TOLERANCE_KWH = 1.5
#: Largest planned-target move (percentage points) a stored plan survives.
EV_PLAN_RESTORE_TARGET_TOLERANCE_PCT = 0.5

STATE_HOLD = "hold"
STATE_START = "start"

REPLAN_NONE = "none"
REPLAN_NO_PLAN = "no_plan"
REPLAN_PRICES = "prices"
REPLAN_DEVIATION = "deviation"
REPLAN_SPEC = "spec"
REPLAN_EXHAUSTED = "exhausted"
REPLAN_NEED = "need"
REPLAN_TARGET = "target"


@dataclass(frozen=True, slots=True)
class ExecutorDecision:
    """What the executor wants from the charger this quarter."""

    state: str
    current_a: float
    reason: str | None = None


def executor_decision(intent: EvIntent) -> ExecutorDecision:
    """Hold (0 A) outside planned quarters, else a current of 6..16 A."""
    if not intent.on:
        return ExecutorDecision(STATE_HOLD, 0.0, "not_planned")
    amps = intent.limit_a
    if not math.isfinite(amps) or amps < MIN_CHARGER_A:
        return ExecutorDecision(STATE_HOLD, 0.0, "below_min_current")
    return ExecutorDecision(STATE_START, min(amps, MAX_CHARGER_A))


def price_signature(prices: Sequence[float]) -> tuple[float | None, ...]:
    """Comparable form of a price series (non-finite values become ``None``)."""
    out: list[float | None] = []
    for p in prices:
        ok = isinstance(p, int | float) and not isinstance(p, bool) and math.isfinite(p)
        out.append(float(p) if ok else None)
    return tuple(out)


def prices_changed(
    old: Sequence[float | None], new: Sequence[float | None], offset: int
) -> bool:
    """True when ``new`` (from the current quarter) differs from ``old`` where both
    cover the same quarters; ``offset`` is the quarters elapsed since ``old``.

    The rolling window adds quarters at its end every quarter; that alone is not
    a new price series.
    """
    overlap = min(len(new), max(0, len(old) - offset))
    return tuple(new[:overlap]) != tuple(old[offset : offset + overlap])


def planned_kwh_since(
    plan_kw: Sequence[float], plan_at: datetime, now: datetime, step_s: float
) -> float:
    """Grid kWh the plan asked for between ``plan_at`` and ``now``."""
    if step_s <= 0 or now <= plan_at:
        return 0.0
    elapsed = (now - plan_at).total_seconds()
    total = 0.0
    for i, kw in enumerate(plan_kw):
        start = i * step_s
        if start >= elapsed:
            break
        total += kw * min(step_s, elapsed - start) / 3600.0
    return total


def replan_reason(
    *,
    have_plan: bool,
    prices_changed: bool,
    spec_changed: bool,
    exhausted: bool,
    planned_kwh: float,
    delivered_kwh: float | None,
    threshold_kwh: float = REPLAN_DEVIATION_KWH,
    need_changed: bool = False,
    target_changed: bool = False,
) -> str:
    """Why the plan must be recomputed now, or ``REPLAN_NONE``.

    A deviation counts only when strictly beyond the threshold.
    """
    if not have_plan:
        return REPLAN_NO_PLAN
    if prices_changed:
        return REPLAN_PRICES
    if spec_changed:
        return REPLAN_SPEC
    if need_changed:
        return REPLAN_NEED
    if target_changed:
        return REPLAN_TARGET
    if exhausted:
        return REPLAN_EXHAUSTED
    if delivered_kwh is not None and abs(planned_kwh - delivered_kwh) > threshold_kwh:
        return REPLAN_DEVIATION
    return REPLAN_NONE
