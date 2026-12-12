"""Pure post-solve rounding of sub-minimum battery quarters to hold.

The control path cannot deliver less than ``min_controllable_quarter_kwh`` in a
quarter. A plan quarter whose battery energy (charge or discharge, AC) is above
zero but below that minimum is rounded to hold; the grid balance, the SoC path
and the cost terms are then re-derived from the rounded quarters. No I/O, no
clock, no Home Assistant import. The reason string is the one the translator
already uses (``BELOW_MINIMUM``), so there is a single reason source.

Limits: removing a charge lowers the SoC and removing a discharge raises it, so
a rounded plan can leave the SoC window; ``check_plan`` reports that, the
rounding does not move other quarters.
"""

from __future__ import annotations

from dataclasses import replace

from ..execution.capability import ActuatorCapability
from ..execution.translate import BELOW_MINIMUM
from .model import Problem
from .result import ObjectiveBreakdown, PlanResult, StepPlan

_TOL = 1e-6


def _dc_charge(problem: Problem, ac_kwh: float) -> float:
    """DC energy stored for ``ac_kwh`` charged, filling bands lowest first."""
    segs = problem.battery.charge_segments(problem.step_h)
    out, left = 0.0, ac_kwh
    for seg in segs:
        use = min(left, seg.max_ac_kwh)
        out += use * seg.eta_charge
        left -= use
    if left > _TOL and segs:
        out += left * segs[-1].eta_charge
    return out


def _dc_discharge(problem: Problem, ac_kwh: float) -> float:
    """DC energy taken for ``ac_kwh`` discharged, filling bands lowest first."""
    segs = problem.battery.discharge_segments(problem.step_h)
    out, left = 0.0, ac_kwh
    for seg in segs:
        use = min(left, seg.max_ac_kwh)
        out += use / seg.eta_discharge
        left -= use
    if left > _TOL and segs:
        out += left / segs[-1].eta_discharge
    return out


def _round_step(s: StepPlan) -> StepPlan:
    """The step as hold: battery flows zero, the grid side absorbs the change."""
    imp, exp = s.import_kwh, s.export_kwh
    charge, dis = s.charge_ac_kwh, s.discharge_ac_kwh
    if dis > 0:
        cut = min(dis, exp)
        exp -= cut
        imp += dis - cut
    if charge > 0:
        cut = min(charge, imp)
        imp -= cut
        exp += charge - cut
    return replace(
        s, import_kwh=imp, export_kwh=exp, charge_ac_kwh=0.0, discharge_ac_kwh=0.0
    )


def round_to_hold(
    plan: PlanResult, capability: ActuatorCapability, problem: Problem
) -> tuple[PlanResult, dict[int, str]]:
    """Round sub-minimum battery quarters to hold; return the plan and reasons.

    ``reasons`` maps a step index to ``BELOW_MINIMUM`` for every rounded
    quarter. Without any such quarter the plan is returned unchanged (same
    object). ``problem`` supplies the prices, SoC start, battery model and
    terminal value for the re-derived bookkeeping.
    """
    minimum = capability.min_controllable_quarter_kwh
    reasons: dict[int, str] = {}
    rounded: list[StepPlan] = []
    for s in plan.steps:
        battery = max(s.charge_ac_kwh, s.discharge_ac_kwh)
        if _TOL < battery < minimum:
            reasons[s.step] = BELOW_MINIMUM
            s = _round_step(s)
        rounded.append(s)
    if not reasons:
        return plan, reasons

    b = problem.battery
    lo, hi = b.capacity_kwh * b.min_soc_frac, b.capacity_kwh * b.max_soc_frac
    soc = problem.soc0_kwh
    steps: list[StepPlan] = []
    discharge_dc = 0.0
    for s in rounded:
        soc += (
            _dc_charge(problem, s.charge_ac_kwh)
            - _dc_discharge(problem, s.discharge_ac_kwh)
            - b.standby_kw * problem.step_h
        )
        discharge_dc += _dc_discharge(problem, s.discharge_ac_kwh)
        binding = [x for x in s.binding if x not in ("soc_min", "soc_max")]
        if soc >= hi - _TOL:
            binding.append("soc_max")
        if soc <= lo + _TOL:
            binding.append("soc_min")
        steps.append(replace(s, soc_kwh=soc, binding=tuple(binding)))

    old = plan.breakdown
    import_eur = sum(
        s.import_kwh * p for s, p in zip(steps, problem.import_price, strict=True)
    )
    export_eur = -sum(
        s.export_kwh * p for s, p in zip(steps, problem.export_price, strict=True)
    )
    grid_charge = sum(max(0.0, s.charge_ac_kwh - s.pv_used_kwh) for s in steps)
    terminal_eur = old.terminal_eur
    if problem.terminal is not None:
        tv = min(
            a + slope * (soc - lo)
            for a, slope in zip(
                problem.terminal.intercepts(),
                problem.terminal.slopes_eur_kwh,
                strict=True,
            )
        )
        terminal_eur = -tv
    breakdown = ObjectiveBreakdown(
        import_eur=import_eur,
        export_eur=export_eur,
        wear_eur=b.wear_eur_per_dc_kwh * discharge_dc,
        margin_eur=problem.hurdle_eur_kwh * grid_charge,
        terminal_eur=terminal_eur,
        spill_penalty_eur=old.spill_penalty_eur,
    )
    # Terms the breakdown does not carry (a load's own cost) stay as they were.
    objective = plan.objective_eur + breakdown.total_eur - old.total_eur
    return (
        replace(
            plan,
            objective_eur=objective,
            breakdown=breakdown,
            steps=tuple(steps),
            end_soc_kwh=soc,
            raw=None,
        ),
        reasons,
    )
