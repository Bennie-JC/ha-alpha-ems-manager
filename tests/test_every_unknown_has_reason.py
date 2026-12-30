"""Every sensor that is unknown says why, or sits on the pending list (P-943).

A coordinator double without any data is read through every sensor description,
for the three emergency-reserve states. A state of ``None`` needs a catalogue
reason, from ``unavailable_reason`` or from the flat ``unavailable_reason``
attribute. All data is invented.
"""

from __future__ import annotations

import dataclasses
import sys
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.ems.emergency_reserve.types import (
    RiskAssessment,
    RiskLevel,
)
from custom_components.alpha_ems_manager.sensor_provider import (
    UNAVAILABLE_REASONS,
    unavailable_reason,
)
from tests.test_emergency_reserve_sensors import NOW, _decision

DESCRIPTIONS = (
    *sensor_module.SENSORS,
    *sensor_module.EV_PLAN_SENSORS,
    *sensor_module.EMERGENCY_RESERVE_SENSORS,
    *sensor_module.STEERING_SENSORS,
    *sensor_module.OUTAGE_SENSORS,
    *sensor_module.EXPECTATION_SENSORS,
    *sensor_module.EXPECTATION_TOTAL_SENSORS,
    *sensor_module.EXPECTATION_EV_DAY_SENSORS,
    sensor_module.EXPECTATION_EV_SENSOR,
    sensor_module.EV_CONNECTION_STATUS_SENSOR,
    sensor_module.EXPECTATION_HEATING_COOLING_SENSOR,
    sensor_module.EXPECTATION_BOILER_SENSOR,
    *sensor_module.FORECAST_ERROR_TREND_SENSORS,
)


class _Empty:
    """A coordinator without any data: every unknown attribute is missing."""

    def __init__(self, reserve) -> None:
        self.emergency_reserve = reserve
        self.entry = SimpleNamespace(entry_id="e1", title="t", data={}, options={})
        self.data = None
        self.last_update_success = True


def _reserve_states():
    raised = _decision()
    not_raised = dataclasses.replace(
        raised,
        risk=RiskAssessment(RiskLevel.NORMAL, "normal", "", NOW, NOW, None, NOW),
        current_reserve_frac=0.1,
        current_reserve_kwh=1.0,
        next_change_at=None,
        next_change_frac=None,
    )
    return {"off": None, "on_not_raised": not_raised, "on_raised": raised}


def _has_reason(description, coordinator) -> bool:
    if unavailable_reason(coordinator, description.key) is not None:
        return True
    if description.attributes_fn is None:
        return False
    try:
        attrs = description.attributes_fn(coordinator)
    except Exception:
        return False
    return attrs.get("unavailable_reason") in UNAVAILABLE_REASONS


def test_descriptions_are_collected_without_duplicates() -> None:
    keys = [d.key for d in DESCRIPTIONS]
    assert len(keys) == len(set(keys))
    assert {"ng_start_advice_time", "expected_ev_today"} <= set(keys)


@pytest.mark.parametrize("state", list(_reserve_states()))
@pytest.mark.parametrize("description", DESCRIPTIONS, ids=lambda d: d.key)
def test_an_unknown_state_has_a_catalogue_reason(description, state) -> None:
    coordinator = _Empty(_reserve_states()[state])
    try:
        value = description.value_fn(coordinator)
    except Exception:
        value = None
    if value is not None:
        return
    if state == "off" and description in sensor_module.EMERGENCY_RESERVE_SENSORS:
        return  # not registered while the emergency reserve is off
    assert _has_reason(description, coordinator), description.key


@pytest.mark.parametrize("state", list(_reserve_states()))
@pytest.mark.parametrize("description", DESCRIPTIONS, ids=lambda d: d.key)
def test_no_sensor_is_unavailable_without_a_reason(description, state) -> None:
    """An ``available_fn`` that turns False makes the state ``unavailable``."""
    coordinator = _Empty(_reserve_states()[state])
    if description.available_fn is None:
        return
    try:
        available = description.available_fn(coordinator)
    except Exception:
        available = False
    if available:
        return
    if state == "off" and description in sensor_module.EMERGENCY_RESERVE_SENSORS:
        return  # not registered while the emergency reserve is off
    assert description not in sensor_module.OUTAGE_SENSORS, description.key
    assert _has_reason(description, coordinator), description.key


