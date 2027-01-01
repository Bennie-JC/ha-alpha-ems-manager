"""Diagnostics ``sensor_states``: empty sensors classified (all data invented)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.data_provider.reasons import (
    REASON_DESTINATION_EXPLANATION_MISSING,
)
from custom_components.alpha_ems_manager.diagnostics import _sensor_states_block
from custom_components.alpha_ems_manager.sensor_provider import (
    EV_PLAN_KEYS,
    EXPECTED_EMPTY_REASONS,
    UNAVAILABLE_REASONS,
    classify_empty,
)

EV_KEY = sorted(EV_PLAN_KEYS)[0]


def _coord(*, connected=False, stage="live"):
    view = SimpleNamespace(reason="x" if connected else "not_connected")
    return SimpleNamespace(
        ems_shadow=SimpleNamespace(ev_view=view),
        entry=SimpleNamespace(
            entry_id="e1", title="t", data={}, options={"ev_control_stage": stage}
        ),
        config=SimpleNamespace(),
    )


@pytest.mark.parametrize(
    ("key", "code", "expected"),
    [
        ("payback_battery", "insufficient_history", "expected_empty"),
        ("payback_battery", "battery_investment_not_configured", "fault"),
        ("payback_boiler", "no_realised_source", "expected_empty"),
        ("payback_total", "no_investment_configured", "fault"),
        (EV_KEY, "not_connected", "expected_empty"),
        (EV_KEY, "ev_shadow_only", "expected_empty"),
        (EV_KEY, "pattern_unreliable", "expected_empty"),
        (EV_KEY, "not_configured", "expected_empty"),
        ("expected_ev_today", "not_connected", "expected_empty"),
        ("expected_airco_today", "no_airco_history", "expected_empty"),
        ("expected_airco_tomorrow", "insufficient_history", "fault"),
        ("expected_ev_tomorrow", "pattern_unreliable", "expected_empty"),
        ("ng_destination_explanation", "shadow_joint_pending", "expected_empty"),
        ("ng_destination_explanation", "recognition_not_ok", "expected_empty"),
        ("ng_destination_explanation", "no_ev_spec", "expected_empty"),
        (
            "ng_destination_explanation",
            REASON_DESTINATION_EXPLANATION_MISSING,
            "fault",
        ),
        ("ng_destination_explanation", "shadow_joint_failed", "fault"),
        ("expected_boiler", "not_planned", "expected_empty"),
        ("expected_boiler", "not_configured", "expected_empty"),
        ("expected_boiler", "invalid_options", "fault"),
        ("expected_boiler", "no_temperature_signal", "fault"),
        ("expected_boiler", "legionella_unreachable", "fault"),
        ("expected_boiler", "some_unknown_code", "fault"),
        ("expected_boiler", None, "fault"),
        ("boiler_legionella_next", "learning_in_progress", "fault"),
        ("forecast_reliability", "too_few_samples", "expected_empty"),
        ("forecast_reliability", "no_challenger_forecast", "expected_empty"),
        ("forecast_reliability", "learning_in_progress", "fault"),
        ("expected_ev_today", "not_planned", "fault"),
        ("some_other_sensor", "insufficient_history", "fault"),
        ("payback_battery", None, "fault"),
    ],
)
def test_mapping_rows(key, code, expected):
    assert classify_empty(_coord(), key, code) == expected


def test_not_planned_on_ev_plan_key_depends_on_connection_and_stage():
    assert classify_empty(_coord(connected=False), EV_KEY, "not_planned") == (
        "expected_empty"
    )
    assert classify_empty(
        _coord(connected=True, stage="shadow"), EV_KEY, "not_planned"
    ) == ("expected_empty")
    assert classify_empty(
        _coord(connected=True, stage="live"), EV_KEY, "not_planned"
    ) == ("fault")


def test_classify_never_raises(monkeypatch):
    from custom_components.alpha_ems_manager import ems_runner

    def boom(_coordinator):
        raise RuntimeError("boom")

    monkeypatch.setattr(ems_runner, "ev_options", boom)
    assert classify_empty(_coord(connected=True), EV_KEY, "not_planned") == "fault"


def test_every_mapped_code_is_in_the_catalogue():
    for codes in EXPECTED_EMPTY_REASONS.values():
        assert codes <= set(UNAVAILABLE_REASONS)


def test_block_with_empty_coordinator_has_matching_counts_and_no_ids():
    block = _sensor_states_block(SimpleNamespace(entry=None))
    entries = block["sensors"]
    assert entries
    counts = block["counts"]
    assert counts["expected_empty"] + counts["fault"] == len(entries)
    for klass in ("expected_empty", "fault"):
        assert counts[klass] == sum(
            e["classification"] == klass for e in entries.values()
        )
    for key, entry in entries.items():
        assert set(entry) == {"reason", "classification"}
        assert "." not in key
    assert _sensor_states_block(None)["counts"]["fault"] >= 0


def test_unavailable_sensor_is_a_fault(monkeypatch):
    from custom_components.alpha_ems_manager import sensor as sensor_module

    desc = SimpleNamespace(
        key="payback_battery",
        available_fn=lambda c: False,
        value_fn=lambda c: None,
        attributes_fn=None,
    )
    monkeypatch.setattr(sensor_module, "SENSORS", (desc,))
    for name in (
        "EV_PLAN_SENSORS",
        "EMERGENCY_RESERVE_SENSORS",
        "STEERING_SENSORS",
        "OUTAGE_SENSORS",
        "EXPECTATION_SENSORS",
        "EXPECTATION_TOTAL_SENSORS",
        "EXPECTATION_EV_DAY_SENSORS",
        "EXPECTATION_AIRCO_SENSORS",
        "FORECAST_ERROR_TREND_SENSORS",
    ):
        monkeypatch.setattr(sensor_module, name, ())
    for name in (
        "EXPECTATION_EV_SENSOR",
        "EXPECTATION_HEATING_COOLING_SENSOR",
        "EXPECTATION_BOILER_SENSOR",
    ):
        monkeypatch.setattr(
            sensor_module,
            name,
            SimpleNamespace(
                key=name,
                available_fn=lambda c: True,
                value_fn=lambda c: 1,
                attributes_fn=None,
            ),
        )
    block = _sensor_states_block(_coord())
    assert block["sensors"] == {
        "payback_battery": {"reason": None, "classification": "fault"}
    }
    assert block["counts"] == {"expected_empty": 0, "fault": 1}


# --- #5320: only sensors that setup creates are reported -------------------

from custom_components.alpha_ems_manager import sensor as sensor_module  # noqa: E402
from custom_components.alpha_ems_manager.const import (  # noqa: E402
    CONF_AIRCO_PLANNING_ENABLED,
    CONF_BOILER_PLANNING_ENABLED,
    CONF_DEVICE_ROLES,
    CONF_EMERGENCY_RESERVE_ENABLED,
    CONF_EV_CHARGER_ENTITY,
    CONF_EV_PLANNING_ENABLED,
)
from custom_components.alpha_ems_manager.ems.outage.const import (  # noqa: E402
    CONF_OUTAGE_DETECT_INVERTER_WORK_MODE,
)

_ALL_ON = {
    CONF_DEVICE_ROLES: {"sensor.synthetic_dishwasher": "deferrable"},
    CONF_AIRCO_PLANNING_ENABLED: True,
    CONF_BOILER_PLANNING_ENABLED: True,
    CONF_EV_PLANNING_ENABLED: True,
    CONF_EV_CHARGER_ENTITY: "sensor.synthetic_charger",
    CONF_EMERGENCY_RESERVE_ENABLED: True,
    CONF_OUTAGE_DETECT_INVERTER_WORK_MODE: "sensor.synthetic_work_mode",
}
_OFF = {CONF_EMERGENCY_RESERVE_ENABLED: False}

_GROUPS = {
    "ng_start_advice_time": ("ng_start_advice_time",),
    "airco": ("expected_heating_cooling", "forecast_error_trend_cop"),
    "reserve": ("emergency_sources",),
    "ev": ("expected_ev_today", "ev_connection_status"),
    "outage": ("outage_state",),
    "boiler": ("expected_boiler",),
}


def _entry_coord(options, tariff=None):
    return SimpleNamespace(
        entry=SimpleNamespace(entry_id="e1", title="t", data={}, options=options),
        config=SimpleNamespace(),
        data={},
        tariff_auto_confirm_possible=tariff,
        display_plan_view=lambda: None,
        today_forecast=None,
        tomorrow_forecast=None,
        hass=SimpleNamespace(data={}),
    )


def _plan_keys(coordinator):
    return {d.key for d in sensor_module.created_sensor_descriptions(coordinator)}


def test_groups_not_created_are_not_reported_nor_counted():
    coord = _entry_coord(_OFF)
    block = _sensor_states_block(coord)
    for keys in _GROUPS.values():
        for key in keys:
            assert key not in block["sensors"]
    assert set(block["sensors"]) <= _plan_keys(coord)
    assert block["counts"]["fault"] == sum(
        e["classification"] == "fault" for e in block["sensors"].values()
    )


def test_created_groups_are_reported_when_empty():
    coord = _entry_coord(_ALL_ON)
    block = _sensor_states_block(coord)
    planned = _plan_keys(coord)
    for keys in _GROUPS.values():
        for key in keys:
            assert key in planned, key
            assert key in block["sensors"], key
    assert "emergency_sources" in block["sensors"]


@pytest.mark.parametrize("group", sorted(_GROUPS))
def test_each_group_toggles_independently(group):
    coord = _entry_coord(_ALL_ON)
    off = dict(_ALL_ON)
    drop = {
        "ng_start_advice_time": (CONF_DEVICE_ROLES,),
        "airco": (CONF_AIRCO_PLANNING_ENABLED,),
        "reserve": (CONF_EMERGENCY_RESERVE_ENABLED,),
        "ev": (CONF_EV_PLANNING_ENABLED,),
        "outage": (CONF_OUTAGE_DETECT_INVERTER_WORK_MODE,),
        "boiler": (CONF_BOILER_PLANNING_ENABLED,),
    }[group]
    for opt in drop:
        off.pop(opt)
    off_block = _sensor_states_block(_entry_coord(off))
    on_block = _sensor_states_block(coord)
    for key in _GROUPS[group]:
        assert key in on_block["sensors"]
        assert key not in off_block["sensors"]


@pytest.mark.parametrize(
    ("flag", "reported"), [(False, False), (None, True), (True, True)]
)
def test_tariffs_updated_only_dropped_when_auto_confirm_false(flag, reported):
    block = _sensor_states_block(_entry_coord(_ALL_ON, tariff=flag))
    assert ("ng_tariffs_updated" in block["sensors"]) is reported


def test_genuinely_unavailable_created_sensor_is_still_a_fault(monkeypatch):
    coord = _entry_coord(_ALL_ON)
    target = sensor_module.EMERGENCY_RESERVE_SENSORS[0]
    broken = SimpleNamespace(
        key=target.key,
        available_fn=lambda c: False,
        value_fn=lambda c: None,
        attributes_fn=None,
    )
    monkeypatch.setattr(
        sensor_module,
        "EMERGENCY_RESERVE_SENSORS",
        (broken, *sensor_module.EMERGENCY_RESERVE_SENSORS[1:]),
    )
    block = _sensor_states_block(coord)
    assert block["sensors"][target.key]["classification"] == "fault"


def test_filter_failure_falls_back_to_unfiltered(monkeypatch):
    def boom(_coordinator):
        raise RuntimeError("boom")

    baseline = _sensor_states_block(SimpleNamespace(entry=None))
    monkeypatch.setattr(sensor_module, "created_sensor_descriptions", boom)
    block = _sensor_states_block(_entry_coord(_OFF))
    assert "expected_heating_cooling" in block["sensors"]
    assert set(block["sensors"]) >= set(baseline["sensors"]) - {"ng_tariffs_updated"}


@pytest.mark.parametrize("variant", ["minimal", "all_on"])
async def test_helper_keys_equal_what_setup_adds(
    hass, mock_config_entry, source_entities, variant
):
    """AC-7: the helper and ``async_setup_entry`` cannot drift apart."""
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.alpha_ems_manager.const import DOMAIN

    from .conftest import TEST_TIMEZONE

    await hass.config.async_set_time_zone(TEST_TIMEZONE)
    extra = {} if variant == "minimal" else _ALL_ON
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=mock_config_entry.title,
        data=mock_config_entry.data,
        options={**mock_config_entry.options, **extra},
        version=mock_config_entry.version,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    added = []
    await sensor_module.async_setup_entry(hass, entry, lambda ents: added.extend(ents))
    assert {e.entity_description.key for e in added} == _plan_keys(entry.runtime_data)
    assert added
