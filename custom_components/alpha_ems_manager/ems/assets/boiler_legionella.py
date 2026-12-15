"""Weekly legionella rule for the boiler buffer (pure arithmetic, no steering).

Rule: at least one heat-up to ``BOILER_LEGIONELLA_MIN_C`` (60 C) within every
7-day window. The due step handed to ``BoilerBufferLoad.legionella_by_step``
must be physically reachable at full power, otherwise the load constructor
raises ``ValueError``. An unknown or overdue last cycle therefore yields the
earliest reachable step, never an infeasible step 1.

Standard library plus the ``..forecast.thermal`` COP helper only. The dynamics
mirror ``BoilerBufferLoad._next_temp``; a consistency test guards against drift.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import datetime, timedelta

from ..forecast.thermal import DEFAULT_COP_HEATING, CopParams, cop_heating

LEGIONELLA_MIN_C = 60.0
LEGIONELLA_WINDOW = timedelta(days=7)
_WATER_KWH_PER_L_K = 4.186 / 3600.0
_TOL = 1e-9


def earliest_reachable_step(
    *,
    start_temp_c: float,
    target_c: float,
    step_hours: float,
    power_max_kw: float,
    volume_l: float,
    loss_per_step: float,
    t_amb_c: Sequence[float],
    draw_kwh_th: Sequence[float],
    max_steps: int | None = None,
    cop_heating_params: CopParams = DEFAULT_COP_HEATING,
) -> int | None:
    """First step k (1-based) where full power reaches ``target_c``, else None.

    Step 1 when the start temperature already meets the target. The search
    covers ``max_steps`` steps (default: the length of ``t_amb_c``).
    """
    n = len(t_amb_c) if max_steps is None else min(max_steps, len(t_amb_c))
    n = min(n, len(draw_kwh_th))
    if start_temp_c >= target_c - _TOL:
        return 1
    cap = volume_l * _WATER_KWH_PER_L_K
    temp = start_temp_c
    for t in range(n):
        heat = (
            cop_heating(t_amb_c[t], cop_heating_params) * power_max_kw * step_hours
            - draw_kwh_th[t]
        )
        temp = temp - loss_per_step * (temp - t_amb_c[t]) + heat / cap
        if temp >= target_c - _TOL:
            return t + 1
    return None


def next_cycle_due(last_cycle: datetime | None) -> datetime | None:
    """Last cycle plus 7 days, or None when the last cycle is unknown."""
    if last_cycle is None:
        return None
    return last_cycle + LEGIONELLA_WINDOW


def legionella_by_step(
    last_cycle: datetime | None,
    now: datetime,
    step_minutes: float,
    earliest_reachable: int | None,
    horizon_steps: int,
) -> int | None:
    """Step by which the next cycle must be reached: max(rule, reachable).

    Unknown or overdue last cycle gives rule step 1, so the result is the
    earliest reachable step. None when the target cannot be reached, or the
    due step lies beyond the horizon (no constraint needed in this plan).
    """
    if earliest_reachable is None or step_minutes <= 0:
        return None
    due = next_cycle_due(last_cycle)
    if due is None or due <= now:
        rule = 1
    else:
        rule = max(1, math.ceil((due - now) / timedelta(minutes=step_minutes)))
    step = max(rule, earliest_reachable)
    if step > horizon_steps:
        return None
    return step


def schedule_has_cycle(
    temps: Sequence[float], by_step: int, min_c: float = LEGIONELLA_MIN_C
) -> bool:
    """Whether ``temps`` (T[0..n]) reaches ``min_c`` at some step <= by_step."""
    return any(t >= min_c - _TOL for t in temps[: by_step + 1])


class LegionellaTracker:
    """In-memory last legionella cycle; forgotten on restart by design.

    A restart means unknown, which ``legionella_by_step`` answers with the
    earliest reachable step. Nothing is stored and nothing is written.
    """

    def __init__(self) -> None:
        self.last_cycle: datetime | None = None

    def observe(self, now: datetime, temp_c: float | None) -> None:
        """Record ``now`` as the last cycle when a real reading reaches the target."""
        if temp_c is not None and temp_c >= LEGIONELLA_MIN_C - _TOL:
            self.last_cycle = now
