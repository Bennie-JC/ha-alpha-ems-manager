"""Outage shadow decision sensor: conditional, and free of entity ids."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.ems.outage.plan import Plan, PlannedAction
from custom_components.alpha_ems_manager.ems_runtime.outage_shadow import (
    OutageShadow,
    ShadowDecision,
)

ENTITY = "sensor.alpha_ems_outage_shadow_decision"
_IDS = ("switch.test_secret_boiler", "Garage Heater")


async def test_shadow_sensor_absent_without_outage_management(
    hass: HomeAssistant, setup_integration: ConfigEntry
) -> None:
    assert hass.states.get(ENTITY) is None


async def test_shadow_sensor_exists_when_configured_and_hides_ids(
    hass: HomeAssistant, setup_integration: ConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            "outage_detect_inverter_work_mode": "sensor.test_invented_mode",
        },
    )
    await hass.config_entries.async_reload(setup_integration.entry_id)
    await hass.async_block_till_done()
    coordinator = setup_integration.runtime_data
    assert hass.states.get(ENTITY).state == "unavailable"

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
    for entity in (MODE, AUTONOMY, SAVINGS):
        assert hass.states.get(entity).state == "unknown"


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
    assert hass.states.get(MODE).state == "unknown"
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
