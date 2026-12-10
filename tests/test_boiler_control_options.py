"""Boiler control options: defaults off, existing settings preserved."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    BOILER_CONTROL_EXECUTION_AVAILABLE,
    CONF_BOILER_CONTROL_ENABLED,
    CONF_BOILER_DEVICE,
    DEFAULT_BOILER_CONTROL_ENABLED,
)


async def open_ev(hass: HomeAssistant, entry_id: str) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry_id)
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "ev"}
    )


def test_constant_and_default_are_off() -> None:
    assert DEFAULT_BOILER_CONTROL_ENABLED is False
    assert BOILER_CONTROL_EXECUTION_AVAILABLE is False


async def test_defaults_and_form(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    assert CONF_BOILER_CONTROL_ENABLED not in setup_integration.options
    result = await open_ev(hass, setup_integration.entry_id)
    assert result["type"] is FlowResultType.FORM
    keys = {str(k): k for k in result["data_schema"].schema}
    assert keys[CONF_BOILER_CONTROL_ENABLED].default() is False
    assert keys[CONF_BOILER_DEVICE].default is vol.UNDEFINED


async def test_saving_keeps_every_other_key(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, "future_option": "keep me"},
    )
    await hass.async_block_till_done()
    before = dict(setup_integration.options)
    result = await open_ev(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "ev_planning_enabled": False,
            "ev_departure_time": "07:00:00",
            "ev_required_energy_kwh": 10,
            "ev_power_min_w": 1400,
            "ev_power_max_w": 7400,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    after = setup_integration.options
    assert after[CONF_BOILER_CONTROL_ENABLED] is False
    assert CONF_BOILER_DEVICE not in after
    assert {
        k: v
        for k, v in after.items()
        if k != CONF_BOILER_CONTROL_ENABLED and not k.startswith(("ev_", "boiler_"))
    } == {k: v for k, v in before.items() if not k.startswith(("ev_", "boiler_"))}
    assert after["future_option"] == "keep me"
