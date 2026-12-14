"""recovery_floor_frac sizes the recovery budget and never adds an LP floor."""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import Problem, solve_plan
from custom_components.alpha_ems_manager.ems.optimizer import model as m

N = 8
BATTERY = BatterySpec(capacity_kwh=10.0, min_soc_frac=0.2, max_soc_frac=0.95)
INV = InverterSpec(max_ac_kw=5.0, curtail_supported=False)


def _problem(**kw) -> Problem:
    base = {
        "steps": N,
        "step_h": 0.25,
        "import_price": [0.1, 0.4] * (N // 2),
        "export_price": [0.05] * N,
        "load_kwh": [0.3] * N,
        "pv_kwh": [0.0] * N,
        "battery": BATTERY,
        "inverter": INV,
        "soc0_kwh": 5.0,
    }
    base.update(kw)
    return Problem(**base)


def _shortfall_problem(**kw) -> Problem:
    return _problem(
        soc0_kwh=1.0,
        block_arbitrage=True,
        allow_grid_charging=True,
        grid_charge_write_path=True,
        **kw,
    )


def test_recovery_floor_sizes_the_budget():
    p = _shortfall_problem(recovery_floor_frac=(0.2,) * N)
    assert m.recovery_shortfall_kwh(p) == pytest.approx(1.0)


def test_recovery_floor_wins_over_emergency_floor():
    p = _shortfall_problem(
        recovery_floor_frac=(0.2,) * N, emergency_floor_frac=(0.5,) * N
    )
    assert m.recovery_shortfall_kwh(p) == pytest.approx(1.0)


def test_budget_is_capped_at_max_soc():
    p = _shortfall_problem(recovery_floor_frac=(1.0,) * N)
    assert m.recovery_shortfall_kwh(p) == pytest.approx(9.5 - 1.0)


def test_recovery_floor_length_is_validated():
    with pytest.raises(ValueError, match="recovery_floor_frac"):
        solve_plan(_problem(recovery_floor_frac=(0.2,)))


def test_applied_floors_ignore_recovery_floor():
    base = _shortfall_problem()
    with_rec = dataclasses.replace(base, recovery_floor_frac=(0.9,) * N)
    ub = np.zeros(1)
    assert m._applied_floors(with_rec, ub, {}, [], frozenset()) == (None, False)
    assert m._applied_floors(base, ub, {}, [], frozenset()) == (None, False)


def test_lp_result_is_identical_without_block():
    base = _problem()
    other = dataclasses.replace(base, recovery_floor_frac=(0.2,) * N)
    a, b = solve_plan(base), solve_plan(other)
    assert a.steps == b.steps
    assert a.objective_eur == b.objective_eur


def test_recovery_soc0_sizes_the_budget_but_not_the_lp():
    base = _shortfall_problem(recovery_floor_frac=(0.2,) * N)
    base = dataclasses.replace(base, soc0_kwh=2.0)  # clamped LP start
    assert m.recovery_shortfall_kwh(base) == 0.0
    measured = dataclasses.replace(base, recovery_soc0_kwh=1.0)
    assert m.recovery_shortfall_kwh(measured) == pytest.approx(1.0)
    nan = dataclasses.replace(base, recovery_soc0_kwh=float("nan"))
    assert m.recovery_shortfall_kwh(nan) == 0.0
    unblocked = dataclasses.replace(
        base, block_arbitrage=False, allow_grid_charging=True
    )
    other = dataclasses.replace(unblocked, recovery_soc0_kwh=1.0)
    a, b = solve_plan(unblocked), solve_plan(other)
    assert a.steps == b.steps
    assert a.objective_eur == b.objective_eur
