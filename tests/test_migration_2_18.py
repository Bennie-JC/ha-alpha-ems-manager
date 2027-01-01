"""Config entry 2.17 -> 2.18: the derived boiler comfort value is added."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import _MINOR_STEPS, async_migrate_entry
from custom_components.alpha_ems_manager.const import (
    CONF_BOILER_COMFORT_C,
    CONF_BOILER_T_MAX_C,
    CONF_BOILER_T_MIN_C,
    CONFIG_ENTRY_MINOR_VERSION,
    DOMAIN,
)
from custom_components.alpha_ems_manager.ems.assets.boiler_comfort import (
    resolve_boiler_comfort,
)


def _entry(hass, options, minor=17):
    entry = MockConfigEntry(
        domain=DOMAIN, version=2, minor_version=minor, data={"n": 1}, options=options
    )
    entry.add_to_hass(hass)
    return entry


def test_step_is_registered() -> None:
    assert CONFIG_ENTRY_MINOR_VERSION >= 18
    assert (2, 17) in _MINOR_STEPS


async def test_missing_key_gets_the_derived_value(hass: HomeAssistant) -> None:
    """AC-1: the derived midpoint is stored; AC-2: nothing else changes."""
    options = {CONF_BOILER_T_MIN_C: 40, CONF_BOILER_T_MAX_C: 60, "other": {"a": 1}}
    entry = _entry(hass, options)
    assert await async_migrate_entry(hass, entry) is True
    assert (entry.version, entry.minor_version) == (2, CONFIG_ENTRY_MINOR_VERSION)
    assert entry.options[CONF_BOILER_COMFORT_C] == 50.0
    assert (
        entry.options[CONF_BOILER_COMFORT_C]
        == resolve_boiler_comfort(options).comfort_c
    )
    assert set(entry.options) == {*options, CONF_BOILER_COMFORT_C}
    assert {k: v for k, v in entry.options.items() if k in options} == options
    assert dict(entry.data) == {"n": 1}


async def test_boiler_less_entry_gets_the_default_band_midpoint(
    hass: HomeAssistant,
) -> None:
    entry = _entry(hass, {"x": 1})
    assert await async_migrate_entry(hass, entry) is True
    assert entry.options[CONF_BOILER_COMFORT_C] == resolve_boiler_comfort({}).comfort_c
    assert entry.options["x"] == 1


async def test_stored_value_is_kept(hass: HomeAssistant) -> None:
    """AC-2: a stored comfort value is not overwritten."""
    entry = _entry(hass, {CONF_BOILER_COMFORT_C: 47.5})
    assert await async_migrate_entry(hass, entry) is True
    assert entry.options[CONF_BOILER_COMFORT_C] == 47.5


async def test_migration_is_idempotent(hass: HomeAssistant) -> None:
    """AC-3: a second run changes nothing."""
    entry = _entry(hass, {CONF_BOILER_T_MIN_C: 30, CONF_BOILER_T_MAX_C: 50})
    assert await async_migrate_entry(hass, entry) is True
    first = dict(entry.options)
    assert await async_migrate_entry(hass, entry) is True
    assert dict(entry.options) == first
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION


async def test_newer_minor_version_is_left_untouched(hass: HomeAssistant) -> None:
    entry = _entry(hass, {"x": 1}, minor=19)
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == 19
    assert dict(entry.options) == {"x": 1}
