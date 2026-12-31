"""Store of the one-off migration markers of one config entry (no owner data)."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import MIGRATION_MARKER_STORAGE_KEY, MIGRATION_MARKER_STORAGE_VERSION

_LOGGER = logging.getLogger(__name__)

#: Marker name of the duplicate-sensor registry migration (#5314).
DUPLICATE_SENSORS_MARKER = "duplicate_sensors_disabled"


class MigrationMarkerStore:
    """Record that a one-off migration ran; never raises."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass,
            MIGRATION_MARKER_STORAGE_VERSION,
            MIGRATION_MARKER_STORAGE_KEY.format(entry_id=entry_id),
        )

    async def async_is_done(self, name: str) -> bool:
        try:
            raw = await self._store.async_load()
        except Exception:
            _LOGGER.debug("migration marker unreadable", exc_info=True)
            return False
        return isinstance(raw, dict) and raw.get(name) is True

    async def async_mark_done(self, name: str) -> None:
        try:
            raw = await self._store.async_load()
            data = dict(raw) if isinstance(raw, dict) else {}
            data[name] = True
            await self._store.async_save(data)
        except Exception:
            _LOGGER.debug("migration marker not saved", exc_info=True)

    async def async_remove(self) -> None:
        try:
            await self._store.async_remove()
        except Exception:
            _LOGGER.debug("migration marker not removed", exc_info=True)
