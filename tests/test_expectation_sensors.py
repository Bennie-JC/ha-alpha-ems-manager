"""The component and plan expectation sensors read the central expectation only.

Synthetic data only. The sensors never recompute: each state is a field of
``coordinator.plan_view.expectation`` for today (the plan's remaining part).
"""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.const import (
    CONF_AIRCO_PLANNING_ENABLED,
    CONF_BOILER_PLANNING_ENABLED,
    CONF_EV_CHARGER_ENTITY,
    DOMAIN,
)
from custom_components.alpha_ems_manager.ems.optimizer.result import (
    ObjectiveBreakdown,
    PlanResult,
    StepPlan,
)
from custom_components.alpha_ems_manager.ems_plan_view import build_plan_view

from .entity_ids import EXPECTATION_ENTITIES, EXPECTATION_OPTIONAL_ENTITIES

TZ = ZoneInfo("Europe/Amsterdam")
N = 192
NOW = datetime(2026, 6, 10, 10, 7, tzinfo=TZ)
ACTUAL_SO_FAR = 1.5

BY_KEY = {
    d.key: d
    for d in (
        *sensor_module.EXPECTATION_SENSORS,
        sensor_module.EXPECTATION_HEATING_COOLING_SENSOR,
        sensor_module.EXPECTATION_BOILER_SENSOR,
        sensor_module.EXPECTATION_EV_SENSOR,
    )
}


def _view(loads: dict[str, tuple[float, ...]] | None = None):
    steps = tuple(StepPlan(i, 0.3, 0.0, 0, 0, 0.2, 0, 0, 0, 0) for i in range(N))
    plan = PlanResult(
        "optimal",
        0.0,
        ObjectiveBreakdown(0, 0, 0, 0, 0, 0),
        steps,
        0.0,
        0.0,
        0.0,
        loads=loads or {},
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


def _coordinator(view, ev: bool = False):
    return SimpleNamespace(
        lp_plan_view=lambda: view,
        today_forecast=SimpleNamespace(actual_so_far_kwh=ACTUAL_SO_FAR),
        ev_configured=ev,
        data={},
    )


def _value(coordinator, key: str):
    return BY_KEY[key].value_fn(coordinator)


FULL_LOADS = {
    "ev": (4.0,) * 8 + (0.0,) * (N - 8),
    "boiler": (1.0,) * N,
    "airco": (0.5,) * N,
    "washer": (0.2,) * N,  # not one of the named categories: "other"
}


def test_each_sensor_equals_its_expectation_field() -> None:
    view = _view(FULL_LOADS)
    day = view.expectation.today
    coordinator = _coordinator(view)
    assert _value(coordinator, "expected_base_load") == pytest.approx(
        day.base_kwh, abs=0.005
    )
    assert _value(coordinator, "expected_pv") == pytest.approx(day.pv_kwh, abs=0.005)
    assert _value(coordinator, "expected_heating_cooling") == pytest.approx(
        day.components_kwh["airco"], abs=0.005
    )
    assert _value(coordinator, "expected_boiler") == pytest.approx(
        day.components_kwh["boiler"], abs=0.005
    )
    assert _value(coordinator, "expected_ev_need") == pytest.approx(
        day.components_kwh["ev"], abs=0.005
    )
    assert day.pv_kwh > 0 and day.components_kwh["ev"] > 0


def test_parts_add_up_to_the_total_sensor() -> None:
    view = _view(FULL_LOADS)
    day = view.expectation.today
    coordinator = _coordinator(view)
    parts = (
        _value(coordinator, "expected_base_load")
        + _value(coordinator, "expected_heating_cooling")
        + _value(coordinator, "expected_boiler")
        + _value(coordinator, "expected_ev_need")
        + day.components_kwh["other"]
        + sum(day.flow.residual)
    )
    # The total sensor is measured so far plus the plan's remaining total, so the
    # plan part is the state minus what was measured.
    total_sensor = sensor_module._today_value(coordinator)
    assert parts == pytest.approx(total_sensor - ACTUAL_SO_FAR, abs=0.02)


def test_sensors_are_unknown_without_a_plan() -> None:
    coordinator = _coordinator(None)
    for key in BY_KEY:
        assert _value(coordinator, key) is None
        assert BY_KEY[key].attributes_fn(coordinator) == {}


def test_a_component_the_plan_does_not_carry_reads_unknown_not_zero() -> None:
    coordinator = _coordinator(_view({"boiler": (1.0,) * N}))
    assert _value(coordinator, "expected_boiler") > 0
    assert _value(coordinator, "expected_ev_need") is None
    assert _value(coordinator, "expected_heating_cooling") is None


def test_tomorrow_is_an_attribute_and_the_state_covers_the_plan_remainder() -> None:
    view = _view(FULL_LOADS)
    attrs = BY_KEY["expected_base_load"].attributes_fn(_coordinator(view))
    assert attrs["covers"] == "plan_remaining_today"
    assert attrs["tomorrow_kwh"] == pytest.approx(
        view.expectation.tomorrow.base_kwh, abs=0.005
    )


@pytest.mark.parametrize(
    ("options", "ev", "expected"),
    [
        ({}, False, set()),
        ({CONF_AIRCO_PLANNING_ENABLED: True}, False, {"expected_heating_cooling"}),
        ({CONF_BOILER_PLANNING_ENABLED: True}, False, {"expected_boiler"}),
        ({CONF_EV_CHARGER_ENTITY: "sensor.charger"}, False, {"expected_ev_need"}),
        ({}, True, {"expected_ev_need"}),
        (
            {CONF_AIRCO_PLANNING_ENABLED: False, CONF_BOILER_PLANNING_ENABLED: False},
            False,
            set(),
        ),
    ],
)
def test_optional_sensors_follow_the_equipment(options, ev, expected) -> None:
    found = {
        d.key
        for d in sensor_module._expectation_descriptions(
            options, _coordinator(None, ev)
        )
    }
    always = {d.key for d in sensor_module.EXPECTATION_SENSORS}
    assert found == always | expected


async def test_a_bare_installation_registers_only_the_always_on_pair(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    registered = {
        e.entity_id
        for e in er.async_get(hass).entities.values()
        if e.platform == DOMAIN
    }
    assert registered >= EXPECTATION_ENTITIES
    assert not registered & EXPECTATION_OPTIONAL_ENTITIES
