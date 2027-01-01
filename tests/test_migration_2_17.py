"""Config entry 2.16 -> 2.17: the inverter AC limit and model are added."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import _MINOR_STEPS, async_migrate_entry
from custom_components.alpha_ems_manager.const import (
    CONFIG_ENTRY_MINOR_VERSION,
    DOMAIN,
)


def _entry(hass, options, minor=16):
    entry = MockConfigEntry(
        domain=DOMAIN, version=2, minor_version=minor, data={"n": 1}, options=options
    )
    entry.add_to_hass(hass)
    return entry


def test_step_is_registered() -> None:
    assert CONFIG_ENTRY_MINOR_VERSION >= 17
    assert (2, 16) in _MINOR_STEPS


async def test_missing_keys_are_added_and_nothing_else_changes(
    hass: HomeAssistant,
) -> None:
    """AC-4: the AC limit defaults to 10.0; other options and data stay."""
    options = {"battery_max_discharge_kw": 5.0, "other": {"a": 1}}
    entry = _entry(hass, options)
    assert await async_migrate_entry(hass, entry) is True
    assert (entry.version, entry.minor_version) == (2, CONFIG_ENTRY_MINOR_VERSION)
    assert entry.options["inverter_ac_max_kw"] == 10.0
    assert entry.options["inverter_model"] == "SMILE-G3-T10"
    assert {k: v for k, v in entry.options.items() if k in options} == options
    assert set(entry.options) == {
        *options,
        "inverter_ac_max_kw",
        "inverter_model",
        "boiler_comfort_c",
    }
    assert dict(entry.data) == {"n": 1}


async def test_existing_values_are_kept(hass: HomeAssistant) -> None:
    """AC-4: an entry that already has a value keeps it."""
    entry = _entry(hass, {"inverter_ac_max_kw": 6.5, "inverter_model": "X"})
    assert await async_migrate_entry(hass, entry) is True
    assert entry.options["inverter_ac_max_kw"] == 6.5
    assert entry.options["inverter_model"] == "X"


async def test_newer_minor_version_is_left_untouched(hass: HomeAssistant) -> None:
    entry = _entry(hass, {"x": 1}, minor=19)
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == 19
    assert dict(entry.options) == {"x": 1}
