"""Write-budget pre-pass: forbid the holds the writer cannot carry out.

Optional planning constraint (``write_budget_constraint``, default off). The
planner solves once; ``assess`` (``write_feasibility``) lists the planned holds
the daily write budget cannot carry; those quarters are forbidden as a hold
(``Problem.forbid_hold_steps``: the battery covers the house, the self-consume
the execution layer falls back to anyway) and the plan is solved once more.
At most two solves; one when nothing is infeasible. When the second solve
fails the first plan is kept. The second plan is not assessed again (no
third solve): forbidding holds frees budget, so a new hold seldom becomes
infeasible; the tests check this over several problem shapes. No floor is touched: the bound only removes holds.

No Home Assistant import, no I/O, no clock: the caller passes the solver and
the assessment.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

from ..optimizer.model import Problem
from ..optimizer.result import PlanResult
from .translate import is_plain_hold

_LOGGER = logging.getLogger(__name__)

#: Most solves the pre-pass runs (the baseline plus one constrained re-solve).
MAX_SOLVES = 2
_QUARTER = timedelta(minutes=15)

#: ``(rows, now) -> infeasible hold start times (epoch s)`` or ``None`` (cannot judge).
AssessFn = Callable[[list[dict[str, Any]], datetime], "Sequence[float] | None"]
SolveFn = Callable[[Problem], PlanResult]


@dataclass(frozen=True)
class WriteBudgetReport:
    enabled: bool = False
    solves: int = 0
    cost_with: float | None = None
    cost_without: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "solves": self.solves,
            "cost_with": self.cost_with,
            "cost_without": self.cost_without,
        }


def plan_cost(plan: Any) -> float | None:
    """The plan's objective in EUR, ``None`` when it carries no finite one."""
    value = getattr(plan, "objective_eur", None)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _floor_kwh(problem: Problem, step: int) -> float:
    """SoC floor of a step: the LP floor, or the emergency floor above it."""
    b = problem.battery
    lo, hi = b.capacity_kwh * b.min_soc_frac, b.capacity_kwh * b.max_soc_frac
    frac = problem.emergency_floor_frac
    if frac is None:
        return lo
    return max(lo, min(max(float(frac[step]), 0.0) * b.capacity_kwh, hi))


def hold_step_flags(plan: PlanResult, problem: Problem, anchor: datetime) -> list[bool]:
    """Per step: a plain hold the battery could otherwise cover the house in.

    A hold with no house deficit, or one the energy above the floor cannot cover
    (the inverter keeps the SoC at its floor anyway), is no write and cannot be
    forbidden.
    """
    flags = []
    soc = float(problem.soc0_kwh)
    for s in plan.steps:
        deficit = float(problem.load_kwh[s.step]) - max(
            float(problem.pv_kwh[s.step]), 0.0
        )
        covers = soc - _floor_kwh(problem, s.step) >= deficit - 1e-6
        flags.append(
            deficit > 1e-6 and covers and is_plain_hold(s, anchor + _QUARTER * s.step)
        )
        soc = float(s.soc_kwh)
    return flags


def plan_rows(
    plan: PlanResult, problem: Problem, anchor: datetime
) -> list[dict[str, Any]]:
    """Minimal rows (``start``, ``action``, ``battery_kw``) for ``holds_from_rows``."""
    flags = hold_step_flags(plan, problem, anchor)
    rows = []
    for s, is_hold in zip(plan.steps, flags, strict=True):
        net_kwh = s.charge_ac_kwh - s.discharge_ac_kwh
        rows.append(
            {
                "start": (anchor + _QUARTER * s.step).isoformat(),
                "action": "hold" if is_hold else "other",
                "battery_kw": 0.0 if is_hold else net_kwh / problem.step_h,
            }
        )
    return rows


def infeasible_hold_steps(
    plan: PlanResult,
    problem: Problem,
    anchor: datetime,
    now: datetime,
    assess_fn: AssessFn,
) -> list[int]:
    """Steps of every hold window the assessment reports as not feasible."""
    flags = hold_step_flags(plan, problem, anchor)
    if not any(flags):
        return []
    starts = assess_fn(plan_rows(plan, problem, anchor), now)
    if not starts:
        return []
    steps: list[int] = []
    for ts in starts:
        k = next(
            (
                i
                for i in range(len(flags))
                if (anchor + _QUARTER * i).timestamp()
                <= ts
                < (anchor + _QUARTER * (i + 1)).timestamp()
            ),
            None,
        )
        while k is not None and k < len(flags) and flags[k]:
            steps.append(k)
            k += 1
    return sorted(set(steps))


def solve_with_write_budget(
    problem: Problem,
    plan: PlanResult,
    solve: SolveFn,
    anchor: datetime,
    now: datetime,
    assess_fn: AssessFn,
) -> tuple[PlanResult, WriteBudgetReport]:
    """Baseline ``plan`` (solve 1) plus at most one constrained re-solve."""
    cost_without = plan_cost(plan)
    try:
        steps = infeasible_hold_steps(plan, problem, anchor, now, assess_fn)
    except Exception:  # judging never costs the plan
        _LOGGER.debug("write-budget assessment failed", exc_info=True)
        steps = []
    if not steps:
        return plan, WriteBudgetReport(True, 1, cost_without, cost_without)
    forbid = [False] * problem.steps
    for k in steps:
        forbid[k] = True
    try:
        second = solve(replace(problem, forbid_hold_steps=tuple(forbid)))
    except Exception:  # infeasible, timeout or error: keep the baseline plan
        _LOGGER.debug("write-budget re-solve failed", exc_info=True)
        return plan, WriteBudgetReport(True, MAX_SOLVES, None, cost_without)
    return second, WriteBudgetReport(True, MAX_SOLVES, plan_cost(second), cost_without)
