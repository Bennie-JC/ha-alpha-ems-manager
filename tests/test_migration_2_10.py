"""Config entry 2.9 -> 2.10: the old untouched wear default is dropped."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import (
    _migrate_2_9_to_2_10,
    async_migrate_entry,
)
from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH as KEY,
)
from custom_components.alpha_ems_manager.const import (
    CONFIG_ENTRY_MINOR_VERSION,
    DOMAIN,
    LEGACY_UNTOUCHED_WEAR_DEFAULT,
)


def _entry(hass, options):
    entry = MockConfigEntry(
        domain=DOMAIN, version=2, minor_version=9, data={"n": 1}, options=options
    )
    entry.add_to_hass(hass)
    return entry


async def test_untouched_default_is_dropped_and_backed_up(hass: HomeAssistant) -> None:
    entry = _entry(hass, {KEY: LEGACY_UNTOUCHED_WEAR_DEFAULT, "other": 1})
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION == 10
    assert KEY not in entry.options
    assert entry.options["other"] == 1
    assert entry.options["migration_backup"]["dropped"] == [
        {"key": KEY, "value": LEGACY_UNTOUCHED_WEAR_DEFAULT, "target": None}
    ]
    assert dict(entry.data) == {"n": 1}


@pytest.mark.parametrize("value", [0.0, 0.02, 0.037])
async def test_other_stored_values_survive(hass: HomeAssistant, value) -> None:
    entry = _entry(hass, {KEY: value})
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == 10
    assert entry.options[KEY] == value
    assert "migration_backup" not in entry.options


async def test_an_existing_backup_is_extended_not_replaced(hass: HomeAssistant) -> None:
    marker = {"source_minor_version": 5, "timestamp": "t", "dropped": [{"key": "a"}]}
    entry = _entry(hass, {KEY: 0.005, "migration_backup": marker})
    _migrate_2_9_to_2_10(hass, entry)
    backup = entry.options["migration_backup"]
    assert backup["source_minor_version"] == 5
    assert [d["key"] for d in backup["dropped"]] == ["a", KEY]


async def test_the_step_is_idempotent(hass: HomeAssistant) -> None:
    entry = _entry(hass, {KEY: LEGACY_UNTOUCHED_WEAR_DEFAULT})
    _migrate_2_9_to_2_10(hass, entry)
    first = dict(entry.options)
    _migrate_2_9_to_2_10(hass, entry)
    assert dict(entry.options) == first
    assert await async_migrate_entry(hass, entry) is True
    assert dict(entry.options) == first
