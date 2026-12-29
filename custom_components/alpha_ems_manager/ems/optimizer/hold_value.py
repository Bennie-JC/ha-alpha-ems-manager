"""Value of a plain LP hold row (pure: no I/O, no clock, no HA import)."""

from __future__ import annotations

from datetime import UTC, datetime

from ..execution.translate import is_plain_hold
from .model import Problem
from .result import PlanResult

# ``is_plain_hold`` only needs a start to build a row; the value is irrelevant.
_ANY_START = datetime(2000, 1, 1, tzinfo=UTC)


def hold_value_eur(problem: Problem, plan: PlanResult, k: int) -> float | None:
    """Euro value of keeping the battery energy for a later quarter.

    ``None`` when ``k`` is outside ``plan.steps``, the step is not a plain hold
    or no later step exists. Otherwise ``d * (best_later - now)``, clamped at 0:

    * ``d`` is the AC energy the house imports during the hold, capped at what
      the battery could have delivered: ``(soc_kwh - floor_kwh) * eta_d``.
      ``StepPlan.soc_kwh`` is the END-of-step SoC; a plain hold moves no energy,
      so it equals the start SoC apart from standby losses.
    * ``floor_kwh`` is ``capacity * max(min_soc_frac, emergency_floor_frac[k])``.
    * ``now`` is ``import_price[k]``; ``best_later`` is the highest later import
      or export price.

    Discharging now and discharging later use the same discharge path (same
    ``eta_d``, same wear per discharged kWh), so both cancel in the difference
    and the result is already net of losses and wear. ``eta_d`` only converts the
    DC energy above the floor into AC for the cap. A screening value, not a
    re-solve: later discharge capacity limits are ignored.
    """
    if not 0 <= k < len(plan.steps):
        return None
    step = plan.steps[k]
    if not is_plain_hold(step, _ANY_START):
        return None
    later_import = problem.import_price[k + 1 :]
    later_export = problem.export_price[k + 1 :]
    if not later_import and not later_export:
        return None
    best_later = max(*later_import, *later_export)
    b = problem.battery
    frac = b.min_soc_frac
    if problem.emergency_floor_frac is not None:
        frac = max(frac, problem.emergency_floor_frac[k])
    floor_kwh = b.capacity_kwh * frac
    eta_d = b.nominal_efficiencies()[1]
    cap_kwh = max(0.0, step.soc_kwh - floor_kwh) * eta_d
    d = min(step.import_kwh, cap_kwh)
    return max(0.0, d * (best_later - problem.import_price[k]))


def hold_run_value_cumulative_eur(problem: Problem, plan: PlanResult) -> float | None:
    """Value of the whole plain-hold run with one shared deliverable budget.

    ``hold_value_eur`` caps the deliverable energy per quarter, so summing it
    counts the same energy again in every flat hold quarter. Here the budget
    ``(soc_kwh - floor_kwh) * eta_d`` is taken once, at the first hold quarter of
    the run, and spent over the run. The quarters with the highest price spread
    (``best_later - import_price[k]``) are served first (greedy, a screening
    order and not an LP re-solve); each takes ``min(import_kwh, remaining)``.
    A quarter earns ``d * spread`` clamped at 0.

    ``None`` under the same conditions as ``hold_value_eur`` (no plain hold, or
    no later step for any hold quarter).
    """
    quarters: list[tuple[float, float]] = []  # (spread, import_kwh)
    budget: float | None = None
    for k, step in enumerate(plan.steps):
        if hold_value_eur(problem, plan, k) is None:
            continue
        later = [*problem.import_price[k + 1 :], *problem.export_price[k + 1 :]]
        spread = max(later) - problem.import_price[k]
        quarters.append((spread, step.import_kwh))
        if budget is None:
            b = problem.battery
            frac = b.min_soc_frac
            if problem.emergency_floor_frac is not None:
                frac = max(frac, problem.emergency_floor_frac[k])
            floor_kwh = b.capacity_kwh * frac
            budget = max(0.0, step.soc_kwh - floor_kwh) * b.nominal_efficiencies()[1]
    if budget is None:
        return None
    remaining = budget
    total = 0.0
    for spread, import_kwh in sorted(quarters, key=lambda q: q[0], reverse=True):
        d = min(import_kwh, remaining)
        total += max(0.0, d * spread)
        remaining -= d
    return total
