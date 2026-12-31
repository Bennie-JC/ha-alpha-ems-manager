"""Write-budget pre-pass: forbid the holds the writer cannot carry out.

No Home Assistant import and no I/O. The first solve (the baseline plan) is
done by the caller. ``refine`` lists the hold quarters ``assess`` reports as
infeasible; when there are none the baseline stays (one solve). Otherwise
``Problem.no_hold_steps`` forbids a hold in those quarters (a self-consume
quarter instead) and the problem is solved once more: two solves at most, no
loop. A failed or infeasible second solve, or one that does not reduce the
infeasible holds, keeps the baseline. No floor, cutoff or register is touched.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

from ..execution.financial_reserve_target import _is_hold
from ..execution.write_feasibility import (
    AssessConfig,
    assess,
    holds_from_rows,
)
from ..optimizer.model import Problem
from ..optimizer.result import PlanResult

_QUARTER_S = 900.0

SolveFn = Callable[[Problem], PlanResult]
#: Plan -> step indices holding a hold the write budget cannot carry out.
InfeasibleFn = Callable[[PlanResult], frozenset[int]]


@dataclass(frozen=True)
class PrePassResult:
    plan: PlanResult
    enabled: bool
    solves: int
    cost_with: float | None
    cost_without: float | None
    #: Hold quarters forbidden in the second solve; ``None`` when the check of
    #: the baseline plan failed (unknown), 0 when there was nothing to forbid.
    forbidden_hold_quarters: int | None = 0
    #: The second plan whenever the second solve succeeded, also when it was
    #: rejected (``plan`` keeps its meaning: the plan to use).
    second_plan: PlanResult | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "solves": self.solves,
            "cost_with": self.cost_with,
            "cost_without": self.cost_without,
        }


def _cost(plan: PlanResult) -> float | None:
    value = plan.objective_eur
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if value == value and abs(value) != float("inf") else None


def infeasible_steps(
    rows: Sequence[dict[str, Any]],
    now: datetime,
    day_end: datetime,
    benefit_eur: float | None,
    hold_value_eur: float | None,
    writes_used_today: int,
    config: AssessConfig,
    capacity_kwh: float | None = None,
) -> frozenset[int]:
    """Step indices of every quarter of a hold window ``assess`` rejects.

    ``rows`` carry ``start`` (ISO), ``action`` and ``battery_kw`` per plan step
    (one row per step), plus ``soc_start_kwh`` when known: a hold the active raise
    already covers needs no write (see ``assess``). A verdict names the window
    start; the whole run of hold rows from there on is forbidden, so the LP
    cannot move the hold one quarter.
    """
    holds, charges = holds_from_rows(
        rows,
        now,
        day_end,
        benefit_eur,
        hold_value_eur,
        capacity_kwh,
        grid_fed_only=config.release_last_slot_without_night_charge,
    )
    result = assess(holds, charges, writes_used_today, config)
    bad = {v.start_ts for v in result.infeasible}
    if not bad:
        return frozenset()
    out: set[int] = set()
    i = 0
    while i < len(rows):
        if not _is_hold(rows[i]):
            i += 1
            continue
        j = i
        while j + 1 < len(rows) and _is_hold(rows[j + 1]):
            j += 1
        first = datetime.fromisoformat(str(rows[i]["start"])).timestamp()
        last = datetime.fromisoformat(str(rows[j]["start"])).timestamp() + _QUARTER_S
        if any(first <= ts < last for ts in bad):
            out.update(range(i, j + 1))
        i = j + 1
    return frozenset(out)


def refine(
    problem: Problem,
    baseline: PlanResult,
    solve: SolveFn,
    infeasible: InfeasibleFn,
    *,
    enabled: bool,
) -> PrePassResult:
    """Return the final plan of the pre-pass (the baseline is solve 1)."""
    cost_without = _cost(baseline)
    if not enabled:
        return PrePassResult(baseline, False, 1, None, cost_without)
    try:
        steps = infeasible(baseline)
    except Exception:  # the pre-pass never fails the plan
        return PrePassResult(baseline, True, 1, None, cost_without, None)
    if not steps:
        return PrePassResult(baseline, True, 1, None, cost_without, 0)
    forbidden = len(steps)
    flags = [False] * problem.steps
    for t in steps:
        if 0 <= t < problem.steps:
            flags[t] = True
    try:
        second = solve(replace(problem, no_hold_steps=tuple(flags)))
    except Exception:  # infeasible, timeout or any error: keep the baseline
        return PrePassResult(baseline, True, 2, None, cost_without, forbidden)
    try:
        remaining = infeasible(second)
    except Exception:  # the check failed: keep the baseline
        return PrePassResult(baseline, True, 2, None, cost_without, forbidden, second)
    cost_with = _cost(second)
    if len(remaining) >= forbidden:
        return PrePassResult(
            baseline, True, 2, cost_with, cost_without, forbidden, second
        )
    return PrePassResult(second, True, 2, cost_with, cost_without, forbidden, second)
