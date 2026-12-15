"""Boiler options in the control step: defaults, validation, upgrade safety."""

from __future__ import annotations

from typing import Any

import pytest
import voluptuous as vol
import voluptuous_serialize
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import config_validation as cv
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONF_BOILER_PLANNING_ENABLED,
    CONF_BOILER_POWER_MAX_KW,
    CONF_BOILER_T_MAX_C,
    CONF_BOILER_T_MIN_C,
    CONF_BOILER_TEMPERATURE_ENTITY,
    CONF_BOILER_VOLUME_L,
    DEFAULT_BOILER_PLANNING_ENABLED,
    DEFAULT_BOILER_T_MAX_C,
)


async def _control(hass: HomeAssistant, entry_id: str) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry_id)
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "boiler"}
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
    assert defaults[CONF_BOILER_PLANNING_ENABLED] is False
    assert defaults[CONF_BOILER_POWER_MAX_KW] == 2.0
    assert defaults[CONF_BOILER_VOLUME_L] == 200
    # The temperature limits are on the boiler page too.
    assert defaults[CONF_BOILER_T_MIN_C] == 45
    assert CONF_BOILER_TEMPERATURE_ENTITY not in defaults
    keys = {str(k) for k in result["data_schema"].schema}
    assert CONF_BOILER_TEMPERATURE_ENTITY in keys


async def test_t_min_above_t_max_is_rejected(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _control(hass, setup_integration.entry_id)
    defaults = {
        str(k): k.default()
        for k in result["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    assert defaults[CONF_BOILER_T_MIN_C] == 45
    assert defaults[CONF_BOILER_T_MAX_C] == 60
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {**defaults, CONF_BOILER_T_MIN_C: 65, CONF_BOILER_T_MAX_C: 60},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "boiler_t_min_above_t_max"}


def _serialise(result: dict[str, Any]) -> None:
    voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )


async def _submit(
    hass: HomeAssistant, entry_id: str, t_min: float, t_max: float
) -> dict[str, Any]:
    result = await _control(hass, entry_id)
    defaults = {
        str(k): k.default()
        for k in result["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    return await hass.config_entries.options.async_configure(
        result["flow_id"],
        {**defaults, CONF_BOILER_T_MIN_C: t_min, CONF_BOILER_T_MAX_C: t_max},
    )


async def test_t_max_above_device_max_is_rejected(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _submit(hass, setup_integration.entry_id, 45, 61)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "boiler_t_max_above_device_max"}
    _serialise(result)


async def test_t_max_at_device_max_is_accepted(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _submit(hass, setup_integration.entry_id, 45, 60)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_BOILER_T_MAX_C] == 60


async def test_min_above_max_error_comes_first(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _submit(hass, setup_integration.entry_id, 70, 65)
    assert result["errors"] == {"base": "boiler_t_min_above_t_max"}


async def test_stored_65_must_be_fixed_in_the_form(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, CONF_BOILER_T_MAX_C: 65},
    )
    result = await _control(hass, setup_integration.entry_id)
    _serialise(result)
    submitted = {
        str(k): k.default()
        for k in result["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    assert submitted[CONF_BOILER_T_MAX_C] == 65
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], submitted
    )
    assert result["errors"] == {"base": "boiler_t_max_above_device_max"}
    assert setup_integration.options[CONF_BOILER_T_MAX_C] == 65


async def test_saving_keeps_every_other_key(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    before = dict(setup_integration.options)
    result = await _control(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            **_base(),
            CONF_BOILER_PLANNING_ENABLED: True,
            CONF_BOILER_VOLUME_L: 300,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    after = setup_integration.options
    assert after[CONF_BOILER_PLANNING_ENABLED] is True
    assert after[CONF_BOILER_VOLUME_L] == 300
    assert all(after[k] == v for k, v in before.items() if k in _kept(before))


def _kept(before: dict[str, Any]) -> set[str]:
    skip = {CONF_BOILER_TEMPERATURE_ENTITY, "value_origin"}
    return {k for k in before if k not in skip}


def test_boiler_planning_default_stays_off_and_t_max_is_60() -> None:
    assert DEFAULT_BOILER_PLANNING_ENABLED is False
    assert DEFAULT_BOILER_T_MAX_C == 60


async def test_stored_t_max_is_kept_after_setup_and_options_open(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    source_entities: None,
) -> None:
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry, options={CONF_BOILER_T_MAX_C: 65}
    )
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.options[CONF_BOILER_T_MAX_C] == 65
    result = await _control(hass, mock_config_entry.entry_id)
    shown = {
        str(k): k.default()
        for k in result["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    assert shown[CONF_BOILER_T_MAX_C] == 65
    assert mock_config_entry.options[CONF_BOILER_T_MAX_C] == 65


pytestmark = pytest.mark.usefixtures("full_profile")