def test_start_advice_is_unknown_with_a_reason_and_not_unavailable() -> None:
    description = next(d for d in DESCRIPTIONS if d.key == "ng_start_advice_time")
    coordinator = _Empty(None)
    assert description.available_fn is None
    assert description.value_fn(coordinator) is None
    attrs = description.attributes_fn(coordinator)
    assert attrs["unavailable_reason"] == "no_deferrable_device"
    coordinator.entry.options = {"device_roles": {"sensor.washer": "deferrable"}}
    attrs = description.attributes_fn(coordinator)
    assert attrs["unavailable_reason"] == "plan_not_available"


@pytest.mark.parametrize("key", ["expected_ev_today", "expected_ev_tomorrow"])
def test_unreliable_ev_pattern_is_unknown_and_a_computed_zero_stays_zero(
    key, monkeypatch
) -> None:
    from custom_components.alpha_ems_manager.ems.ev.expectation import (
        REASON_PATTERN,
        EvExpectation,
    )

    description = next(d for d in DESCRIPTIONS if d.key == key)
    coordinator = _Empty(None)
    assert description.value_fn(coordinator) is None
    attrs = description.attributes_fn(coordinator)
    assert attrs["unavailable_reason"] == "pattern_unreliable"
    monkeypatch.setattr(
        sensor_module,
        "_ev_expectation",
        lambda c, offset, ignore_plan=False: EvExpectation(
            0.0, "pattern", REASON_PATTERN, 90
        ),
    )
    assert description.value_fn(coordinator) == 0.0
    assert description.attributes_fn(coordinator).get("unavailable_reason") is None


def _reason(key, coordinator) -> str | None:
    payload = unavailable_reason(coordinator, key)
    return None if payload is None else payload["code"]


def test_fallback_reason_is_none_state_for_lp_and_reasoned_otherwise() -> None:
    from custom_components.alpha_ems_manager.const import NG_FALLBACK_REASON_OPTIONS

    description = next(d for d in DESCRIPTIONS if d.key == "ng_fallback_reason")
    assert NG_FALLBACK_REASON_OPTIONS[-1] == "none"
    coordinator = _Empty(None)
    assert description.value_fn(coordinator) is None
    assert description.attributes_fn(coordinator)["unavailable_reason"] == "no_plan_yet"
    coordinator.insight = SimpleNamespace(active_strategy="lp", fallback_reason=None)
    assert description.value_fn(coordinator) == "none"
    coordinator.insight = SimpleNamespace(active_strategy="dp", fallback_reason=None)
    assert description.value_fn(coordinator) is None
    attrs = description.attributes_fn(coordinator)
    assert attrs["unavailable_reason"] == "plan_not_available"
    coordinator.insight = SimpleNamespace(
        active_strategy="native", fallback_reason="solver_failed"
    )
    assert description.value_fn(coordinator) == "solver_failed"
    assert description.attributes_fn(coordinator).get("unavailable_reason") is None


def test_tariffs_updated_without_an_applied_period_has_its_own_reason(
    monkeypatch,
) -> None:
    description = next(d for d in DESCRIPTIONS if d.key == "ng_tariffs_updated")
    coordinator = _Empty(None)
    coordinator.hass = None
    monkeypatch.setattr(sensor_module, "last_applied", lambda hass, entry_id: None)
    assert description.value_fn(coordinator) is None
    attrs = description.attributes_fn(coordinator)
    assert attrs["unavailable_reason"] == "no_period_applied"
    assert "no_period_applied" in UNAVAILABLE_REASONS
    monkeypatch.setattr(
        sensor_module,
        "last_applied",
        lambda hass, entry_id: {"applied_at": "2026-01-01T00:00:00+00:00"},
    )
    assert description.value_fn(coordinator) is not None
    assert description.attributes_fn(coordinator).get("unavailable_reason") is None


