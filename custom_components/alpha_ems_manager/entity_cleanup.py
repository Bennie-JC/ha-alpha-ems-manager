"""Registry cleanup helpers for the sensor and switch platforms."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_registry import RegistryEntryDisabler

from .const import DOMAIN


def _remove_registry_entries(
    hass: HomeAssistant,
    entry: ConfigEntry,
    domain: str,
    keys: tuple[str, ...] | frozenset[str],
) -> None:
    """Remove the ``domain`` registry entries of ``keys`` for this entry only.

    Registry unique ids are ``<entry_id>_<key>``; an entry matches only when its
    unique id equals that string exactly, within the ``domain`` platform of this
    integration. Removal is unconditional.
    """
    if not keys:
        return
    wanted = {f"{entry.entry_id}_{key}" for key in keys}
    registry = er.async_get(hass)
    for registered in er.async_entries_for_config_entry(registry, entry.entry_id):
        if registered.domain != domain or registered.platform != DOMAIN:
            continue
        if registered.unique_id in wanted:
            registry.async_remove(registered.entity_id)


def remove_sensor_registry_entries(
    hass: HomeAssistant, entry: ConfigEntry, keys: tuple[str, ...] | frozenset[str]
) -> None:
    """Remove the sensor registry entries of ``keys`` for this config entry only."""
    _remove_registry_entries(hass, entry, "sensor", keys)


def remove_switch_registry_entries(
    hass: HomeAssistant, entry: ConfigEntry, keys: tuple[str, ...] | frozenset[str]
) -> None:
    """Remove the switch registry entries of ``keys`` for this config entry only."""
    _remove_registry_entries(hass, entry, "switch", keys)


def disable_duplicate_sensor_entries(
    hass: HomeAssistant, entry: ConfigEntry, keys: tuple[str, ...] | frozenset[str]
) -> None:
    """Disable the enabled sensor registry entries of ``keys`` (this entry only).

    Entries already disabled, by the user or by the integration, are untouched.
    Nothing is removed.
    """
    wanted = {f"{entry.entry_id}_{key}" for key in keys}
    registry = er.async_get(hass)
    for registered in er.async_entries_for_config_entry(registry, entry.entry_id):
        if registered.domain != "sensor" or registered.platform != DOMAIN:
            continue
        if registered.unique_id in wanted and registered.disabled_by is None:
            registry.async_update_entity(
                registered.entity_id, disabled_by=RegistryEntryDisabler.INTEGRATION
            )
