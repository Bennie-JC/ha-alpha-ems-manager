"""Config entry 2.9 -> 2.10: the old untouched wear default is dropped."""

from __future__ import annotations

from types import SimpleNamespace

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
    CONF_EV_CONTROL_STAGE,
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
    assert entry.minor_version == 18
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
    assert entry.minor_version == 18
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
    # The later 2.11 -> 2.12 and 2.16 -> 2.17 and 2.17 -> 2.18 steps only add keys.
    assert dict(entry.options) == {
        **first,
        CONF_EV_CONTROL_STAGE: "shadow",
        "inverter_ac_max_kw": 10.0,
        "inverter_model": "SMILE-G3-T10",
        "boiler_comfort_c": 52.5,
    }


def _resolution(options):
    from custom_components.alpha_ems_manager.ems_bridge import resolved_wear_dc

    coord = SimpleNamespace(
        config=SimpleNamespace(battery_capacity_kwh=22.8),
        entry=SimpleNamespace(data={}, options=options),
    )
    return resolved_wear_dc(coord)


async def test_a_stored_legacy_default_resolves_to_derived_after_migration(
    hass: HomeAssistant,
) -> None:
    """The dropped 0.005 leaves no floor: the source is the derived value."""
    from custom_components.alpha_ems_manager.const import WEAR_SOURCE_DERIVED

    entry = _entry(
        hass,
        {
            KEY: LEGACY_UNTOUCHED_WEAR_DEFAULT,
            "battery_investment_eur": 11000,
            "battery_warranty_cycles": 10000,
        },
    )
    assert await async_migrate_entry(hass, entry) is True
    assert KEY not in entry.options
    resolution = _resolution(dict(entry.options))
    assert resolution.source == WEAR_SOURCE_DERIVED
    assert resolution.inputs["floor_eur_per_ac_kwh"] is None
    assert resolution.inputs["floor_binding"] is False
