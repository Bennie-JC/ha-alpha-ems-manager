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
from custom_components.alpha_ems_manager.ems.optimizer.hold_value import hold_value_eur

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
