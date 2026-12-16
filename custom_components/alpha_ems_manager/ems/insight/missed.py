"""Missed opportunities: value lost versus a perfect-foresight plan (pure).

Runs daily and off-line, never inside the planner loop. The perfect plan is
solved on the actual load, PV and prices with the end SoC forced to at least
the actual end SoC, so both sides end with equal stored energy and are
compared with the same accounting (``net_return``) against the same baseline.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from ..optimizer.model import Problem
from ..optimizer.result import PlanResult, solve_plan
from .accounting import StepFlow, net_return
from .comparison import StrategyRun

_SOC_TOLERANCE_KWH = 1e-4


@dataclass(frozen=True)
class StepActual:
    start: datetime
    load_kwh: float
    pv_kwh: float
    import_price: float
    export_price: float


@dataclass(frozen=True)
class MissedReport:
    perfect_eur: float
    realised_eur: float
    lost_eur: float
    lp_objective_eur: float
    end_soc_actual_kwh: float
    end_soc_perfect_kwh: float
    bound_label: Literal["upper-bound", "near-upper-bound"]
    #: Flows of the hindsight plan; the cost ladder splits the regret on them.
    perfect_flows: tuple[StepFlow, ...] = ()


def plan_to_flows(
    plan: PlanResult,
    actuals: Sequence[StepActual],
    step_h: float,
    soc_start_kwh: float,
) -> list[StepFlow]:
    """Convert a plan to flows; DC throughput is the SoC change of each step."""
    if len(plan.steps) != len(actuals):
        raise ValueError("plan and actuals must have the same number of steps")
    flows: list[StepFlow] = []
    prev = soc_start_kwh
    for sp, a in zip(plan.steps, actuals, strict=True):
        flows.append(
            StepFlow(
                start=a.start,
                dt_h=step_h,
                load_kwh=a.load_kwh,
                pv_kwh=a.pv_kwh,
                grid_import_kwh=sp.import_kwh,
                grid_export_kwh=sp.export_kwh,
                throughput_dc_kwh=abs(sp.soc_kwh - prev),
                soc_end_kwh=sp.soc_kwh,
                discharge_dc_kwh=max(prev - sp.soc_kwh, 0.0),
            )
        )
        prev = sp.soc_kwh
    return flows


def missed_value(
    actual_run: StrategyRun,
    actuals: Sequence[StepActual],
    make_problem: Callable[[Sequence[StepActual], float, float], Problem],
    wear_eur_per_dc_kwh: float,
    stored_value_eur_kwh: float,
    same_physics: bool,
) -> MissedReport:
    """Value lost by ``actual_run`` versus perfect foresight on the same data.

    ``bound_label`` is ``upper-bound`` only when the caller states that the
    problem uses the same physics as the realised run.
    """
    if len(actual_run.flows) != len(actuals):
        raise ValueError("actual_run and actuals must have the same number of steps")
    if not actuals:
        raise ValueError("actuals must not be empty")
    prices = [(a.import_price, a.export_price) for a in actuals]
    soc_start = actual_run.soc_start_kwh
    end_actual = actual_run.end_soc_kwh

    problem = make_problem(actuals, soc_start, end_actual)
    plan = solve_plan(problem)
    if plan.end_soc_kwh < end_actual - _SOC_TOLERANCE_KWH:
        raise ValueError("make_problem did not enforce min_end_soc_kwh")
    perfect_flows = plan_to_flows(plan, actuals, problem.step_h, soc_start)

    perfect = net_return(
        perfect_flows, prices, wear_eur_per_dc_kwh, soc_start, stored_value_eur_kwh
    )
    realised = net_return(
        actual_run.flows, prices, wear_eur_per_dc_kwh, soc_start, stored_value_eur_kwh
    )
    return MissedReport(
        perfect_eur=perfect.total_eur,
        realised_eur=realised.total_eur,
        lost_eur=perfect.total_eur - realised.total_eur,
        lp_objective_eur=plan.objective_eur,
        end_soc_actual_kwh=end_actual,
        end_soc_perfect_kwh=plan.end_soc_kwh,
        bound_label="upper-bound" if same_physics else "near-upper-bound",
        perfect_flows=tuple(perfect_flows),
    )


@dataclass(frozen=True)
class CurtailValue:
    """What the realised day would have earned with PV curtailment.

    An insight number only: ``executable`` is always ``False`` and no command
    is ever sent for it.
    """

    eur: float
    kwh_curtailed: float
    executable: Literal[False] = False


def curtailment_value(
    actuals: Sequence[StepActual],
    soc_start_kwh: float,
    min_end_soc_kwh: float,
    make_problem: Callable[[Sequence[StepActual], float, float, bool], Problem],
) -> CurtailValue:
    """Shadow value of curtailment: the same replay solved without and with it.

    ``make_problem(actuals, soc, min_end, allow_curtail)`` must enforce the end
    SoC floor in both replays. The gain is the objective (a cost) difference,
    clamped at 0; ``kwh_curtailed`` is the extra energy the second plan curtails.
    """
    if not actuals:
        raise ValueError("actuals must not be empty")
    plans: list[PlanResult] = []
    for allow in (False, True):
        plan = solve_plan(make_problem(actuals, soc_start_kwh, min_end_soc_kwh, allow))
        if plan.end_soc_kwh < min_end_soc_kwh - _SOC_TOLERANCE_KWH:
            raise ValueError("make_problem did not enforce min_end_soc_kwh")
        plans.append(plan)
    base, curtail = plans
    return CurtailValue(
        eur=max(0.0, base.objective_eur - curtail.objective_eur),
        kwh_curtailed=max(0.0, curtail.curtailed_kwh - base.curtailed_kwh),
        executable=False,
    )
