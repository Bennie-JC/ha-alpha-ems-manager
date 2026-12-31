"""Outage shadow decision sensor: conditional, and free of entity ids."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.const import DOMAIN
from custom_components.alpha_ems_manager.ems.outage.plan import Plan, PlannedAction
from custom_components.alpha_ems_manager.ems_runtime.outage_shadow import (
    OutageShadow,
    ShadowDecision,
)
from custom_components.alpha_ems_manager.sensor_provider import UNAVAILABLE_REASONS

ENTITY = "sensor.alpha_ems_outage_shadow_decision"
_IDS = ("switch.test_secret_boiler", "Garage Heater")


async def test_shadow_sensor_absent_without_outage_management(
    hass: HomeAssistant, setup_integration: ConfigEntry
) -> None:
    assert hass.states.get(ENTITY) is None


async def test_shadow_sensor_exists_when_configured_and_hides_ids(
    hass: HomeAssistant, setup_integration: ConfigEntry
) -> None:
    # The sensor is disabled by default on new installs (#5322): enable it.
    er.async_get(hass).async_get_or_create(
        "sensor",
        DOMAIN,
        f"{setup_integration.entry_id}_outage_shadow_decision",
        config_entry=setup_integration,
        suggested_object_id="alpha_ems_outage_shadow_decision",
    )
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            "outage_detect_inverter_work_mode": "sensor.test_invented_mode",
            "outage_enabled": False,
        },
    )
    await hass.config_entries.async_reload(setup_integration.entry_id)
    await hass.async_block_till_done()
    coordinator = setup_integration.runtime_data
    state = hass.states.get(ENTITY)
    assert state.state == "no_decision"
    assert state.attributes["reason"] == "no_decision"
    assert state.attributes["unavailable_reason"] == "outage_disabled"

    plan = Plan(
        "saving",
        (
            PlannedAction(_IDS[0], "off", f"reason {_IDS[0]}"),
            PlannedAction(_IDS[1], "pause", "x"),
        ),
    )
    coordinator.outage_shadow = OutageShadow(
        machine=None,
        decision=ShadowDecision(
            at=datetime.now(UTC),
            shadow=True,
            state="confirmed",
            state_reason=f"lost {_IDS[0]}",
            mode="saving",
            mode_reason="budget low",
            budget=None,
            plan=plan,
        ),
    )
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    state = hass.states.get(ENTITY)
    assert state.state == "saving"
    assert state.attributes["action_counts"] == {"off": 1, "pause": 1}
    assert state.attributes["reasons"]["state"] == "other"
    text = json.dumps(dict(state.attributes), default=str) + state.state
    for ident in _IDS:
        assert ident not in text


MODE = "sensor.alpha_ems_outage_mode"
AUTONOMY = "sensor.alpha_ems_outage_autonomy"
SAVINGS = "sensor.alpha_ems_outage_savings"


def _decision(mode, budget):
    return OutageShadow(
        machine=None,
        decision=ShadowDecision(
            at=datetime.now(UTC),
            shadow=True,
            state="confirmed",
            state_reason="x",
            mode=mode,
            mode_reason="y",
            budget=budget,
            plan=Plan(mode, ()),
        ),
    )


async def _configured(hass, entry):
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            "outage_detect_inverter_work_mode": "sensor.test_invented_mode",
        },
    )
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    return entry.runtime_data


async def test_mode_autonomy_savings_absent_by_default(
    hass: HomeAssistant, setup_integration: ConfigEntry
) -> None:
    for entity in (MODE, AUTONOMY, SAVINGS):
        assert hass.states.get(entity) is None


async def test_mode_autonomy_savings_unknown_without_inputs(
    hass: HomeAssistant, setup_integration: ConfigEntry
) -> None:
    coordinator = await _configured(hass, setup_integration)
    coordinator.outage_shadow = None
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    assert hass.states.get(MODE).state == "no_decision"
    for entity in (AUTONOMY, SAVINGS):
        assert hass.states.get(entity).state == "unknown"
    for entity in (MODE, AUTONOMY, SAVINGS):
        assert hass.states.get(entity).attributes["reason"] == "no_decision"


async def test_mode_autonomy_savings_values_and_partial_inputs(
    hass: HomeAssistant, setup_integration: ConfigEntry
) -> None:
    from custom_components.alpha_ems_manager.ems.outage.budget import Budget

    coordinator = await _configured(hass, setup_integration)
    full = Budget(
        5.0, 0.0, 5.0, load_w=1000.0, network_load_w=200.0, sheddable_load_w=800.0
    )
    coordinator.outage_shadow = _decision("saving", full)
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    assert hass.states.get(MODE).state == "saving"
    assert hass.states.get(MODE).attributes["reason"] is None
    assert float(hass.states.get(AUTONOMY).state) == 5.0
    assert float(hass.states.get(SAVINGS).state) == 800.0

    # Mode known but no load figure: autonomy and savings stay unknown, not 0.
    coordinator.outage_shadow = _decision("saving", Budget(5.0, 0.0, 5.0))
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    assert hass.states.get(MODE).state == "saving"
    assert hass.states.get(AUTONOMY).state == "unknown"
    assert hass.states.get(SAVINGS).state == "unknown"

    # Zero load must not divide or read as infinite autonomy.
    coordinator.outage_shadow = _decision("normal", Budget(5.0, 0.0, 5.0, load_w=0.0))
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    assert hass.states.get(AUTONOMY).state == "unknown"
    assert float(hass.states.get(SAVINGS).state) == 0.0

    # An unrecognised mode is unknown.
    coordinator.outage_shadow = _decision("bogus", full)
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    assert hass.states.get(MODE).state == "no_decision"
    assert hass.states.get(SAVINGS).state == "unknown"


STATUS = "sensor.alpha_ems_outage_status"


def _planned_decision(actions):
    return ShadowDecision(
        at=datetime.now(UTC),
        shadow=True,
        state="confirmed",
        state_reason="x",
        mode="saving",
        mode_reason="y",
        budget=None,
        plan=Plan("saving", tuple(actions)),
    )


def test_status_is_capped_and_lists_only_selected():
    from custom_components.alpha_ems_manager.ems.outage import const as oc
    from custom_components.alpha_ems_manager.ems.outage.report import build_status

    n = oc.OUTAGE_STATUS_MAX_DEVICES + 15
    devices = {f"dev{i:03d}": (f"Lamp {i}", "a1") for i in range(n)}
    areas = {
        f"a{i:03d}": (f"Room {i}", None) for i in range(oc.OUTAGE_STATUS_MAX_AREAS + 5)
    }
    actions = [PlannedAction("dev000", "off", "saving mode: p4 target, off")]
    # An unselected device with an action in the plan must not be listed.
    actions.append(PlannedAction("not_selected", "off", "saving mode: p4 target, off"))
    out = build_status(_planned_decision(actions), areas, devices)
    assert len(out["devices"]) == oc.OUTAGE_STATUS_MAX_DEVICES
    assert len(out["areas"]) == oc.OUTAGE_STATUS_MAX_AREAS
    assert out["devices_total"] == n
    assert out["areas_total"] == len(areas)
    assert out["truncated"] is True
    assert out["devices"][0] == {
        "label": "Lamp 0",
        "mode": "saving",
        "action": "off",
        "reason": "saving mode: p4 target, off",
    }
    assert out["devices"][1]["action"] == "none"
    assert "not_selected" not in json.dumps(out)


def test_status_publishes_only_safe_labels_and_handles_empty():
    from custom_components.alpha_ems_manager.ems.outage import const as oc
    from custom_components.alpha_ems_manager.ems.outage.report import build_status

    devices = {
        "d1": ("switch.test_secret_boiler", None),
        "d2": (None, None),
        "d3": ("x" * 200, None),
    }
    out = build_status(_planned_decision([]), {}, devices)
    labels = [d["label"] for d in out["devices"]]
    assert labels == ["device 1", "device 2", "x" * oc.OUTAGE_STATUS_MAX_LABEL_LEN]
    assert out["truncated"] is False
    empty = build_status(_planned_decision([]), {}, {})
    assert empty["areas"] == [] and empty["devices"] == []
    assert build_status(None, {}, {})["mode"] == "none"


async def test_status_sensor_reports_selected_device_labels(
    hass: HomeAssistant, setup_integration: ConfigEntry
) -> None:
    from homeassistant.helpers import area_registry as ar
    from homeassistant.helpers import device_registry as dr

    assert hass.states.get(STATUS) is None
    area = ar.async_get(hass).async_create("Garage")
    dev_reg = dr.async_get(hass)
    chosen = dev_reg.async_get_or_create(
        config_entry_id=setup_integration.entry_id,
        identifiers={("test", "chosen")},
        name="switch.test_secret_boiler",
    )
    dev_reg.async_update_device(chosen.id, name_by_user="Boiler", area_id=area.id)
    other = dev_reg.async_get_or_create(
        config_entry_id=setup_integration.entry_id,
        identifiers={("test", "other")},
        name="Unselected Heater",
    )
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            "outage_detect_inverter_work_mode": "sensor.test_invented_mode",
            "outage_devices": [chosen.id],
            "outage_areas": [area.id],
        },
    )
    await hass.config_entries.async_reload(setup_integration.entry_id)
    await hass.async_block_till_done()
    coordinator = setup_integration.runtime_data
    coordinator.outage_shadow = OutageShadow(
        machine=None,
        decision=_planned_decision(
            [
                PlannedAction(chosen.id, "off", "saving mode: p4 target, off"),
                PlannedAction(other.id, "off", "saving mode: p4 target, off"),
            ]
        ),
    )
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    state = hass.states.get(STATUS)
    assert state.state == "saving"
    assert state.attributes["devices"] == [
        {
            "label": "Boiler",
            "mode": "saving",
            "action": "off",
            "reason": "saving mode: p4 target, off",
        }
    ]
    assert state.attributes["areas"][0]["label"] == "Garage"
    assert state.attributes["areas"][0]["actions"] == 1
    text = json.dumps(dict(state.attributes), default=str)
    for ident in ("secret_boiler", "Unselected", chosen.id, other.id, area.id):
        assert ident not in text


_OUTAGE_KEYS = ("outage_state", "outage_shadow_decision", "outage_status")


def _outage_coordinator(enabled, decision=None, data=None):
    from types import SimpleNamespace

    return SimpleNamespace(
        entry=SimpleNamespace(
            entry_id="e1", title="t", data={}, options={"outage_enabled": enabled}
        ),
        data=data,
        outage_shadow=SimpleNamespace(decision=decision),
        last_update_success=True,
    )


@pytest.mark.parametrize("key", _OUTAGE_KEYS)
@pytest.mark.parametrize(
    ("enabled", "expected"),
    [(False, "outage_disabled"), (True, "no_decision_yet")],
)
def test_outage_sensors_stay_unknown_with_a_reason(key, enabled, expected) -> None:
    description = next(d for d in sensor_module.OUTAGE_SENSORS if d.key == key)
    coordinator = _outage_coordinator(enabled)
    assert description.available_fn is None
    value = description.value_fn(coordinator)
    assert value == ("no_decision" if key != "outage_state" else None)
    attrs = description.attributes_fn(coordinator)
    assert attrs["unavailable_reason"] == expected
    assert attrs["unavailable_reason_text"] == UNAVAILABLE_REASONS[expected]


def _reason_coordinator(decision, capacity=5.0, soc=50.0, load=500.0):
    from types import SimpleNamespace

    return SimpleNamespace(
        config=SimpleNamespace(battery_capacity_kwh=capacity),
        outage_shadow=SimpleNamespace(decision=decision),
        _read_soc_percent=lambda: soc,
        _read_house_load_w=lambda: load,
    )


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"decision": None}, "no_decision"),
        ({"decision": "d", "capacity": 0}, "no_battery_capacity"),
        ({"decision": "d", "soc": None}, "soc_unavailable"),
        ({"decision": "d", "load": None}, "load_unavailable"),
        ({"decision": "d"}, None),
        # Order: capacity before SoC before load.
        (
            {"decision": "d", "capacity": 0, "soc": None, "load": None},
            "no_battery_capacity",
        ),
        ({"decision": "d", "soc": None, "load": None}, "soc_unavailable"),
    ],
)
def test_outage_reason_priority(kwargs, expected) -> None:
    assert sensor_module._outage_reason(_reason_coordinator(**kwargs)) == expected
    by_key = {d.key: d for d in sensor_module.OUTAGE_SENSORS}
    for key in ("outage_mode", "outage_autonomy", "outage_savings"):
        attrs = by_key[key].attributes_fn(_reason_coordinator(**kwargs))
        assert attrs["reason"] == expected


def test_outage_enum_sensors_declare_no_decision_option() -> None:
    by_key = {d.key: d for d in sensor_module.OUTAGE_SENSORS}
    for key in ("outage_mode", "outage_status", "outage_shadow_decision"):
        assert "no_decision" in by_key[key].options
        assert by_key[key].translation_key == key


def test_outage_sensor_values_are_unchanged_with_a_decision(monkeypatch) -> None:
    by_key = {d.key: d for d in sensor_module.OUTAGE_SENSORS}
    decision = _decision("saving", None)
    coordinator = _outage_coordinator(
        True, decision, data={"outage": {"state": "outage", "since": None}}
    )
    monkeypatch.setattr(
        sensor_module, "_outage_status_report", lambda c: {"mode": "saving"}
    )
    for key in _OUTAGE_KEYS:
        assert by_key[key].value_fn(coordinator) is not None
        assert by_key[key].attributes_fn(coordinator)["unavailable_reason"] is None
    assert by_key["outage_state"].value_fn(coordinator) == "outage"
