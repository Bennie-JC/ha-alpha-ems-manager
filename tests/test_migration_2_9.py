"""Config entry 2.8 -> 2.9: add-only ``value_origin`` mapping."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import _migrate_2_8_to_2_9, async_migrate_entry
from custom_components.alpha_ems_manager.const import (
    CONFIG_ENTRY_MINOR_VERSION,
    DOMAIN,
)

OPTIONS = {"a": 1, "nested": {"x": [1, 2]}, "unknown_future_key": "keep"}


def _entry(hass, *, minor=8, options=None):
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=minor,
        data={"name": "Home"},
        options=dict(OPTIONS if options is None else options),
    )
    entry.add_to_hass(hass)
    return entry


async def test_minor_8_gains_empty_value_origin(hass: HomeAssistant) -> None:
    entry = _entry(hass)
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION == 9
    assert dict(entry.options) == {**OPTIONS, "value_origin": {}}
    assert dict(entry.data) == {"name": "Home"}


async def test_step_twice_changes_nothing(hass: HomeAssistant) -> None:
    entry = _entry(hass)
    _migrate_2_8_to_2_9(hass, entry)
    first = dict(entry.options)
    _migrate_2_8_to_2_9(hass, entry)
    assert dict(entry.options) == first
    assert await async_migrate_entry(hass, entry) is True
    assert dict(entry.options) == first


async def test_existing_value_origin_is_kept(hass: HomeAssistant) -> None:
    entry = _entry(hass, options={"value_origin": {"k": "user"}})
    assert await async_migrate_entry(hass, entry) is True
    assert dict(entry.options) == {"value_origin": {"k": "user"}}


async def test_minor_99_is_untouched(hass: HomeAssistant) -> None:
    entry = _entry(hass, minor=99)
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == 99
    assert dict(entry.options) == OPTIONS
