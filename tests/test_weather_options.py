"""Weather entity options in the control step: domain, optional, clearing."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONF_CONTROL_EXECUTION_ENABLED,
    CONF_CONTROL_EXPORT_MARGIN_PERCENT,
    CONF_GRID_CHARGE_BUDGET_KWH,
    CONF_PV_CURTAIL_SUPPORTED,
    CONF_STEERING,
    CONF_WEATHER_ENTITY,
    CONF_WEATHER_FALLBACK_ENTITY,
    DEFAULT_WEATHER_MAX_AGE_DAILY_H,
    DEFAULT_WEATHER_MAX_AGE_HOURLY_H,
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


async def test_selectors_are_weather_domain(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _control(hass, setup_integration.entry_id)
    schema = result["data_schema"].schema
    keys = {str(k): v for k, v in schema.items()}
    for key in (CONF_WEATHER_ENTITY, CONF_WEATHER_FALLBACK_ENTITY):
        assert key in keys
        assert keys[key].config["domain"] == ["weather"]


async def test_weather_fields_are_optional(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _control(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], _base()
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_WEATHER_ENTITY not in setup_integration.options
    assert CONF_WEATHER_FALLBACK_ENTITY not in setup_integration.options


async def test_cleared_weather_selector_removes_key(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            CONF_WEATHER_ENTITY: "weather.home",
            CONF_WEATHER_FALLBACK_ENTITY: "weather.backup",
        },
    )
    result = await _control(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**_base(), CONF_WEATHER_ENTITY: "weather.home"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_WEATHER_ENTITY] == "weather.home"
    assert CONF_WEATHER_FALLBACK_ENTITY not in setup_integration.options


def test_default_ages() -> None:
    assert DEFAULT_WEATHER_MAX_AGE_HOURLY_H == 3
    assert DEFAULT_WEATHER_MAX_AGE_DAILY_H == 12


async def test_existing_entry_unchanged(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    before = dict(setup_integration.options)
    result = await _control(hass, setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], _base()
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    after = setup_integration.options
    assert all(after[k] == v for k, v in before.items() if k in _base() or k in after)
    assert set(before) <= set(after)
