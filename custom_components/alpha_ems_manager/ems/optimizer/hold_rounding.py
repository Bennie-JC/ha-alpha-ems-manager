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

import math
from collections.abc import Collection
from dataclasses import replace

from ...const import MIN_SAFETY_BUY_KWH
from ..execution.capability import ActuatorCapability
from ..execution.translate import BELOW_MINIMUM
from .margins import charge_gain_per_ac_kwh
from .model import Problem
from .result import ObjectiveBreakdown, PlanResult, StepPlan, with_house_remainder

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


def _grid_charge(s: StepPlan) -> float:
    return s.grid_charge_kwh


def _campaign_pays(problem: Problem, first: int, last: int) -> bool:
    """True when a later quarter's import price beats losses and wear."""
    later = problem.import_price[last + 1 :]
    if not later:
        return False
    eta_c, eta_d = problem.battery.nominal_efficiencies()
    cheapest = min(problem.import_price[first : last + 1])
    return (
        charge_gain_per_ac_kwh(
            cheapest,
            max(later),
            eta_c,
            eta_d,
            problem.battery.wear_eur_per_dc_kwh,
        )
        > 0
    )


def _short_campaign_steps(
    plan: PlanResult,
    problem: Problem,
    min_kwh: float,
    hysteresis_kwh: float,
    previous_charging: Collection[int],
) -> set[int]:
    """``StepPlan.step`` of grid-charge runs below the minimum that do not pay."""
    drop: set[int] = set()
    run: list[int] = []
    steps = plan.steps

    def close() -> None:
        if not run:
            return
        kwh = sum(_grid_charge(steps[i]) for i in run)
        ongoing = any(steps[i].step in previous_charging for i in run)
        need = min_kwh - (hysteresis_kwh if ongoing else 0.0)
        if kwh < need and not _campaign_pays(problem, run[0], run[-1]):
            drop.update(steps[i].step for i in run)
        run.clear()

    for i, s in enumerate(steps):
        if _grid_charge(s) > _TOL:
            if run and i != run[-1] + 1:
                close()
            run.append(i)
        else:
            close()
    close()
    return drop


def _recovery_steps(plan: PlanResult, recovery_kwh: float) -> set[int]:
    """``StepPlan.step`` of the earliest grid-charge quarters that cover a shortfall.

    Same budget rule as ``decision.mark_recovery_rows``: in time order, a charge
    counts as recovery while its energy is at most the remaining budget plus
    ``MIN_SAFETY_BUY_KWH``; the first larger charge ends the recovery.
    """
    remaining = recovery_kwh if math.isfinite(recovery_kwh) else 0.0
    out: set[int] = set()
    for s in plan.steps:
        if remaining <= 1e-9:
            break
        if _grid_charge(s) <= _TOL:
            continue
        if s.charge_ac_kwh <= remaining + MIN_SAFETY_BUY_KWH:
            remaining -= s.charge_ac_kwh
            out.add(s.step)
        else:
            break
    return out


def round_to_hold(
    plan: PlanResult,
    capability: ActuatorCapability,
    problem: Problem,
    *,
    min_campaign_kwh: float = 0.0,
    hysteresis_kwh: float = 0.0,
    previous_charging: Collection[int] = (),
    recovery_kwh: float = 0.0,
    natural_steps: Collection[int] = (),
) -> tuple[PlanResult, dict[int, str]]:
    """Round sub-minimum battery quarters to hold; return the plan and reasons.

    ``reasons`` maps a step index to ``BELOW_MINIMUM`` for every rounded
    quarter. Without any such quarter the plan is returned unchanged (same
    object). ``problem`` supplies the prices, SoC start, battery model and
    terminal value for the re-derived bookkeeping. ``previous_charging`` holds
    the ``StepPlan.step`` values that charged in the previous plan; the campaign
    minimum is off while ``min_campaign_kwh`` is 0. ``recovery_kwh`` is the
    reserve shortfall (AC kWh): the earliest grid-charge quarters that cover it
    are exempt from both minimums, so a deficit below the minimum is still
    recovered. Charges beyond that budget are rounded as before.
    ``natural_steps`` are quarters pinned to the inverter's natural
    self-consumption: they carry no command, so they are never rounded.
    """
    minimum = capability.min_controllable_quarter_kwh
    exempt = _recovery_steps(plan, recovery_kwh) if recovery_kwh > 0 else set()
    exempt |= set(natural_steps)
    reasons: dict[int, str] = {}
    short = (
        _short_campaign_steps(
            plan, problem, min_campaign_kwh, hysteresis_kwh, previous_charging
        )
        if min_campaign_kwh > 0
        else set()
    ) - exempt
    rounded: list[StepPlan] = []
    for s in plan.steps:
        battery = max(s.charge_ac_kwh, s.discharge_ac_kwh)
        if (_TOL < battery < minimum and s.step not in exempt) or s.step in short:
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
        penalty_eur=old.penalty_eur,
        slack_c_by_load=old.slack_c_by_load,
    )
    if old.per_load_eur:
        # Battery share follows the rounded plan only approximately: keep the
        # parts and let the house remainder absorb the change.
        breakdown = with_house_remainder(breakdown, old.per_load_eur)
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
