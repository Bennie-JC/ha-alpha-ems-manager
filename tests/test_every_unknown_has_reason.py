"""Every sensor that is unknown says why, or sits on the pending list (P-943).

A coordinator double without any data is read through every sensor description,
for the three emergency-reserve states. A state of ``None`` needs a catalogue
reason, from ``unavailable_reason`` or from the flat ``unavailable_reason``
attribute. All data is invented.
"""

from __future__ import annotations

import dataclasses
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

#: Keys that still lack a reason; P-943 fixes them and empties this set. A fixed
#: literal on purpose: a new gap must fail the test, never join the list.
PENDING_REASON_KEYS: frozenset[str] = frozenset(
    {
        "actual_load_so_far",
        "battery_owner",
        "battery_planned_power",
        "battery_power",
        "battery_roi",
        "battery_soc",
        "battery_usable_energy",
        "campaign_starts_today",
        "control_state",
        "economic_action",
        "economic_value",
        "emergency_next_change",
        "expected_base_load",
        "expected_base_load_today",
        "expected_base_load_tomorrow",
        "expected_energy_cost",
        "expected_heating_cooling",
        "expected_house_load_today",
        "expected_house_load_tomorrow",
        "expected_net_export",
        "expected_net_import",
        "expected_pv",
        "expected_remaining_load",
        "forecast_error_trend_cop",
        "forecast_error_trend_load",
        "forecast_error_trend_pv",
        "forecast_reliability",
        "grid_power",
        "house_load_power",
        "lp_plan_series",
        "measured_load_so_far",
        "minimum_soc_forecast",
        "next_planned_action",
        "ng_active_strategy",
        "ng_decision_explanation",
        "ng_decision_reason",
        "ng_next_action",
        "ng_plan_horizon",
        "ng_plan_net_cost",
        "ng_solve_time",
        "outage_autonomy",
        "outage_mode",
        "outage_savings",
        "outage_shadow_decision",
        "outage_state",
        "outage_status",
        "solar_power",
        "system_status",
    }
)

DESCRIPTIONS = (
    *sensor_module.SENSORS,
    *sensor_module.EMERGENCY_RESERVE_SENSORS,
    *sensor_module.STEERING_SENSORS,
    *sensor_module.OUTAGE_SENSORS,
    *sensor_module.EXPECTATION_SENSORS,
    *sensor_module.EXPECTATION_TOTAL_SENSORS,
    *sensor_module.EXPECTATION_EV_DAY_SENSORS,
    sensor_module.EXPECTATION_EV_SENSOR,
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
    if description.key in PENDING_REASON_KEYS:
        return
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
        lambda c, offset: EvExpectation(0.0, "pattern", REASON_PATTERN, 90),
    )
    assert description.value_fn(coordinator) == 0.0
    assert description.attributes_fn(coordinator)["unavailable_reason"] is None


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
    assert description.attributes_fn(coordinator)["unavailable_reason"] is None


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
        ("expected_boiler", {"boiler_planning_enabled": True}, "not_planned"),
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
