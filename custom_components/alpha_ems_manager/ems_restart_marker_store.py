"""Small store for the last-good-plan marker and plan snapshot (no owner data)."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import RESTART_MARKER_STORAGE_KEY, RESTART_MARKER_STORAGE_VERSION

_LOGGER = logging.getLogger(__name__)


class RestartMarkerStore:
    """Load and save the marker of one config entry; never raises."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass,
            RESTART_MARKER_STORAGE_VERSION,
            RESTART_MARKER_STORAGE_KEY.format(entry_id=entry_id),
        )
        # The open recovery record rides along in the one document, so a
        # marker or plan write never drops it.
        self._recovery: dict[str, Any] | None = None

    async def async_load(self) -> Any:
        """Return the stored marker, or None when absent or unreadable."""
        try:
            return await self._store.async_load()
        except Exception:
            _LOGGER.debug("restart marker unreadable; cold start", exc_info=True)
            return None

    async def async_load_recovery(self) -> Any:
        """Return the stored recovery record, or None; never raises."""
        try:
            raw = await self._store.async_load()
            record = raw.get("recovery") if isinstance(raw, dict) else None
            self._recovery = dict(record) if isinstance(record, dict) else None
            return self._recovery
        except Exception:
            _LOGGER.debug("recovery record unreadable; cold start", exc_info=True)
            return None

    async def async_save_recovery(self, record: dict[str, Any] | None) -> None:
        """Write (or with None clear) the recovery start; never raises."""
        try:
            raw = await self._store.async_load()
            data = dict(raw) if isinstance(raw, dict) else {}
            self._recovery = dict(record) if record else None
            self._merge_recovery(data)
            await self._store.async_save(data)
        except Exception:
            _LOGGER.debug("recovery record not saved", exc_info=True)

    def _merge_recovery(self, data: dict[str, Any]) -> dict[str, Any]:
        if self._recovery:
            data["recovery"] = dict(self._recovery)
        else:
            data.pop("recovery", None)
        return data

    async def async_save_marker(self, marker: dict[str, Any]) -> None:
        try:
            await self._store.async_save(self._merge_recovery(dict(marker)))
        except Exception:
            _LOGGER.debug("restart marker not saved", exc_info=True)

    async def async_save_plan(self, snapshot: dict[str, Any]) -> None:
        """Write the marker keys and the plan snapshot together; never raises."""
        try:
            await self._store.async_save(self._merge_recovery(dict(snapshot)))
        except Exception:
            _LOGGER.debug("plan snapshot not saved", exc_info=True)