@pytest.mark.parametrize(
    ("key", "options", "expected"),
    [
        ("ev_charge_plan", {}, "not_configured"),
        ("ev_charge_plan", {"ev_charger_entity": "switch.ev"}, "not_planned"),
        ("ev_expected_soc_at_departure", {}, "not_configured"),
        ("ev_expected_soc_at_departure", {"ev_charger_entity": "x.y"}, "not_planned"),
        ("expected_ev_need", {}, "not_configured"),
        ("expected_ev_need", {"ev_charger_entity": "x.y"}, "not_planned"),
        ("expected_boiler", {}, "not_configured"),
        (
            "expected_boiler",
            {"boiler_planning_enabled": True},
            "no_temperature_signal",
        ),
    ],
)
def test_plan_sensors_say_not_configured_or_not_planned(
    key, options, expected, monkeypatch
):
    monkeypatch.setattr(
        sensor_module, "_expectation_day_or_forecast", lambda c, o: None
    )
    description = next(d for d in DESCRIPTIONS if d.key == key)
    coordinator = _Empty(None)
    coordinator.entry.options = options
    assert description.value_fn(coordinator) is None
    assert _reason(key, coordinator) == expected
    assert description.attributes_fn(coordinator)["unavailable_reason"] == expected


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("invalid_options", "invalid_options"),
        ("no_temperature_signal", "no_temperature_signal"),
        ("legionella_unreachable", "legionella_unreachable"),
        ("active", "not_planned"),
    ],
)
@pytest.mark.parametrize("control", [True, False])
def test_expected_boiler_reports_the_planning_state(
    state, expected, control, monkeypatch
):
    from custom_components.alpha_ems_manager import ems_runner

    monkeypatch.setattr(ems_runner, "boiler_planning_state", lambda c, o: state)
    coordinator = _Empty(None)
    coordinator.entry.options = {
        "boiler_planning_enabled": True,
        "boiler_control_enabled": control,
        "permit_boiler": control,
    }
    assert _reason("expected_boiler", coordinator) == expected
    assert expected in UNAVAILABLE_REASONS


def test_expected_boiler_state_read_failure_keeps_not_planned(monkeypatch):
    from custom_components.alpha_ems_manager import ems_runner

    def boom(c, o):
        raise RuntimeError("synthetic")

    monkeypatch.setattr(ems_runner, "boiler_planning_state", boom)
    coordinator = _Empty(None)
    coordinator.entry.options = {"boiler_planning_enabled": True}
    assert _reason("expected_boiler", coordinator) == "not_planned"


@pytest.mark.parametrize(
    ("in_horizon", "expected"), [(True, "legionella"), (False, None)]
)
def test_expected_boiler_heat_up_reason_follows_the_due_day(
    in_horizon, expected, monkeypatch
):
    from custom_components.alpha_ems_manager import ems_runner

    monkeypatch.setattr(
        ems_runner,
        "boiler_legionella_due_in_horizon",
        lambda c, o, now=None: in_horizon,
    )
    coordinator = _Empty(None)
    monkeypatch.setattr(
        sensor_module, "_expectation_day_or_forecast", lambda c, d: None
    )
    coordinator.entry.options = {"boiler_planning_enabled": True}
    attrs = sensor_module.EXPECTATION_BOILER_SENSOR.attributes_fn(coordinator)
    assert attrs.get("heat_up_reason") == expected
    assert ("heat_up_reason" in attrs) is in_horizon
    other = sensor_module.EXPECTATION_EV_SENSOR.attributes_fn(coordinator)
    assert "heat_up_reason" not in other


def test_every_default_reason_is_in_the_catalogue() -> None:
    from custom_components.alpha_ems_manager.sensor_provider import DEFAULT_REASONS

    assert set(DEFAULT_REASONS.values()) <= set(UNAVAILABLE_REASONS)
    assert not hasattr(sys.modules[__name__], "PENDING_REASON_KEYS")


def test_the_entity_publishes_the_default_reason_while_unknown() -> None:
    description = next(d for d in DESCRIPTIONS if d.key == "grid_power")
    entity = sensor_module.AlphaEmsSensor.__new__(sensor_module.AlphaEmsSensor)
    entity.entity_description = dataclasses.replace(
        description, value_fn=lambda c: None, attributes_fn=None
    )
    entity.coordinator = _Empty(None)
    attrs = entity.extra_state_attributes
    assert attrs["unavailable_reason"] == "no_flows_yet"
    assert attrs["unavailable_reason_text"]
    entity.entity_description = dataclasses.replace(
        description, value_fn=lambda c: 1.0, attributes_fn=None
    )
    assert "unavailable_reason" not in entity.extra_state_attributes


