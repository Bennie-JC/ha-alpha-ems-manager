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
