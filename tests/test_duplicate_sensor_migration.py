"""#5314: duplicate sensors are disabled by default and by a one-off migration."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_registry import RegistryEntryDisabler
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.const import DOMAIN
from custom_components.alpha_ems_manager.diagnostics import _sensor_states_block
from custom_components.alpha_ems_manager.ems_migration_marker_store import (
    DUPLICATE_SENSORS_MARKER,
    MigrationMarkerStore,
)

from .conftest import TEST_TIMEZONE

KEYS = ("measured_load_so_far", "economic_value")


def _entry_for(hass: HomeAssistant, entry: MockConfigEntry, key: str):
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_{key}"
    )
    return registry, entity_id


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.config.async_set_time_zone(TEST_TIMEZONE)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _reload(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def test_duplicate_keys_and_descriptions() -> None:
    assert {
        "measured_load_so_far",
        "economic_value",
        "ng_destination_explanation",
    } == sensor_module.DUPLICATE_SENSOR_KEYS
    descriptions = (
        *sensor_module.SENSORS,
        *sensor_module.EXPECTATION_TOTAL_SENSORS,
        sensor_module.DESTINATION_SENSOR,
    )
    for d in descriptions:
        # The ten technical sensors of #5322 are disabled by default too.
        expected = d.key not in sensor_module.DUPLICATE_SENSOR_KEYS and d.key not in {
            "expected_remaining_load",
            "ng_solve_time",
        }
        assert d.entity_registry_enabled_default is expected, d.key


async def test_fresh_install_creates_disabled_by_integration(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, source_entities: None
) -> None:
    """AC-2: real setup; the flag reaches the entity and the registry."""
    await _setup(hass, mock_config_entry)
    for key in KEYS:
        registry, entity_id = _entry_for(hass, mock_config_entry, key)
        assert (
            registry.async_get(entity_id).disabled_by
            is RegistryEntryDisabler.INTEGRATION
        )
        assert hass.states.get(entity_id) is None
    _, kept = _entry_for(hass, mock_config_entry, "actual_load_so_far")
    assert er.async_get(hass).async_get(kept).disabled_by is None
    assert hass.states.get(kept) is not None
    desc = sensor_module.AlphaEmsSensor(
        mock_config_entry.runtime_data, sensor_module.DESTINATION_SENSOR
    )
    assert desc.entity_registry_enabled_default is False
    keep = sensor_module.AlphaEmsSensor(
        mock_config_entry.runtime_data, sensor_module.SENSORS[0]
    )
    assert keep.entity_registry_enabled_default is True


def _seed(hass, entry, key, disabled_by):
    registry = er.async_get(hass)
    reg_entry = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{entry.entry_id}_{key}",
        config_entry=entry,
        suggested_object_id=f"alpha_ems_{key}",
    )
    registry.async_update_entity(reg_entry.entity_id, disabled_by=disabled_by)
    return reg_entry.entity_id


async def test_existing_install_migration(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, source_entities: None
) -> None:
    """AC-3 and AC-4 through the real setup."""
    entry = mock_config_entry
    entry.add_to_hass(hass)
    enabled = _seed(hass, entry, "measured_load_so_far", None)
    user = _seed(hass, entry, "economic_value", RegistryEntryDisabler.USER)
    await _setup(hass, entry)
    registry = er.async_get(hass)
    assert registry.async_get(enabled).disabled_by is RegistryEntryDisabler.INTEGRATION
    assert registry.async_get(user).disabled_by is RegistryEntryDisabler.USER
    assert await MigrationMarkerStore(hass, entry.entry_id).async_is_done(
        DUPLICATE_SENSORS_MARKER
    )
    # The user re-enables one; a restart keeps it enabled (marker is set).
    registry.async_update_entity(enabled, disabled_by=None)
    await _reload(hass, entry)
    assert registry.async_get(enabled).disabled_by is None
    assert registry.async_get(user).disabled_by is RegistryEntryDisabler.USER
    # Nothing was removed.
    for eid in (enabled, user):
        assert registry.async_get(eid) is not None


async def test_entry_removal_removes_marker(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, source_entities: None
) -> None:
    await _setup(hass, mock_config_entry)
    entry_id = mock_config_entry.entry_id
    store = MigrationMarkerStore(hass, entry_id)
    assert await store.async_is_done(DUPLICATE_SENSORS_MARKER)
    assert await hass.config_entries.async_remove(entry_id)
    await hass.async_block_till_done()
    assert not await MigrationMarkerStore(hass, entry_id).async_is_done(
        DUPLICATE_SENSORS_MARKER
    )


@pytest.mark.parametrize("reenabled", [False, True])
async def test_sensor_states_skips_duplicate_keys(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    source_entities: None,
    reenabled: bool,
) -> None:
    """AC-5: no sensor_states entry for a duplicate key, enabled or not."""
    await _setup(hass, mock_config_entry)
    if reenabled:
        for key in KEYS:
            registry, entity_id = _entry_for(hass, mock_config_entry, key)
            registry.async_update_entity(entity_id, disabled_by=None)
        await hass.async_block_till_done()
    block = _sensor_states_block(mock_config_entry.runtime_data)
    text = repr(block)
    for key in sensor_module.DUPLICATE_SENSOR_KEYS:
        assert key not in text


async def test_helper_leaves_integration_and_user_disabled_and_other_entries(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    from custom_components.alpha_ems_manager.entity_cleanup import (
        disable_duplicate_sensor_entries,
    )

    entry = mock_config_entry
    entry.add_to_hass(hass)
    integ = _seed(
        hass, entry, "ng_destination_explanation", RegistryEntryDisabler.INTEGRATION
    )
    user = _seed(hass, entry, "economic_value", RegistryEntryDisabler.USER)
    live = _seed(hass, entry, "measured_load_so_far", None)
    other = _seed(hass, entry, "actual_load_so_far", None)
    disable_duplicate_sensor_entries(hass, entry, sensor_module.DUPLICATE_SENSOR_KEYS)
    registry = er.async_get(hass)
    assert registry.async_get(integ).disabled_by is RegistryEntryDisabler.INTEGRATION
    assert registry.async_get(user).disabled_by is RegistryEntryDisabler.USER
    assert registry.async_get(live).disabled_by is RegistryEntryDisabler.INTEGRATION
    assert registry.async_get(other).disabled_by is None
