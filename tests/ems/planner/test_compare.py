"""Tests for the DP versus LP comparison record (synthetic plans)."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.optimizer.result import (
    ObjectiveBreakdown,
    PlanResult,
    StepPlan,
)
from custom_components.alpha_ems_manager.ems.planner.compare import (
    compare_plans,
    summary_from_plan,
)

IMP = [0.30, 0.10, 0.25]
EXP = [0.05, 0.02, 0.04]


def _plan(charge0=0.0, discharge0=0.0, end_soc=3.0, objective=1.5) -> PlanResult:
    imps, exps = [1.0, 2.0, 0.5], [0.0, 0.5, 0.2]
    steps = tuple(
        StepPlan(
            step=t,
            import_kwh=imps[t],
            export_kwh=exps[t],
            charge_ac_kwh=charge0 if t == 0 else 0.0,
            discharge_ac_kwh=discharge0 if t == 0 else 0.0,
            pv_used_kwh=0.0,
            curtailed_kwh=0.0,
            spill_kwh=0.0,
            soc_kwh=end_soc,
            stored_energy_value_eur_kwh=0.0,
        )
        for t in range(3)
    )
    return PlanResult(
        status="optimal",
        objective_eur=objective,
        breakdown=ObjectiveBreakdown(objective, 0.0, 0.0, 0.0, 0.0, 0.0),
        steps=steps,
        end_soc_kwh=end_soc,
        curtailed_kwh=0.0,
        forced_spill_kwh=0.0,
    )


def test_identical_plans() -> None:
    lp = _plan(charge0=1.0)
    r = compare_plans(summary_from_plan(lp), lp, IMP, EXP, 0.2)
    assert r.delta_eur == 0
    assert r.soc_adjusted_delta_eur == 0
    assert r.first_action_agrees is True
    assert r.dp_cost_eur == pytest.approx(0.30 + 0.20 + 0.125 - 0.01 - 0.008)


def test_higher_end_soc_is_credited() -> None:
    lp = _plan(end_soc=5.0)
    dp = summary_from_plan(_plan(end_soc=3.0))
    r = compare_plans(dp, lp, IMP, EXP, 0.17)
    assert r.soc_adjusted_delta_eur == pytest.approx(2 * 0.17, abs=1e-9)
    assert (r.dp_end_soc_kwh, r.lp_end_soc_kwh) == (3.0, 5.0)
    assert r.lp_objective_eur == 1.5


def test_mismatched_lengths_raise() -> None:
    lp = _plan()
    with pytest.raises(ValueError, match="sequences must have"):
        compare_plans(summary_from_plan(lp), lp, IMP[:2], EXP, 0.2)
    dp = summary_from_plan(lp)
    short = type(dp)(
        dp.grid_import_kwh[:2],
        dp.grid_export_kwh,
        dp.battery_charge_kwh,
        dp.battery_discharge_kwh,
        dp.end_soc_kwh,
    )
    with pytest.raises(ValueError, match="sequences must have"):
        compare_plans(short, lp, IMP, EXP, 0.2)


@pytest.mark.parametrize(("gap", "agrees"), [(0.04, True), (0.06, False)])
def test_first_action_tolerance(gap: float, agrees: bool) -> None:
    dp = summary_from_plan(_plan(charge0=1.0))
    lp = _plan(charge0=1.0 + gap)
    assert compare_plans(dp, lp, IMP, EXP, 0.2).first_action_agrees is agrees
    dp2 = summary_from_plan(_plan())
    lp2 = _plan(discharge0=gap)
    assert compare_plans(dp2, lp2, IMP, EXP, 0.2).first_action_agrees is agrees
