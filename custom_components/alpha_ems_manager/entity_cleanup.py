"""Registry cleanup helpers for the sensor platform of this integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN


def remove_sensor_registry_entries(
    hass: HomeAssistant, entry: ConfigEntry, keys: tuple[str, ...] | frozenset[str]
) -> None:
    """Remove the sensor registry entries of ``keys`` for this config entry only.

    Registry unique ids are ``<entry_id>_<key>``; an entry matches only when its
    unique id equals that string exactly, within the sensor platform of this
    integration. Removal is unconditional.
    """
    if not keys:
        return
    wanted = {f"{entry.entry_id}_{key}" for key in keys}
    registry = er.async_get(hass)
    for registered in er.async_entries_for_config_entry(registry, entry.entry_id):
        if registered.domain != "sensor" or registered.platform != DOMAIN:
            continue
        if registered.unique_id in wanted:
            registry.async_remove(registered.entity_id)
