"""Boiler options in the control step: defaults, validation, upgrade safety."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONF_BOILER_PLANNING_ENABLED,
    CONF_BOILER_POWER_MAX_KW,
    CONF_BOILER_T_MAX_C,
    CONF_BOILER_T_MIN_C,
    CONF_BOILER_TEMPERATURE_ENTITY,
    CONF_BOILER_VOLUME_L,
    CONF_CONTROL_EXECUTION_ENABLED,
    CONF_CONTROL_EXPORT_MARGIN_PERCENT,
    CONF_GRID_CHARGE_BUDGET_KWH,
    CONF_PV_CURTAIL_SUPPORTED,
    CONF_STEERING,
)


async def _control(hass: HomeAssistant, entry_id: str) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry_id)
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "control"}
    )


def _base() -> dict[str, Any]:
    return {
        CONF_CONTROL_EXPORT_MARGIN_PERCENT: 10,
        CONF_GRID_CHARGE_BUDGET_KWH: 0,
        CONF_CONTROL_EXECUTION_ENABLED: False,
        CONF_STEERING: "legacy_dp",
        CONF_PV_CURTAIL_SUPPORTED: False,
    }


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
    assert defaults[CONF_BOILER_T_MIN_C] == 45
    assert defaults[CONF_BOILER_T_MAX_C] == 65
    assert CONF_BOILER_TEMPERATURE_ENTITY not in defaults
    keys = {str(k) for k in result["data_schema"].schema}
    assert CONF_BOILER_TEMPERATURE_ENTITY in keys


async def test_t_min_above_t_max_is_rejected(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _control(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {**_base(), CONF_BOILER_T_MIN_C: 70, CONF_BOILER_T_MAX_C: 65},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_BOILER_T_MIN_C: "boiler_t_min_above_t_max"}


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
    skip = {CONF_BOILER_TEMPERATURE_ENTITY}
    return {k for k in before if k not in skip}
