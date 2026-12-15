"""Reserve floor in the LP, the physical inverter cutoff and the reserve cost.

Short synthetic horizon (invented data) so the solves stay fast.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, date, datetime

import numpy as np
import pytest

from custom_components.alpha_ems_manager.alphaess_device import (
    build_command,
    device_cutoff_percent,
)
from custom_components.alpha_ems_manager.const import (
    ACTION_DISCHARGE,
    CONF_EMERGENCY_RESERVE_ENABLED,
)
from custom_components.alpha_ems_manager.control import ControlIntent
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.emergency_reserve.cost import (
    ReserveCost,
    reserve_cost,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.runtime import (
    EmergencyReserveRuntime,
    physical_floor_percent,
)
from custom_components.alpha_ems_manager.ems.optimizer import Problem, build_and_solve

from ..test_emergency_reserve_runtime import NOW, ON, _coord, _inputs
from .conftest import requires_solver

pytestmark = requires_solver

CAP = 10.0
PHYSICAL_FRAC = 0.1
EMERGENCY_FRAC = 0.8
FLOORED = (0.0, 0.0, 0.0, EMERGENCY_FRAC, EMERGENCY_FRAC, EMERGENCY_FRAC)


def _problem(**kw) -> Problem:
    base = {
        "steps": 6,
        "step_h": 1.0,
        # Cheap early, expensive later: without a floor the LP discharges.
        "import_price": [0.05, 0.05, 0.05, 0.40, 0.40, 0.40],
        "export_price": [0.0] * 6,
        "load_kwh": [0.0, 0.0, 0.0, 1.0, 1.0, 1.0],
        "pv_kwh": [0.0] * 6,
        "battery": BatterySpec(
            capacity_kwh=CAP,
            min_soc_frac=PHYSICAL_FRAC,
            max_soc_frac=0.9,
            bands=(EfficiencyBand(5.0, 0.95, 0.95),),
        ),
        "inverter": InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        "soc0_kwh": 5.0,
    }
    base.update(kw)
    return Problem(**base)


def _intent(floor_soc_percent: float) -> ControlIntent:
    return ControlIntent(
        action=ACTION_DISCHARGE,
        energy_ac_kwh=0.5,
        average_power_kw=0.5,
        interval_hours=1.0,
        floor_soc_percent=floor_soc_percent,
        energy_limit_bound=False,
        horizon_minutes=60,
        target_day=date(2026, 6, 15),
        start_index=3,
        built_at=datetime(2026, 6, 15, 12, 0, tzinfo=UTC),
        reason="integration_test",
        policy="reserve_guard",
        policy_version=1,
    )


def test_soc_path_respects_the_emergency_floor_in_every_floored_quarter() -> None:
    sol = build_and_solve(_problem(emergency_floor_frac=FLOORED))
    assert sol.status == "Optimal"
    assert sol.emergency_floor_capped is False
    floors = sol.emergency_floor_kwh
    assert floors is not None
    assert floors == pytest.approx((1.0, 1.0, 1.0, 8.0, 8.0, 8.0))
    assert sol.physical_floor_kwh == pytest.approx(PHYSICAL_FRAC * CAP)
    assert np.all(np.asarray(sol.soc_kwh) >= np.asarray(floors) - 1e-6)
    assert np.all(np.asarray(sol.soc_kwh)[3:] >= EMERGENCY_FRAC * CAP - 1e-6)


def test_floor_above_capacity_is_capped() -> None:
    sol = build_and_solve(_problem(emergency_floor_frac=(1.5,) * 6))
    assert sol.emergency_floor_capped is True
    floors = sol.emergency_floor_kwh
    assert floors is not None
    assert max(floors) <= CAP + 1e-9
    assert np.all(np.asarray(sol.soc_kwh) >= PHYSICAL_FRAC * CAP - 1e-6)


def test_device_cutoff_uses_the_physical_floor_never_the_emergency_floor() -> None:
    problem = _problem(emergency_floor_frac=FLOORED)
    configured_percent = problem.battery.min_soc_frac * 100.0
    # Reserve on: max(manual minimum, cutoff, protection), not the level floor.
    physical_percent = physical_floor_percent(
        configured_percent, {CONF_EMERGENCY_RESERVE_ENABLED: True}
    )
    assert physical_percent == pytest.approx(max(configured_percent, 4.0))
    # Reserve off: the manual minimum sets the floor.
    assert physical_floor_percent(configured_percent, {}) == pytest.approx(
        configured_percent
    )
    emergency_percent = EMERGENCY_FRAC * 100.0

    command = build_command(_intent(physical_percent))

    assert command.cutoff_soc_percent == device_cutoff_percent(physical_percent)
    assert command.cutoff_soc_percent != device_cutoff_percent(emergency_percent)
    assert command.cutoff_soc_percent < emergency_percent


def test_reserve_cost_equals_the_objective_difference_to_a_floorless_solve() -> None:
    problem = _problem(emergency_floor_frac=FLOORED)
    floored = build_and_solve(problem)
    floorless = build_and_solve(dataclasses.replace(problem, emergency_floor_frac=None))

    cost = reserve_cost(
        problem,
        build_and_solve,
        first_objective=floored.objective,
        elapsed_s=0.0,
        budget_s=60.0,
    )

    assert cost.reason == "ok"
    assert cost.value_eur is not None
    assert cost.value_eur >= 0.0
    assert cost.value_eur > 0.0  # the floor really binds in this scenario
    assert cost.value_eur == pytest.approx(
        floored.objective - floorless.objective, abs=0.005
    )


def test_no_emergency_floor_costs_nothing() -> None:
    problem = _problem(emergency_floor_frac=None)
    sol = build_and_solve(problem)
    cost = reserve_cost(
        problem,
        build_and_solve,
        first_objective=sol.objective,
        elapsed_s=0.0,
        budget_s=60.0,
    )
    assert cost == ReserveCost(0.0, "no emergency floor")


async def test_failed_reserve_calculation_keeps_the_protection_floor(monkeypatch):
    from custom_components.alpha_ems_manager.ems.emergency_reserve import runtime as rt

    def boom(*args, **kwargs):
        raise ValueError("sizing failed")

    monkeypatch.setattr(rt, "size_reserve_with_basis", boom)
    percent = physical_floor_percent(20.0, ON)
    inputs = _inputs(min_soc=percent)
    runtime = EmergencyReserveRuntime()
    out = await runtime.async_prepare(_coord(ON), ON, NOW, inputs)
    # With a backup the failed calculation gets the flat fallback floors.
    assert runtime.reserve_source == "fallback"
    floors = out.problem.emergency_floor_frac
    assert floors is not None and min(floors) >= percent / 100.0

    # The problem still solves and never plans below the floor.
    sol = build_and_solve(
        _problem(
            emergency_floor_frac=None,
            load_kwh=[0.0, 0.0, 0.0, 3.0, 3.0, 3.0],
            battery=BatterySpec(
                capacity_kwh=CAP,
                min_soc_frac=percent / 100.0,
                max_soc_frac=0.9,
                bands=(EfficiencyBand(5.0, 0.95, 0.95),),
            ),
        )
    )
    assert np.all(sol.soc_kwh >= percent / 100.0 * CAP - 1e-6)

    command = build_command(_intent(percent))
    assert command.cutoff_soc_percent >= device_cutoff_percent(percent)
