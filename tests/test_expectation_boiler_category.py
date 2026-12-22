"""The planned ``boiler_buffer`` load counts as boiler energy (#3508).

Synthetic data only. Goes through ``build_plan_view`` (the real call site of
``build_expectation``) and the expected-boiler sensor.
"""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.ems.optimizer.result import (
    ObjectiveBreakdown,
    PlanResult,
    StepPlan,
)
from custom_components.alpha_ems_manager.ems_plan_view import build_plan_view

TZ = ZoneInfo("Europe/Amsterdam")
N = 192
NOW = datetime(2026, 6, 10, 0, 0, tzinfo=TZ)
OTHERS = {
    "ev": (4.0,) * 8 + (0.0,) * (N - 8),
    "airco": (0.5,) * N,
    "washer": (0.2,) * N,
}


def _view(loads):
    steps = tuple(StepPlan(i, 0.3, 0.0, 0, 0, 0.2, 0, 0, 0, 0) for i in range(N))
    plan = PlanResult(
        "optimal",
        0.0,
        ObjectiveBreakdown(0, 0, 0, 0, 0, 0),
        steps,
        0.0,
        0.0,
        0.0,
        loads=loads,
    )
    problem = SimpleNamespace(
        step_h=0.25,
        import_price=[0.3] * N,
        export_price=[0.05] * N,
        load_kwh=[0.1] * N,
        pv_kwh=[0.0] * N,
        soc0_kwh=1.0,
    )
    return build_plan_view(plan, problem, NOW, TZ)


def _coordinator(view):
    return SimpleNamespace(
        lp_plan_view=lambda: view,
        display_plan_view=lambda: view,
        today_forecast=SimpleNamespace(
            actual_so_far_kwh=0.0, forecast_remaining_kwh=None
        ),
        tomorrow_forecast=None,
        ev_configured=False,
        data={},
    )


def test_boiler_buffer_feeds_the_expected_boiler_sensor() -> None:
    # 2 kW for 96 quarters (24 h at 0.25 h) = 48 kWh today; 1 kW tomorrow = 24.
    loads = {"boiler_buffer": (2.0,) * 96 + (1.0,) * 96}
    coordinator = _coordinator(_view(loads))
    sensor = sensor_module.EXPECTATION_BOILER_SENSOR
    assert sensor.value_fn(coordinator) == pytest.approx(12.0 * 4, abs=0.01)
    attrs = sensor.attributes_fn(coordinator)
    assert attrs["tomorrow_kwh"] == pytest.approx(24.0, abs=0.01)
    assert attrs["covers"] == "plan_remaining_today"


def test_no_boiler_energy_keeps_unknown_not_planned() -> None:
    coordinator = _coordinator(_view({}))
    sensor = sensor_module.EXPECTATION_BOILER_SENSOR
    assert sensor.value_fn(coordinator) is None
    assert sensor.attributes_fn(coordinator)["unavailable_reason"] in (
        "not_planned",
        "not_configured",
    )


def test_other_categories_are_unchanged_by_the_boiler_buffer() -> None:
    without = _view(OTHERS).expectation.today
    with_boiler = _view({**OTHERS, "boiler_buffer": (1.0,) * N}).expectation.today
    for key in ("ev", "airco", "other"):
        assert with_boiler.components_kwh[key] == pytest.approx(
            without.components_kwh[key]
        )
    assert with_boiler.components_kwh["boiler"] == pytest.approx(24.0)
    assert "boiler" not in without.components_kwh
    assert with_boiler.base_kwh == pytest.approx(without.base_kwh)
