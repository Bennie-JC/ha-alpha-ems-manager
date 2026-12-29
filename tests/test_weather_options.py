"""Weather entity options in the control step: domain, optional, clearing."""

from __future__ import annotations

from typing import Any

import pytest
import voluptuous_serialize
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.json import json_dumps
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONF_WEATHER_ENTITY,
    CONF_WEATHER_FALLBACK_ENTITY,
    CONF_WEATHER_LOAD_ADD_BACK_FLEX,
    CONF_WEATHER_LOAD_ENABLED,
    DEFAULT_WEATHER_MAX_AGE_DAILY_H,
    DEFAULT_WEATHER_MAX_AGE_HOURLY_H,
)


async def _control(hass: HomeAssistant, entry_id: str) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry_id)
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "airco"}
    )


def _base() -> dict[str, Any]:
    return {}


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


async def test_clear_checkbox_removes_weather_key(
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
        result["flow_id"],
        {
            **_base(),
            CONF_WEATHER_ENTITY: "weather.home",
            f"clear_{CONF_WEATHER_FALLBACK_ENTITY}": True,
        },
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


def _fields(result: dict[str, Any]) -> list[dict[str, Any]]:
    fields = voluptuous_serialize.convert(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    json_dumps(fields)
    return fields


async def test_weather_load_defaults_on_after_frontend_serialisation(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _control(hass, setup_integration.entry_id)
    fields = _fields(result)
    field = next(f for f in fields if f["name"] == CONF_WEATHER_LOAD_ENABLED)
    assert field["default"] is True
    payload = {
        f["name"]: f["default"] for f in fields if f.get("default") not in (None, "")
    }
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], payload
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_WEATHER_LOAD_ENABLED] is True


async def test_explicit_weather_load_value_is_kept(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, CONF_WEATHER_LOAD_ENABLED: False},
    )
    result = await _control(hass, setup_integration.entry_id)
    field = next(f for f in _fields(result) if f["name"] == CONF_WEATHER_LOAD_ENABLED)
    assert field["default"] is False


async def test_add_back_flex_defaults_off_after_frontend_serialisation(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await _control(hass, setup_integration.entry_id)
    fields = _fields(result)
    field = next(f for f in fields if f["name"] == CONF_WEATHER_LOAD_ADD_BACK_FLEX)
    assert field["default"] is False
    payload = {
        f["name"]: f["default"] for f in fields if f.get("default") not in (None, "")
    }
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], payload
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[CONF_WEATHER_LOAD_ADD_BACK_FLEX] is False


async def test_explicit_add_back_flex_value_is_kept(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, CONF_WEATHER_LOAD_ADD_BACK_FLEX: True},
    )
    result = await _control(hass, setup_integration.entry_id)
    field = next(
        f for f in _fields(result) if f["name"] == CONF_WEATHER_LOAD_ADD_BACK_FLEX
    )
    assert field["default"] is True


pytestmark = pytest.mark.usefixtures("full_profile")
