"""Hold rounding of sub-minimum battery quarters (invented plans only)."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.execution.capability import (
    ActuatorCapability,
)
from custom_components.alpha_ems_manager.ems.execution.executability import check_plan
from custom_components.alpha_ems_manager.ems.execution.translate import BELOW_MINIMUM
from custom_components.alpha_ems_manager.ems.optimizer import (
    ObjectiveBreakdown,
    PlanResult,
    Problem,
    StepPlan,
    solve_plan,
)
from custom_components.alpha_ems_manager.ems.optimizer.hold_rounding import (
    round_to_hold,
)

DT = 0.25
BATTERY = BatterySpec(capacity_kwh=10.0, min_soc_frac=0.1, max_soc_frac=0.95)
INV = InverterSpec(max_ac_kw=5.0, curtail_supported=False)
CAP = ActuatorCapability.from_specs(BATTERY, INV, None)
IMPORT, EXPORT, LOAD = 0.30, 0.05, 0.5


def _problem(n: int = 4) -> Problem:
    return Problem(
        steps=n,
        step_h=DT,
        import_price=[IMPORT] * n,
        export_price=[EXPORT] * n,
        load_kwh=[LOAD] * n,
        pv_kwh=[0.0] * n,
        battery=BATTERY,
        inverter=INV,
        soc0_kwh=5.0,
    )


def _step(i: int, *, imp=LOAD, exp=0.0, charge=0.0, dis=0.0, soc=5.0) -> StepPlan:
    return StepPlan(
        step=i,
        import_kwh=imp,
        export_kwh=exp,
        charge_ac_kwh=charge,
        discharge_ac_kwh=dis,
        pv_used_kwh=0.0,
        curtailed_kwh=0.0,
        spill_kwh=0.0,
        soc_kwh=soc,
        stored_energy_value_eur_kwh=0.0,
    )


def _plan(steps: list[StepPlan]) -> PlanResult:
    imp = sum(s.import_kwh for s in steps) * IMPORT
    exp = -sum(s.export_kwh for s in steps) * EXPORT
    return PlanResult(
        status="Optimal",
        objective_eur=imp + exp,
        breakdown=ObjectiveBreakdown(imp, exp, 0.0, 0.0, 0.0, 0.0),
        steps=tuple(steps),
        end_soc_kwh=steps[-1].soc_kwh,
        curtailed_kwh=0.0,
        forced_spill_kwh=0.0,
    )


def test_minimum_is_the_controllable_minimum() -> None:
    assert CAP.min_controllable_quarter_kwh == pytest.approx(0.075)


def test_small_discharge_becomes_hold_with_reason_soc_and_cost() -> None:
    plan = _plan(
        [
            _step(0),
            _step(1, imp=LOAD - 0.04, dis=0.04, soc=4.96),
            _step(2, soc=4.96),
            _step(3, soc=4.96),
        ]
    )
    out, reasons = round_to_hold(plan, CAP, _problem())
    assert reasons == {1: BELOW_MINIMUM}
    s1 = out.steps[1]
    assert s1.discharge_ac_kwh == 0.0 and s1.import_kwh == pytest.approx(LOAD)
    # SoC path follows the hold: no battery flow anywhere.
    assert [s.soc_kwh for s in out.steps] == pytest.approx([5.0] * 4)
    assert out.end_soc_kwh == pytest.approx(5.0)
    # Cost follows: 4 quarters of pure grid import.
    assert out.breakdown.import_eur == pytest.approx(4 * LOAD * IMPORT)
    assert out.objective_eur == pytest.approx(4 * LOAD * IMPORT)
    assert out.objective_eur > plan.objective_eur  # rounding costs value
    assert out.raw is None
    # The rounded plan is executable.
    prices = [IMPORT] * 4
    errors = [
        v
        for v in check_plan(out, CAP.plan_limits(), prices, DT)
        if v.severity == "error"
    ]
    assert errors == []


def test_small_discharge_with_export_cuts_export_before_import() -> None:
    # 0.03 kWh discharge, of which 0.01 kWh was exported: the export goes first.
    plan = _plan([_step(0, imp=LOAD - 0.02, exp=0.01, dis=0.03, soc=4.9)])
    out, reasons = round_to_hold(plan, CAP, _problem(1))
    assert reasons == {0: BELOW_MINIMUM}
    assert out.steps[0].export_kwh == 0.0
    assert out.steps[0].import_kwh == pytest.approx(LOAD)
    assert out.breakdown.export_eur == 0.0


def test_small_charge_becomes_hold() -> None:
    plan = _plan([_step(0, imp=LOAD + 0.05, charge=0.05, soc=5.04)])
    out, reasons = round_to_hold(plan, CAP, _problem(1))
    assert reasons == {0: BELOW_MINIMUM}
    assert out.steps[0].charge_ac_kwh == 0.0
    assert out.steps[0].import_kwh == pytest.approx(LOAD)
    assert out.steps[0].soc_kwh == pytest.approx(5.0)


def test_quarter_at_or_above_minimum_is_kept() -> None:
    at = CAP.min_controllable_quarter_kwh
    plan = _plan([_step(0, imp=LOAD - at, dis=at, soc=4.9)])
    out, reasons = round_to_hold(plan, CAP, _problem(1))
    assert reasons == {} and out is plan


def test_zero_battery_quarters_are_not_reasons() -> None:
    plan = _plan([_step(0), _step(1)])
    out, reasons = round_to_hold(plan, CAP, _problem(2))
    assert reasons == {} and out is plan


def test_later_quarters_follow_the_carried_soc() -> None:
    plan = _plan(
        [
            _step(0, imp=LOAD + 0.05, charge=0.05, soc=5.05),
            _step(1, imp=0.0, dis=LOAD, soc=4.5),
        ]
    )
    out, reasons = round_to_hold(plan, CAP, _problem(2))
    assert list(reasons) == [0]
    # Step 1 is kept; its SoC starts from 5.0, not from the unrounded 5.05.
    assert out.steps[1].discharge_ac_kwh == LOAD
    assert out.steps[1].soc_kwh < 5.0 - LOAD
    assert out.end_soc_kwh == out.steps[1].soc_kwh


@pytest.mark.parametrize("n", [8, 48, 95])
def test_short_horizons_round_without_raising(n: int) -> None:
    plan = _plan([_step(i, imp=LOAD + 0.05, charge=0.05, soc=5.05) for i in range(n)])
    out, reasons = round_to_hold(plan, CAP, _problem(n))
    assert len(out.steps) == n
    assert list(reasons) == list(range(n))


# --- charge campaign minimum (invented prices) ---------------------------------


def _charge_problem(prices: list[float], wear: float = 0.0) -> Problem:
    n = len(prices)
    battery = BatterySpec(
        capacity_kwh=10.0,
        min_soc_frac=0.1,
        max_soc_frac=0.95,
        wear_eur_per_dc_kwh=wear,
    )
    return Problem(
        steps=n,
        step_h=DT,
        import_price=prices,
        export_price=[min(p, EXPORT) for p in prices],
        load_kwh=[LOAD] * n,
        pv_kwh=[0.0] * n,
        battery=battery,
        inverter=INV,
        soc0_kwh=5.0,
    )


def _charge_plan(charges: list[float]) -> PlanResult:
    return _plan([_step(i, imp=LOAD + c, charge=c) for i, c in enumerate(charges)])


def test_small_flat_price_charge_block_is_held() -> None:
    plan = _charge_plan([0.0, 0.2, 0.2, 0.0, 0.0, 0.0])
    out, reasons = round_to_hold(
        plan, CAP, _charge_problem([0.20] * 6), min_campaign_kwh=1.0
    )
    assert reasons == {1: BELOW_MINIMUM, 2: BELOW_MINIMUM}
    assert all(s.charge_ac_kwh == 0.0 for s in out.steps)


def test_block_at_the_minimum_is_kept() -> None:
    plan = _charge_plan([0.5, 0.5, 0.0, 0.0])
    out, reasons = round_to_hold(
        plan, CAP, _charge_problem([0.20] * 4), min_campaign_kwh=1.0
    )
    assert reasons == {} and out is plan


def test_wide_spread_small_block_is_still_charged() -> None:
    plan = _charge_plan([0.2, 0.2, 0.0, 0.0])
    prices = [0.05, 0.05, 0.30, 0.60]
    out, reasons = round_to_hold(
        plan, CAP, _charge_problem(prices), min_campaign_kwh=1.0
    )
    assert reasons == {} and out is plan


def test_spread_eaten_by_wear_and_losses_is_held() -> None:
    plan = _charge_plan([0.2, 0.2, 0.0, 0.0])
    prices = [0.20, 0.20, 0.22, 0.22]
    _, reasons = round_to_hold(
        plan, CAP, _charge_problem(prices, wear=0.02), min_campaign_kwh=1.0
    )
    assert set(reasons) == {0, 1}


def test_ongoing_block_just_below_the_minimum_is_kept_by_hysteresis() -> None:
    plan = _charge_plan([0.0, 0.4, 0.4, 0.0, 0.0])  # 0.8 kWh, minimum 1.0
    problem = _charge_problem([0.20] * 5)
    kw = {"min_campaign_kwh": 1.0, "hysteresis_kwh": 0.25}
    _, fresh = round_to_hold(plan, CAP, problem, **kw)
    assert set(fresh) == {1, 2}
    out, ongoing = round_to_hold(plan, CAP, problem, previous_charging={1}, **kw)
    assert ongoing == {} and out is plan


def test_ongoing_block_far_below_the_minimum_is_still_held() -> None:
    plan = _charge_plan([0.0, 0.2, 0.0, 0.0])
    _, reasons = round_to_hold(
        plan,
        CAP,
        _charge_problem([0.20] * 4),
        min_campaign_kwh=1.0,
        hysteresis_kwh=0.25,
        previous_charging={1},
    )
    assert set(reasons) == {1}


def test_separate_runs_are_judged_separately() -> None:
    plan = _charge_plan([0.6, 0.6, 0.0, 0.2, 0.0])
    _, reasons = round_to_hold(
        plan, CAP, _charge_problem([0.20] * 5), min_campaign_kwh=1.0
    )
    assert set(reasons) == {3}


def _recovery_plan(*charges: float) -> PlanResult:
    n = len(charges)
    steps = [_step(i, imp=LOAD + c, charge=c) for i, c in enumerate(charges)]
    steps += [_step(i) for i in range(n, 4)]
    return _plan(steps)


def test_recovery_charge_below_the_minimum_is_not_rounded() -> None:
    plan = _recovery_plan(0.9)
    out, reasons = round_to_hold(
        plan, CAP, _problem(), min_campaign_kwh=1.0, recovery_kwh=0.86
    )
    assert reasons == {} and out is plan


def test_non_recovery_charge_below_the_minimum_is_still_rounded() -> None:
    plan = _recovery_plan(0.9)
    out, reasons = round_to_hold(plan, CAP, _problem(), min_campaign_kwh=1.0)
    assert reasons == {0: BELOW_MINIMUM}
    assert out.steps[0].charge_ac_kwh == 0.0


def test_charge_beyond_the_shortfall_budget_keeps_the_minimum() -> None:
    # 0.9 covers the shortfall; the later 0.05 run is beyond it and rounded.
    plan = _plan(
        [
            _step(0, imp=LOAD + 0.9, charge=0.9),
            _step(1),
            _step(2, imp=LOAD + 0.05, charge=0.05),
            _step(3),
        ]
    )
    _, reasons = round_to_hold(
        plan, CAP, _problem(), min_campaign_kwh=1.0, recovery_kwh=0.86
    )
    assert reasons == {2: BELOW_MINIMUM}


def test_hold_rounding_keeps_penalty_eur_and_per_load_sum() -> None:
    from dataclasses import replace

    from tests.ems.test_joint_flexible_loads import N, _boiler
    from tests.ems.test_joint_flexible_loads import _problem as _joint_problem

    boiler = replace(_boiler(), start_temp_c=61.0, t_max_c=60.0)
    problem = _joint_problem([boiler], import_price=[IMPORT] * N, pv_kwh=[0.0] * N)
    plan = solve_plan(problem)
    assert plan.breakdown.penalty_eur > 100.0
    rounded, _ = round_to_hold(plan, CAP, problem)
    b = rounded.breakdown
    assert b.penalty_eur == plan.breakdown.penalty_eur
    assert sum(b.per_load_eur.values()) == pytest.approx(b.total_eur, abs=1e-6)
