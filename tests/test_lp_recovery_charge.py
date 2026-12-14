"""Unconfirmed-tariff block: grid charging only up to the reserve shortfall."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.emergency_reserve import runtime as rt
from custom_components.alpha_ems_manager.ems.optimizer import Problem, build_and_solve
from custom_components.alpha_ems_manager.ems.optimizer.model import (
    recovery_shortfall_kwh,
)
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerInputs

CAP = 10.0
N = 6


def _problem(**kw) -> Problem:
    base = {
        "steps": N,
        "step_h": 1.0,
        "import_price": [0.30, 0.10, 0.20, 0.40, 0.15, 0.25],
        "export_price": [0.0] * N,
        "load_kwh": [0.0] * N,
        "pv_kwh": [0.0] * N,
        "battery": BatterySpec(
            capacity_kwh=CAP,
            min_soc_frac=0.1,
            max_soc_frac=0.9,
            bands=(EfficiencyBand(5.0, 1.0, 1.0),),
        ),
        "inverter": InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        "soc0_kwh": 3.0,
        "emergency_floor_frac": (0.5,) * N,
        "block_arbitrage": True,
    }
    base.update(kw)
    return Problem(**base)


def _grid(sol) -> float:
    return float(np.sum(sol.charge_ac_kwh))


def test_shortfall_is_grid_charged_and_capped() -> None:
    p = _problem(recovery_grid_charge_kwh=2.0)
    assert recovery_shortfall_kwh(p) == pytest.approx(2.0)
    sol = build_and_solve(p)
    assert _grid(sol) <= 2.0 + 1e-6
    assert _grid(sol) == pytest.approx(2.0, abs=1e-6)
    # step 0 ends at the start SoC by construction; the floor holds after it
    assert np.all(sol.soc_kwh[1:] >= 5.0 - 1e-6)


def test_block_without_recovery_is_unchanged() -> None:
    sol = build_and_solve(_problem())
    assert _grid(sol) == pytest.approx(0.0, abs=1e-9)
    assert sol.emergency_floor_capped is True


def test_soc_above_floor_plans_no_grid_charge() -> None:
    p = _problem(soc0_kwh=6.0, emergency_floor_frac=(0.5,) * N)
    assert recovery_shortfall_kwh(p) == 0.0
    sol = build_and_solve(replace(p, recovery_grid_charge_kwh=0.0))
    assert _grid(sol) == pytest.approx(0.0, abs=1e-9)
    # an unused budget must not make the LP charge from the grid either
    sol = build_and_solve(replace(p, recovery_grid_charge_kwh=2.0))
    assert _grid(sol) == pytest.approx(0.0, abs=1e-9)


def test_recovery_energy_does_not_depend_on_prices() -> None:
    a = build_and_solve(_problem(recovery_grid_charge_kwh=2.0))
    b = build_and_solve(
        _problem(
            recovery_grid_charge_kwh=2.0,
            import_price=[0.9, 0.8, 0.05, 0.7, 0.6, 0.5],
        )
    )
    assert _grid(a) == pytest.approx(_grid(b), abs=1e-6)
    assert _grid(a) == pytest.approx(2.0, abs=1e-6)


@pytest.mark.parametrize(
    "kw",
    [{"allow_grid_charging": False}, {"grid_charge_write_path": False}],
)
def test_no_grid_charge_without_permission_or_write_path(kw) -> None:
    p = _problem(recovery_grid_charge_kwh=2.0, **kw)
    assert recovery_shortfall_kwh(p) == 0.0
    sol = build_and_solve(p)
    assert _grid(sol) == pytest.approx(0.0, abs=1e-9)


def test_unblocked_shortfall_is_reported_and_the_plan_stays_feasible() -> None:
    # Since #1688 the shortfall no longer needs a tariff block.
    base = _problem(block_arbitrage=False)
    assert recovery_shortfall_kwh(base) > 0.0
    a = build_and_solve(base)
    b = build_and_solve(replace(base, recovery_grid_charge_kwh=0.5))
    assert a.status == b.status == "Optimal"
    # Start at the floor: the recovery value only opens a capped extra path.
    assert (a.soc_kwh >= a.physical_floor_kwh - 1e-6).all()
    assert (b.soc_kwh >= b.physical_floor_kwh - 1e-6).all()


def test_export_under_the_block_stays_limited_to_pv_surplus() -> None:
    p = _problem(
        recovery_grid_charge_kwh=2.0,
        export_price=[0.9] * N,
        pv_kwh=[0.0, 0.0, 1.0, 0.0, 0.0, 0.0],
        soc0_kwh=3.0,
        import_price=[1.0] * N,
    )
    sol = build_and_solve(p)
    assert float(np.sum(sol.export_kwh)) <= 1.0 + 1e-6


def test_pv_charging_and_discharge_offset_import_stay_free() -> None:
    p = _problem(
        recovery_grid_charge_kwh=2.0,
        soc0_kwh=3.0,
        emergency_floor_frac=(0.3,) * N,
        pv_kwh=[4.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        load_kwh=[0.0, 0.0, 0.0, 1.0, 1.0, 0.0],
        import_price=[0.1, 0.1, 0.1, 0.5, 0.5, 0.1],
    )
    sol = build_and_solve(p)
    # PV surplus charges the battery and the battery serves the later load
    assert float(np.sum(sol.import_kwh)) <= 1e-6 + 0.0
    assert float(np.sum(sol.discharge_ac_kwh)) > 0.5


def _inputs(problem: Problem) -> PlannerInputs:
    return PlannerInputs(
        problem=problem,
        soc_kwh=problem.soc0_kwh,
        expected_soc_kwh=None,
        price_set_id="x",
        forecast_stamp=None,
        fallback_problem=replace(problem),
    )


@pytest.mark.parametrize("block", [True, False])
def test_runtime_sets_the_recovery_value_where_floors_are_applied(block) -> None:
    inputs = _inputs(
        _problem(block_arbitrage=block, emergency_floor_frac=None, soc0_kwh=3.0)
    )
    out = rt.EmergencyReserveRuntime._with_floors(inputs, (0.5,) * N)
    want = 2.0
    assert out.problem.recovery_grid_charge_kwh == pytest.approx(want)
    assert out.fallback_problem.recovery_grid_charge_kwh == pytest.approx(want)
