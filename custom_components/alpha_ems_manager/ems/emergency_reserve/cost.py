"""Financial impact of the emergency reserve (solve with and without the floor)."""

from __future__ import annotations

import dataclasses
import logging
from collections.abc import Callable
from dataclasses import dataclass

from ..optimizer.model import Problem, RawSolution, SolveError, SolveTimeout

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class ReserveCost:
    """Extra cost in EUR of holding the reserve; None when it is unknown."""

    value_eur: float | None
    reason: str


def reserve_cost(
    problem: Problem,
    solve: Callable[[Problem], RawSolution],
    *,
    first_objective: float,
    elapsed_s: float,
    budget_s: float,
) -> ReserveCost:
    """Return the objective difference between the floor solve and a floorless one.

    The difference includes the terminal-value (economic reserve) effect; it is
    clamped at zero to absorb float noise. Never raises on solver failures.
    """
    frac = problem.emergency_floor_frac
    physical = problem.battery.min_soc_frac
    if frac is None or not any(f > physical for f in frac):
        return ReserveCost(0.0, "no emergency floor")
    if elapsed_s > budget_s / 2:
        return ReserveCost(None, "skipped: time budget")
    try:
        solution = solve(dataclasses.replace(problem, emergency_floor_frac=None))
    except SolveTimeout:
        _LOGGER.warning("Emergency reserve cost: second solve timed out")
        return ReserveCost(None, "second solve timed out")
    except SolveError as err:
        _LOGGER.warning("Emergency reserve cost: second solve failed: %s", err)
        return ReserveCost(None, f"second solve failed: {err}")
    value = max(0.0, round(first_objective - solution.objective, 2))
    return ReserveCost(value, "ok")
