"""Boiler control options: defaults off, existing settings preserved."""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    BOILER_CONTROL_EXECUTION_AVAILABLE,
    CONF_BOILER_CONTROL_ENABLED,
    CONF_BOILER_DEVICE,
    DEFAULT_BOILER_CONTROL_ENABLED,
)


async def open_control(hass: HomeAssistant, entry_id: str) -> dict[str, Any]:
    """Open the advanced control page, where the older consent flags now live."""
    result = await hass.config_entries.options.async_init(entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "advanced_menu"}
    )
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "control"}
    )


async def open_ev(hass: HomeAssistant, entry_id: str) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry_id)
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "heating"}
    )


def test_constant_and_default_are_off() -> None:
    assert DEFAULT_BOILER_CONTROL_ENABLED is False
    assert BOILER_CONTROL_EXECUTION_AVAILABLE is False


async def test_defaults_and_form(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    assert CONF_BOILER_CONTROL_ENABLED not in setup_integration.options
    result = await open_control(hass, setup_integration.entry_id)
    assert result["type"] is FlowResultType.FORM
    keys = {str(k): k for k in result["data_schema"].schema}
    assert keys[CONF_BOILER_CONTROL_ENABLED].default() is False
    # The heating page no longer shows the flag (the permit replaces it).
    heating = await open_ev(hass, setup_integration.entry_id)
    assert CONF_BOILER_CONTROL_ENABLED not in {
        str(k) for k in heating["data_schema"].schema
    }
    # The write target moved to the advanced "Control targets" page.
    assert CONF_BOILER_DEVICE not in keys


async def test_saving_keeps_every_other_key(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, "future_option": "keep me"},
    )
    await hass.async_block_till_done()
    before = dict(setup_integration.options)
    result = await open_control(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    after = setup_integration.options
    assert after[CONF_BOILER_CONTROL_ENABLED] is False
    assert CONF_BOILER_DEVICE not in after
    # Every stored value survives; the page only adds its own defaults.
    assert all(after[k] == v for k, v in before.items() if k in after)
    assert set(before) <= set(after)
    assert after["future_option"] == "keep me"


pytestmark = pytest.mark.usefixtures("full_profile")
