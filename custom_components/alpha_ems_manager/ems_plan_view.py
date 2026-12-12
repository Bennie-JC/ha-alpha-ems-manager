"""The LP plan as the public sensors read it. Pure: no Home Assistant imports.

One immutable snapshot of the last good LP solve, taken from the solved plan and
the problem it answered, so a sensor never has to reach into the planner. The
series are copied, so later mutation of the problem cannot change the view.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

#: ``plan_source`` attribute values: which planner the entity describes.
PLAN_SOURCE_LP: Final = "lp"
PLAN_SOURCE_DP: Final = "dp"
#: ``basis`` attribute values for the plan-derived sensors.
PLAN_BASIS_LP: Final = "lp_plan"
PLAN_BASIS_DP: Final = "dp_plan"

_QUARTER: Final = timedelta(minutes=15)


def quarter_floor(moment: datetime) -> datetime:
    """The UTC start of the quarter hour that contains ``moment``."""
    moment_utc = moment.astimezone(UTC)
    return moment_utc - (moment_utc - datetime(1970, 1, 1, tzinfo=UTC)) % _QUARTER


@dataclass(frozen=True)
class LpPlanView:
    """The last good LP plan and the inputs it was solved on.

    ``plan`` is the solver's ``PlanResult`` (``plan.steps[i]`` is the interval
    starting ``anchor + i * step_h``); the series are per step, in EUR/kWh and kWh.
    """

    anchor: datetime
    step_h: float
    plan: Any
    import_price: tuple[float, ...]
    export_price: tuple[float, ...]
    load_kwh: tuple[float, ...]
    pv_kwh: tuple[float, ...]
    soc0_kwh: float


def build_plan_view(plan: Any, problem: Any, now: datetime) -> LpPlanView:
    """Return the view of ``plan``, solved on ``problem`` at ``now``."""
    return LpPlanView(
        anchor=quarter_floor(now),
        step_h=float(problem.step_h),
        plan=plan,
        import_price=tuple(float(x) for x in problem.import_price),
        export_price=tuple(float(x) for x in problem.export_price),
        load_kwh=tuple(float(x) for x in problem.load_kwh),
        pv_kwh=tuple(float(x) for x in problem.pv_kwh),
        soc0_kwh=float(problem.soc0_kwh),
    )
