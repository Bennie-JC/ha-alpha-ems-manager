"""Airco options in the control step: defaults, validation, upgrade safety."""

from __future__ import annotations

from typing import Any

import pytest
import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONF_AIRCO_CONTROL_ENABLED,
    CONF_AIRCO_COOL_ABOVE_C,
    CONF_AIRCO_DEVICE,
    CONF_AIRCO_HEAT_BELOW_C,
    CONF_AIRCO_INDOOR_TEMPERATURE_ENTITY,
    CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY,
    CONF_AIRCO_PLANNING_ENABLED,
    CONF_AIRCO_POWER_MAX_KW,
    DEFAULT_AIRCO_CONTROL_ENABLED,
)


async def _flags(hass: HomeAssistant, entry_id: str) -> dict[str, Any]:
    """Open the advanced control page, where the older consent flag now lives."""
    result = await hass.config_entries.options.async_init(entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "advanced_menu"}
    )
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "control"}
    )


async def _control(hass: HomeAssistant, entry_id: str) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry_id)
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "airco"}
    )


def _base() -> dict[str, Any]:
    return {}


async def test_defaults_are_documented_values(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _control(hass, setup_integration.entry_id)
    defaults = {
        str(k): k.default()
        for k in result["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    assert defaults[CONF_AIRCO_PLANNING_ENABLED] is False
    assert defaults[CONF_AIRCO_POWER_MAX_KW] == 2.0
    assert defaults[CONF_AIRCO_HEAT_BELOW_C] == 14.0
    assert defaults[CONF_AIRCO_COOL_ABOVE_C] == 18.0
    assert CONF_AIRCO_CONTROL_ENABLED not in defaults
    flags = await _flags(hass, setup_integration.entry_id)
    flag_defaults = {
        str(k): k.default()
        for k in flags["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    assert flag_defaults[CONF_AIRCO_CONTROL_ENABLED] is DEFAULT_AIRCO_CONTROL_ENABLED
    assert DEFAULT_AIRCO_CONTROL_ENABLED is False


async def test_cool_below_heat_is_rejected(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _control(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {**_base(), CONF_AIRCO_HEAT_BELOW_C: 18.0, CONF_AIRCO_COOL_ABOVE_C: 14.0},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_AIRCO_COOL_ABOVE_C: "airco_cool_below_heat"}


async def test_equal_thresholds_are_accepted_and_other_keys_survive(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    before = dict(setup_integration.options)
    result = await _control(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {**_base(), CONF_AIRCO_HEAT_BELOW_C: 16.0, CONF_AIRCO_COOL_ABOVE_C: 16.0},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    after = setup_integration.options
    assert after[CONF_AIRCO_COOL_ABOVE_C] == 16.0
    assert all(
        after[k] == v for k, v in before.items() if k in after and k != "value_origin"
    )


async def test_clear_checkbox_clears_the_stored_entity(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY: "sensor.out",
            CONF_AIRCO_INDOOR_TEMPERATURE_ENTITY: "sensor.in",
        },
    )
    result = await _control(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            **_base(),
            CONF_AIRCO_INDOOR_TEMPERATURE_ENTITY: "sensor.in",
            f"clear_{CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY}": True,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY not in setup_integration.options
    assert (
        setup_integration.options[CONF_AIRCO_INDOOR_TEMPERATURE_ENTITY] == "sensor.in"
    )


async def test_control_options_default_off_and_survive_saving(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    before = dict(setup_integration.options)
    result = await _flags(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], _base()
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    after = setup_integration.options
    assert after[CONF_AIRCO_CONTROL_ENABLED] is False
    assert not after.get(CONF_AIRCO_DEVICE)
    assert all(after[k] == v for k, v in before.items() if k in after)


pytestmark = pytest.mark.usefixtures("full_profile")
