"""Narrow reserve-recovery status for the ``ems_shadow`` diagnostics.

Numbers and booleans only, no entity ids. Read-only: nothing here writes to a
device or changes a plan.
"""

from __future__ import annotations

import math
from typing import Any

from ..optimizer.model import Problem, _blocked, _recovery_open


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def recovery_status(problem: Problem) -> dict[str, Any]:
    """Whether recovery to the minimum SoC is open for ``problem``.

    ``active`` calls the optimizer's own ``_recovery_open``. Under the tariff
    block recovery is charge-only: the block fixes trading and export at zero
    and only the capped recovery grid charge is admitted, so ``charge_only``
    equals ``active``.
    """
    frac = (
        problem.recovery_floor_frac
        if problem.recovery_floor_frac is not None
        else problem.emergency_floor_frac
    )
    floor_kwh = None
    if frac:
        battery = problem.battery
        floor_kwh = _finite(
            min(
                max(float(frac[0]), 0.0) * battery.capacity_kwh,
                battery.capacity_kwh * battery.max_soc_frac,
            )
        )
    active = bool(_recovery_open(problem))
    return {
        "active": active,
        "charge_only": active,
        "budget_kwh": _finite(problem.recovery_grid_charge_kwh) or 0.0,
        "measured_soc_kwh": _finite(problem.recovery_soc0_kwh),
        "floor_kwh": floor_kwh,
        "blocked_steps": sum(1 for t in range(problem.steps) if _blocked(problem, t)),
    }
