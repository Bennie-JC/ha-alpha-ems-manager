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
_IDS = ("switch.secret_boiler", "Garage Heater")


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
            "outage_detect_ups_bypass": "sensor.invented_ups",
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
        options={**entry.options, "outage_detect_ups_bypass": "sensor.invented_ups"},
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
