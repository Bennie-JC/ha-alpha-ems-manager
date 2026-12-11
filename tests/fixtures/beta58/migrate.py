"""Vendored beta.58 `async_migrate_entry` (see README.md); body copied verbatim."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONFIG_ENTRY_VERSION, LEGACY_CONF_MARKER

_LOGGER = logging.getLogger(__name__)


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Refuse to load a config entry written by the previous source model.

    Version 1 configured six individual Frank entities, a cumulative daily
    house-load counter and a battery capacity entity. Version 2 configures an
    instantaneous house-load power sensor, sign conventions and config-entry
    references. The two share **no** keys, and none of the v1 values can be
    mapped onto a v2 field without inventing a selection on the user's behalf.

    Returning ``False`` puts the entry into a visible migration-failed state.
    That is deliberately louder than the alternative: loading it would produce
    four healthy-looking sensors attached to no source at all, learning nothing
    and logging nothing.
    """
    if entry.version < CONFIG_ENTRY_VERSION:
        legacy = LEGACY_CONF_MARKER in entry.data
        _LOGGER.error(
            "Alpha EMS Manager config entry %s uses the version %s source "
            "model%s, which cannot be converted to the version %s model: the "
            "two share no configuration keys. Remove this entry and add the "
            "integration again to select the new sources. No other Home "
            "Assistant data is affected, but note that learning history is "
            "stored per config entry: the replacement entry starts a fresh "
            "history rather than inheriting this one",
            entry.title,
            entry.version,
            " (it still selects a cumulative daily house-load counter)"
            if legacy
            else "",
            CONFIG_ENTRY_VERSION,
        )
        return False

    # Nothing newer than the current version is understood either.
    return entry.version == CONFIG_ENTRY_VERSION
