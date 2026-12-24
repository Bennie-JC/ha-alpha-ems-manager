"""Small store for the last-good-plan marker and plan snapshot (no owner data)."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import RESTART_MARKER_STORAGE_KEY, RESTART_MARKER_STORAGE_VERSION
from .reload_reason import valid_record

_LOGGER = logging.getLogger(__name__)


def _carry_reload_reason(data: dict[str, Any], stored: Any) -> dict[str, Any]:
    """Copy a dict-valued ``reload_reason`` of the stored document into ``data``."""
    record = stored.get("reload_reason") if isinstance(stored, dict) else None
    if isinstance(record, dict):
        data["reload_reason"] = dict(record)
    return data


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

    async def async_remove(self) -> None:
        """Delete the document of a removed entry; never raises."""
        try:
            await self._store.async_remove()
        except Exception:
            _LOGGER.debug("restart marker not removed", exc_info=True)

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
            _carry_reload_reason(data, raw)
            await self._store.async_save(data)
        except Exception:
            _LOGGER.debug("recovery record not saved", exc_info=True)

    def _merge_recovery(self, data: dict[str, Any]) -> dict[str, Any]:
        if self._recovery:
            data["recovery"] = dict(self._recovery)
        else:
            data.pop("recovery", None)
        return data

    async def _with_reload_reason(self, document: dict[str, Any]) -> dict[str, Any]:
        """Merge recovery and carry the stored reload_reason into ``document``."""
        data = self._merge_recovery(dict(document))
        try:
            raw = await self._store.async_load()
        except Exception:
            raw = None
        return _carry_reload_reason(data, raw)

    async def async_save_marker(self, marker: dict[str, Any]) -> None:
        try:
            await self._store.async_save(await self._with_reload_reason(marker))
        except Exception:
            _LOGGER.debug("restart marker not saved", exc_info=True)

    async def async_save_plan(self, snapshot: dict[str, Any]) -> None:
        """Write the marker keys and the plan snapshot together; never raises."""
        try:
            await self._store.async_save(await self._with_reload_reason(snapshot))
        except Exception:
            _LOGGER.debug("plan snapshot not saved", exc_info=True)


async def async_save_reload_reason(
    hass: HomeAssistant, entry_id: str, record: dict[str, Any] | None
) -> None:
    """Set (or with None clear) ``reload_reason`` in the document; never raises."""
    try:
        store = RestartMarkerStore(hass, entry_id)
        raw = await store._store.async_load()
        data = dict(raw) if isinstance(raw, dict) else {}
        if record:
            data["reload_reason"] = dict(record)
        else:
            data.pop("reload_reason", None)
        await store._store.async_save(data)
    except Exception:
        _LOGGER.debug("reload reason not saved", exc_info=True)


async def async_load_reload_reason(
    hass: HomeAssistant, entry_id: str
) -> dict[str, Any] | None:
    """Return the persisted, valid reload reason, or None; never raises."""
    try:
        raw = await RestartMarkerStore(hass, entry_id).async_load()
        return valid_record(raw.get("reload_reason")) if isinstance(raw, dict) else None
    except Exception:
        return None
