"""Safety pins for the degraded (unconfirmed supplier, market-price) plan.

The plan is display-only: the LP runs under the tariff block with the neutral
placeholder rules. Grid charging is limited to the reserve-shortfall recovery,
export is limited to PV surplus, the emergency floor holds and the controller
receives nothing from it.
"""

from __future__ import annotations

import asyncio
import dataclasses
from datetime import timedelta

import numpy as np
import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import STEERING_EMS_LP
from custom_components.alpha_ems_manager.ems.emergency_reserve import runtime as rt
from custom_components.alpha_ems_manager.ems.optimizer import (
    build_and_solve,
    solve_plan,
)
from custom_components.alpha_ems_manager.ems.optimizer.model import (
    recovery_shortfall_kwh,
)
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerInputs
from custom_components.alpha_ems_manager.ems_bridge import build_problem_inputs
from tests.test_ems_shadow_runner import (
    NOW,
    _coordinator,
    _snapshot,
    no_registry_cache,  # noqa: F401
)
from tests.test_ems_unconfirmed_market_plan import _market_only_view

pytestmark = pytest.mark.usefixtures("no_registry_cache", "announced_tax")


@pytest.fixture
def announced_tax(monkeypatch):
    """The bundled 2027 tax is confirmed since #3390: plan against announced.

    The degraded (market-only) view only exists while the 2027 tax is announced,
    so the fixture keeps the same safety behaviour under test.
    """
    from custom_components.alpha_ems_manager.ems_runtime import registry_notice
    from tests.announced_rules import ANNOUNCED_RULES

    monkeypatch.setattr(registry_notice, "effective_rules", lambda: ANNOUNCED_RULES)


FLOOR_FRAC = 0.5


def _degraded_problem(soc_frac: float, spread: bool = True):
    view = _market_only_view()
    if spread:
        view = dataclasses.replace(
            view,
            price_forecasts={
                d: dataclasses.replace(
                    f,
                    intervals=tuple(
                        dataclasses.replace(
                            iv,
                            market_price_eur_kwh=0.02 if iv.index % 8 < 4 else 0.6,
                        )
                        for iv in f.intervals
                    ),
                )
                for d, f in view.price_forecasts.items()
            },
        )
    problem = build_problem_inputs(_snapshot(view)).inputs.problem
    assert problem.block_arbitrage is True
    cap = problem.battery.capacity_kwh
    # Strictest case: grid charging allowed and a proven write path.
    problem = dataclasses.replace(
        problem,
        soc0_kwh=soc_frac * cap,
        recovery_soc0_kwh=soc_frac * cap,
        allow_grid_charging=True,
        grid_charge_write_path=True,
    )
    inputs = PlannerInputs(
        problem=problem,
        soc_kwh=problem.soc0_kwh,
        expected_soc_kwh=None,
        price_set_id="x",
        forecast_stamp=None,
        fallback_problem=dataclasses.replace(problem),
    )
    # The emergency-reserve runtime applies the floor and the recovery value.
    return rt.EmergencyReserveRuntime._with_floors(
        inputs, (FLOOR_FRAC,) * problem.steps
    ).problem


def test_shortfall_recovery_charge_is_the_only_grid_charge():
    problem = _degraded_problem(soc_frac=0.2)
    shortfall = recovery_shortfall_kwh(problem)
    assert shortfall > 0.0
    assert problem.recovery_grid_charge_kwh == pytest.approx(shortfall)
    plan = solve_plan(problem, time_limit_s=30)
    # The wide price spread must not buy more than the shortfall from the grid.
    grid = sum(step.grid_charge_kwh for step in plan.steps)
    assert grid <= shortfall + 1e-6
    assert grid == pytest.approx(shortfall, abs=1e-4)
    assert all(step.export_kwh <= step.pv_used_kwh + 1e-6 for step in plan.steps)


def test_soc_above_the_floor_plans_no_grid_charge_and_no_arbitrage():
    problem = _degraded_problem(soc_frac=0.8)
    assert recovery_shortfall_kwh(problem) == 0.0
    plan = solve_plan(problem, time_limit_s=30)
    for i, step in enumerate(plan.steps):
        assert step.grid_charge_kwh == pytest.approx(0.0, abs=1e-6)
        assert step.export_kwh <= float(problem.pv_kwh[i]) + 1e-6


def test_reserve_floor_is_respected_when_the_battery_starts_at_it():
    problem = _degraded_problem(soc_frac=FLOOR_FRAC)
    cap = problem.battery.capacity_kwh
    sol = build_and_solve(problem)
    assert np.all(np.asarray(sol.soc_kwh) >= FLOOR_FRAC * cap - 1e-6)


@pytest.mark.parametrize("soc_frac", [0.2, 0.8])
def test_controller_gets_nothing_from_the_display_plan(soc_frac):
    coord = _coordinator(lambda p, s: solve_plan(p, time_limit_s=s))
    outcome = asyncio.run(coord.ems_shadow.async_run(coord, NOW, _market_only_view()))
    assert outcome is not None and outcome.plan is not None
    selector = ems_runner.LiveSelector()
    targets = selector.select(
        STEERING_EMS_LP,
        outcome,
        NOW + timedelta(minutes=1),
        reserve_floor_kwh=soc_frac * 10.0,
        allow_grid_charging=True,
        guard=coord.ems_shadow.input_guard,
        tariffs=coord.ems_shadow.tariff_assessment,
    )
    assert targets == ()
    assert selector.blocked_reason == "blocked_unconfirmed_tariffs"