def _projection_coordinator(projection):
    return SimpleNamespace(
        plan_projection=lambda: projection,
        insight=None,
        lp_plan_view=lambda: None,
    )


def test_minimum_soc_forecast_reason_follows_the_plan() -> None:
    description = next(d for d in DESCRIPTIONS if d.key == "minimum_soc_forecast")
    # A plan exists but never reaches the floor.
    plan = _projection_coordinator(
        {
            "reserve_floor_reached_at": None,
            "reserve_floor_reason": "not_reached_within_horizon",
        }
    )
    assert _reason("minimum_soc_forecast", plan) == "not_reached_within_horizon"
    payload = unavailable_reason(plan, "minimum_soc_forecast")
    assert payload["text"]
    assert payload["code"] in UNAVAILABLE_REASONS
    # The sensor's own reason attribute agrees with the unavailable reason.
    attrs = description.attributes_fn(plan)
    assert attrs["reason"] == _reason("minimum_soc_forecast", plan)
    # No plan: the reason stays no_plan_yet.
    none = _projection_coordinator({"reserve_floor_reached_at": None})
    assert _reason("minimum_soc_forecast", none) == "no_plan_yet"
    # A plan that reaches the floor has a value and no reason.
    reached = _projection_coordinator(
        {
            "reserve_floor_reached_at": "2026-12-15T10:00:00+00:00",
            "reserve_floor_reason": None,
            "minutes_until_reserve_floor": 30,
        }
    )
    assert description.value_fn(reached) is not None
    assert description.attributes_fn(reached)["reason"] is None
    assert _reason("minimum_soc_forecast", reached) == "no_plan_yet"


@pytest.mark.parametrize("description", DESCRIPTIONS, ids=lambda d: d.key)
def test_every_unknown_description_gets_a_class(description) -> None:
    from custom_components.alpha_ems_manager.sensor_provider import classify_empty

    coordinator = _Empty(None)
    try:
        value = description.value_fn(coordinator)
    except Exception:
        value = None
    if value is not None:
        return
    reason = unavailable_reason(coordinator, description.key)
    code = None if reason is None else reason["code"]
    assert classify_empty(coordinator, description.key, code) in (
        "expected_empty",
        "fault",
    )


def test_every_expected_empty_code_is_in_the_catalogue() -> None:
    from custom_components.alpha_ems_manager.sensor_provider import (
        EXPECTED_EMPTY_REASONS,
    )

    for codes in EXPECTED_EMPTY_REASONS.values():
        assert codes <= set(UNAVAILABLE_REASONS)


@pytest.mark.parametrize("key", ["expected_ev_today", "expected_ev_tomorrow"])
def test_expected_ev_without_a_car_has_a_value_or_a_reason(key, monkeypatch) -> None:
    """Pattern value; empty + not_connected; empty + charger_no_data (#4999)."""
    from datetime import timedelta

    from .test_ev_expected_source_kind import NOW, _coordinator

    monkeypatch.setattr(sensor_module.dt_util, "now", lambda *a, **k: NOW)
    description = next(d for d in DESCRIPTIONS if d.key == key)
    offset = 0 if key == "expected_ev_today" else 1
    day = NOW.date() + timedelta(days=offset)
    days = {
        day - timedelta(days=7 * k): SimpleNamespace(ev_total_kwh=10.0)
        for k in range(1, 8)
    }
    c = _coordinator(reason="not_connected", days=days)
    assert description.value_fn(c) == 10.0
    attrs = description.attributes_fn(c)
    assert attrs["source_kind"] == "history"
    assert attrs.get("unavailable_reason") is None
    c = _coordinator(reason="not_connected")
    assert description.value_fn(c) is None
    assert description.attributes_fn(c)["unavailable_reason"] == "too_few_sessions"
    c = _coordinator(reason="input_problem")
    assert description.value_fn(c) is None
    assert description.attributes_fn(c)["unavailable_reason"] == "charger_no_data"
