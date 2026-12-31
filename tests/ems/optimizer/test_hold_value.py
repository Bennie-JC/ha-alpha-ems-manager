"""Hold value of a plain LP hold row (synthetic problems, hand-computed)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager import const, ems_runner
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import (
    ObjectiveBreakdown,
    PlanResult,
    Problem,
    StepPlan,
)
from custom_components.alpha_ems_manager.ems.optimizer.hold_value import (
    hold_run_value_cumulative_eur,
    hold_value_eur,
)

from ..integration.conftest import requires_solver
from ..test_hold_quarter_end_to_end import _live_coord

ETA = 0.9
# Capacity 10 kWh, floor 10 % = 1.0 kWh.
BATTERY = BatterySpec(
    capacity_kwh=10.0,
    min_soc_frac=0.1,
    max_soc_frac=0.95,
    bands=(EfficiencyBand(5.0, ETA, ETA),),
)
INV = InverterSpec(max_ac_kw=5.0, curtail_supported=False)


def _problem(imp, exp=None, floor=None) -> Problem:
    n = len(imp)
    return Problem(
        steps=n,
        step_h=0.25,
        import_price=imp,
        export_price=exp if exp is not None else [0.0] * n,
        load_kwh=[1.0] * n,
        pv_kwh=[0.0] * n,
        battery=BATTERY,
        inverter=INV,
        soc0_kwh=5.0,
        emergency_floor_frac=floor,
    )


def _step(i, *, imp=1.0, exp=0.0, charge=0.0, dis=0.0, soc=5.0, pv=0.0, curt=0.0):
    return StepPlan(
        step=i,
        import_kwh=imp,
        export_kwh=exp,
        charge_ac_kwh=charge,
        discharge_ac_kwh=dis,
        pv_used_kwh=pv,
        curtailed_kwh=curt,
        spill_kwh=0.0,
        soc_kwh=soc,
        stored_energy_value_eur_kwh=0.0,
    )


def _plan(steps) -> PlanResult:
    return PlanResult(
        status="Optimal",
        objective_eur=0.0,
        breakdown=ObjectiveBreakdown(0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
        steps=tuple(steps),
        end_soc_kwh=steps[-1].soc_kwh,
        curtailed_kwh=0.0,
        forced_spill_kwh=0.0,
    )


def _hold_plan(n=3, **kw) -> PlanResult:
    return _plan([_step(i, **kw) for i in range(n)])


def test_ac1_value_is_energy_times_price_spread() -> None:
    problem = _problem([0.20, 0.35, 0.30])
    assert hold_value_eur(problem, _hold_plan(), 0) == pytest.approx(0.15)


def test_ac2_later_export_price_above_later_import_is_used() -> None:
    problem = _problem([0.20, 0.30, 0.30], exp=[0.0, 0.10, 0.28])
    # best_later is the later import (0.30), export 0.28 is lower.
    assert hold_value_eur(problem, _hold_plan(), 0) == pytest.approx(0.10)
    # A hand-made export above import at that step (as a test of the max).
    problem = _problem([0.20, 0.25, 0.25], exp=[0.0, 0.0, 0.24])
    assert hold_value_eur(problem, _hold_plan(), 0) == pytest.approx(0.05)
    problem = replace(problem, export_price=[0.0, 0.0, 0.4])
    assert hold_value_eur(problem, _hold_plan(), 0) == pytest.approx(0.20)


def test_ac3_not_later_dearer_gives_zero_never_negative() -> None:
    problem = _problem([0.30, 0.20, 0.25])
    assert hold_value_eur(problem, _hold_plan(), 0) == 0.0
    flat = _problem([0.30, 0.30, 0.30])
    assert hold_value_eur(flat, _hold_plan(), 0) == 0.0


def test_ac3_no_later_step_is_none() -> None:
    problem = _problem([0.20, 0.35, 0.30])
    assert hold_value_eur(problem, _hold_plan(), 2) is None


@pytest.mark.parametrize(
    "step",
    [
        _step(0, charge=1.0),
        _step(0, dis=1.0, imp=0.0),
        _step(0, exp=1.0, imp=0.0),
        _step(0, curt=1.0),
        _step(0, imp=0.0, pv=1.0, exp=1.0),
    ],
    ids=["charge", "discharge", "export", "curtail", "pv-export"],
)
def test_ac4_non_hold_step_is_none(step) -> None:
    problem = _problem([0.20, 0.35, 0.30])
    plan = _plan([step, _step(1), _step(2)])
    assert hold_value_eur(problem, plan, 0) is None


@pytest.mark.parametrize("k", [-1, 3, 99])
def test_ac4_out_of_range_k_is_none(k) -> None:
    assert hold_value_eur(_problem([0.2, 0.35, 0.3]), _hold_plan(), k) is None


def test_ac5_soc_at_the_floor_gives_zero() -> None:
    problem = _problem([0.20, 0.35, 0.30])
    assert hold_value_eur(problem, _hold_plan(soc=1.0), 0) == 0.0


def test_ac5_usable_energy_below_import_scales_with_eta() -> None:
    problem = _problem([0.20, 0.35, 0.30])
    # (1.5 - 1.0) * 0.9 = 0.45 kWh < import 1.0
    value = hold_value_eur(problem, _hold_plan(soc=1.5), 0)
    assert value == pytest.approx(0.45 * 0.15)


def test_ac5_emergency_floor_raises_the_floor() -> None:
    frac = (0.3, 0.3, 0.3)  # floor 3.0 kWh beats min_soc 1.0
    problem = _problem([0.20, 0.35, 0.30], floor=frac)
    value = hold_value_eur(problem, _hold_plan(soc=3.5), 0)
    assert value == pytest.approx(0.5 * ETA * 0.15)
    assert hold_value_eur(problem, _hold_plan(soc=3.0), 0) == 0.0


def test_ac5_emergency_floor_below_min_soc_is_ignored() -> None:
    problem = _problem([0.20, 0.35, 0.30], floor=(0.0, 0.0, 0.0))
    value = hold_value_eur(problem, _hold_plan(soc=1.5), 0)
    assert value == pytest.approx(0.45 * 0.15)


def test_ac7_threshold_constant() -> None:
    assert const.HOLD_MIN_VALUE_EUR == 0.01


# --- AC-6: the runner publishes the value ------------------------------------

ANCHOR = datetime(2027, 1, 5, 10, 0, tzinfo=UTC)


def _selector(problem):
    sel = ems_runner.LiveSelector.__new__(ems_runner.LiveSelector)
    sel.problem = problem
    return sel


def test_ac6_runner_value_derives_k_from_now_and_anchor() -> None:
    problem = _problem([0.20, 0.35, 0.30])
    sel = _selector(problem)
    plan = _hold_plan()
    now = ANCHOR + timedelta(minutes=16)  # step 1: hold, later 0.30 < 0.35 -> 0
    assert sel._hold_value_at(plan, ANCHOR, now) == 0.0
    assert sel._hold_value_at(plan, ANCHOR, ANCHOR) == pytest.approx(0.15)


def test_ac6_runner_value_is_none_for_non_hold_without_problem_or_on_error() -> None:
    problem = _problem([0.20, 0.35, 0.30])
    plan = _plan([_step(0, charge=1.0), _step(1), _step(2)])
    assert _selector(problem)._hold_value_at(plan, ANCHOR, ANCHOR) is None
    assert _selector(None)._hold_value_at(_hold_plan(), ANCHOR, ANCHOR) is None
    broken = _selector(problem)
    assert broken._hold_value_at(MagicMock(steps=None), ANCHOR, ANCHOR) is None
    assert broken._hold_value_at(_hold_plan(), ANCHOR, None) is None


# --- AC-6 through the runner path (LiveSelector.select on a solved plan) -----


@requires_solver
@pytest.mark.parametrize("flag", [True, False])
def test_ac6_select_publishes_the_value_for_a_hold_row_only(flag) -> None:
    import asyncio

    coord, selector, now, _seen = _live_coord(flag)
    asyncio.run(coord._async_live_targets(now, MagicMock()))
    if flag:
        # A hold row on the solved plan: the value equals the pure function on
        # the same (rounded) plan and the step covering ``now``.
        assert selector.current_row_action == "hold"
        _plan_in, rounded, _reasons, _rec, _key = selector._held
        value = selector.current_row_hold_value_eur
        assert isinstance(value, float)
        assert value > 0.0
        assert value == pytest.approx(hold_value_eur(selector.problem, rounded, 0))
    else:
        assert selector.current_row_hold_value_eur is None


@requires_solver
def test_ac6_select_resets_the_value_on_both_reset_paths() -> None:
    import asyncio

    coord, selector, now, _seen = _live_coord(True)
    asyncio.run(coord._async_live_targets(now, MagicMock()))
    assert selector.current_row_hold_value_eur is not None
    # Reset path 1: ``discard_plan`` forgets the held plan and the live row.
    selector.discard_plan()
    assert selector.current_row_hold_value_eur is None
    # Reset path 2: a later select (own steering) clears the previous value.
    asyncio.run(coord._async_live_targets(now, MagicMock()))
    assert selector.current_row_hold_value_eur is not None
    selector.select(const.STEERING_ALPHAESS_OWN, None, now)
    assert selector.current_row_hold_value_eur is None


@requires_solver
def test_ac6_select_publishes_none_without_a_problem() -> None:
    import asyncio

    coord, selector, now, _seen = _live_coord(True)
    selector.problem = None
    asyncio.run(coord._async_live_targets(now, MagicMock()))
    assert selector.current_row_action == "hold"
    assert selector.current_row_hold_value_eur is None


def _old_sum(problem, plan) -> float:
    values = [hold_value_eur(problem, plan, k) for k in range(len(plan.steps))]
    return sum(v for v in values if v is not None)


def test_cumulative_cap_is_one_budget_over_the_run() -> None:
    # Budget (5 - 1) * 0.9 = 3.6 kWh; 6 flat hold quarters import 1 kWh each.
    imp = [0.20] * 6 + [0.40]
    problem = _problem(imp)
    plan = _plan([_step(i) for i in range(6)] + [_step(6, imp=0.0, dis=1.0)])
    single = 3.6 * 0.20
    cumulative = hold_run_value_cumulative_eur(problem, plan)
    assert cumulative == pytest.approx(single)
    assert cumulative <= single + 1e-9
    assert _old_sum(problem, plan) == pytest.approx(6 * 1.0 * 0.20)  # larger


def test_cumulative_equals_old_sum_when_the_budget_is_not_binding() -> None:
    problem = _problem([0.20, 0.20, 0.35])
    plan = _plan([_step(0, imp=0.5), _step(1, imp=0.5), _step(2, imp=0.0, dis=1.0)])
    assert hold_run_value_cumulative_eur(problem, plan) == pytest.approx(
        _old_sum(problem, plan)
    )


def test_cumulative_spends_the_budget_on_the_highest_spread_first() -> None:
    # Budget 0.9 kWh (soc 2.0, floor 1.0, eta 0.9). Spreads: 0.10, 0.30.
    problem = _problem([0.30, 0.10, 0.40])
    plan = _plan(
        [
            _step(0, imp=0.9, soc=2.0),
            _step(1, imp=0.9, soc=2.0),
            _step(2, imp=0.0, soc=2.0, dis=1.0),
        ]
    )
    assert hold_run_value_cumulative_eur(problem, plan) == pytest.approx(0.9 * 0.30)


def test_cumulative_none_and_zero_cases() -> None:
    problem = _problem([0.20, 0.35, 0.30])
    discharge = _plan([_step(i, imp=0.0, dis=1.0) for i in range(3)])
    assert hold_run_value_cumulative_eur(problem, discharge) is None
    last_only = _plan([_step(0, imp=0.0, dis=1.0), _step(1, imp=0.0, dis=1.0)])
    assert hold_run_value_cumulative_eur(_problem([0.2, 0.3]), last_only) is None
    flat = _problem([0.30, 0.30, 0.30])
    assert hold_run_value_cumulative_eur(flat, _hold_plan()) == 0.0
    at_floor = _plan([_step(i, soc=1.0) for i in range(3)])
    assert hold_run_value_cumulative_eur(problem, at_floor) == 0.0


def test_cumulative_floor_uses_the_emergency_fraction() -> None:
    # Emergency floor 0.3 > min_soc 0.1: budget (5 - 3.0) * 0.9 = 1.8 kWh.
    problem = _problem([0.20, 0.20, 0.30, 0.40], floor=[0.3] * 4)
    plan = _plan([_step(i) for i in range(3)] + [_step(3, imp=0.0, dis=1.0)])
    # Quarters spread 0.20, 0.20, 0.10 (best later 0.40): 1.8 kWh over 1 kWh each.
    assert hold_run_value_cumulative_eur(problem, plan) == pytest.approx(
        1.0 * 0.20 + 0.8 * 0.20
    )


def test_ac2_shape_of_the_29_12_run_with_generic_numbers() -> None:
    # SoC 45.2 %, reserve 40 %, 67 flat hold quarters, now 0.194, peak 0.324,
    # eta 0.8888; generic 12 kWh battery (not any installation's data).
    battery = BatterySpec(
        capacity_kwh=12.0,
        min_soc_frac=0.4,
        max_soc_frac=0.95,
        bands=(EfficiencyBand(5.0, 0.8888, 0.8888),),
    )
    n = 68
    imp = [0.194] * 67 + [0.324]
    problem = replace(_problem(imp), battery=battery, soc0_kwh=12.0 * 0.452)
    soc = 12.0 * 0.452
    plan = _plan(
        [_step(i, imp=0.3, soc=soc) for i in range(67)]
        + [_step(67, imp=0.0, soc=soc, dis=1.0)]
    )
    assert len(plan.steps) == n
    corrected = hold_run_value_cumulative_eur(problem, plan)
    assert corrected <= 0.20
    assert _old_sum(problem, plan) > 1.0


def _falling_soc_run():
    # SoC falls over the run (discharge between holds): the first quarter's
    # budget (4.0 - 1.0) * 0.9 = 2.7 kWh exceeds later own caps. Before the fix
    # corrected (1.0 * 0.2 * 3) exceeded old (cap 0.9 kWh in the later ones).
    problem = _problem([0.20, 0.20, 0.20, 0.40])
    plan = _plan(
        [
            _step(0, imp=1.0, soc=4.0),
            _step(1, imp=1.0, soc=1.5),
            _step(2, imp=1.0, soc=1.5),
            _step(3, imp=0.0, soc=1.5, dis=1.0),
        ]
    )
    return problem, plan


def _rising_floor_run():
    problem = _problem([0.20, 0.20, 0.40], floor=[0.1, 0.4, 0.4])
    plan = _plan([_step(0), _step(1), _step(2, imp=0.0, dis=1.0)])
    return problem, plan


def _flat_run():
    problem = _problem([0.20] * 6 + [0.40])
    plan = _plan([_step(i) for i in range(6)] + [_step(6, imp=0.0, dis=1.0)])
    return problem, plan


def _mixed_spread_run():
    problem = _problem([0.30, 0.10, 0.25, 0.40])
    plan = _plan(
        [
            _step(0, imp=0.9, soc=2.0),
            _step(1, imp=0.9, soc=1.6),
            _step(2, imp=0.5, soc=2.0),
            _step(3, imp=0.0, soc=2.0, dis=1.0),
        ]
    )
    return problem, plan


@pytest.mark.parametrize(
    "build",
    [_falling_soc_run, _rising_floor_run, _flat_run, _mixed_spread_run],
)
def test_corrected_never_exceeds_old_for_the_same_quarters(build) -> None:
    problem, plan = build()
    corrected = hold_run_value_cumulative_eur(problem, plan)
    old = _old_sum(problem, plan)
    assert corrected is not None
    assert corrected <= old + 1e-9


def test_corrected_equals_old_when_nothing_binds() -> None:
    problem = _problem([0.20, 0.20, 0.35])
    plan = _plan([_step(0, imp=0.5), _step(1, imp=0.5), _step(2, imp=0.0, dis=1.0)])
    assert hold_run_value_cumulative_eur(problem, plan) == pytest.approx(
        _old_sum(problem, plan)
    )


def test_falling_soc_run_was_corrected_above_old_cause_is_budget_basis() -> None:
    problem, plan = _falling_soc_run()
    # Old: 1.0*0.2 + 0.9*0.2 (own cap (1.5-1)*0.9=0.45 -> 0.45*0.2 twice).
    assert _old_sum(problem, plan) == pytest.approx(0.2 * 1.0 + 2 * 0.45 * 0.2)
    assert hold_run_value_cumulative_eur(problem, plan) == pytest.approx(
        0.2 * 1.0 + 2 * 0.45 * 0.2
    )
