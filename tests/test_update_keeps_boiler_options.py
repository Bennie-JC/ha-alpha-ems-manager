"""An update (124) and options saves never change the director's boiler settings."""

from __future__ import annotations

from typing import Any

import pytest
import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import async_migrate_entry
from custom_components.alpha_ems_manager.const import (
    CONFIG_ENTRY_MINOR_VERSION,
    DOMAIN,
)

pytestmark = pytest.mark.usefixtures("full_profile")

BOILER = {
    "boiler_planning_enabled": True,
    "permit_boiler": True,
    "boiler_comfort_c": 52,
    "boiler_t_min_c": 47,
    "boiler_t_max_c": 60,
}
STALE_LEGACY = {"boiler_control_enabled": False}


def _entry(hass: HomeAssistant, options: dict[str, Any], minor: int) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, version=2, minor_version=minor, data={"n": 1}, options=options
    )
    entry.add_to_hass(hass)
    return entry


def _assert_boiler(options: Any, expected: dict[str, Any] = BOILER) -> None:
    for key, value in expected.items():
        assert options[key] == value, key
        assert type(options[key]) is type(value), key


async def test_124_migration_keeps_boiler_options_with_stale_legacy_flag(
    hass: HomeAssistant,
) -> None:
    """123 is minor 18, the current minor: 124 adds no step and rewrites nothing."""
    entry = _entry(hass, {**BOILER, **STALE_LEGACY}, CONFIG_ENTRY_MINOR_VERSION)
    before = dict(entry.options)
    assert await async_migrate_entry(hass, entry) is True
    assert dict(entry.options) == before
    _assert_boiler(entry.options)
    assert entry.options["boiler_control_enabled"] is False


async def test_migration_from_minor_17_keeps_boiler_options(
    hass: HomeAssistant,
) -> None:
    entry = _entry(hass, {**BOILER, **STALE_LEGACY}, 17)
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    _assert_boiler(entry.options)


async def test_migration_from_minor_17_keeps_existing_comfort(
    hass: HomeAssistant,
) -> None:
    entry = _entry(
        hass, {"boiler_comfort_c": 52, "boiler_t_min_c": 47, "boiler_t_max_c": 60}, 17
    )
    assert await async_migrate_entry(hass, entry) is True
    assert entry.options["boiler_comfort_c"] == 52


async def test_setup_keeps_boiler_options_with_stale_legacy_flag(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    source_entities: None,
) -> None:
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry,
        options={**mock_config_entry.options, **BOILER, **STALE_LEGACY},
        minor_version=CONFIG_ENTRY_MINOR_VERSION,
    )
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    _assert_boiler(mock_config_entry.options)
    assert mock_config_entry.options["boiler_control_enabled"] is False


async def _save(
    hass: HomeAssistant, entry: MockConfigEntry, step: str, **values: Any
) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": step}
    )
    defaults = {
        str(k): k.default()
        for k in result["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {**defaults, **values}
    )


async def _entry_with_boiler(
    hass: HomeAssistant, entry: MockConfigEntry, source_entities: None, **over: Any
) -> MockConfigEntry:
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, **BOILER, **STALE_LEGACY, **over}
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_saving_control_mode_keeps_planning_and_comfort(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, source_entities: None
) -> None:
    entry = await _entry_with_boiler(
        hass, mock_config_entry, source_entities, permit_boiler=False
    )
    result = await _save(hass, entry, "control_mode", permit_boiler=True)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    _assert_boiler(entry.options)


async def test_saving_boiler_step_keeps_permit_boiler(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, source_entities: None
) -> None:
    entry = await _entry_with_boiler(hass, mock_config_entry, source_entities)
    result = await _save(hass, entry, "boiler")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    _assert_boiler(entry.options)
    assert entry.options["boiler_control_enabled"] is False
