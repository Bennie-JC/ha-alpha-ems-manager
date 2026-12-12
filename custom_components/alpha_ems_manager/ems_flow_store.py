"""Separate persistent store for the realized-flow accumulator.

``NetReturnAccumulator`` (``ems_runner.py``) integrates the metered flows behind
the net-return, throughput and cycles sensors. Without this store a restart
empties it and the TOTAL-class sensors restart at zero with an unchanged
``last_reset``. The document has its own ``.storage`` file, key and version.

The storage key and version live here, not in ``const.py``. A missing, corrupt
or unknown-version document is discarded and the accumulator starts empty.
"""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

_LOGGER = logging.getLogger(__name__)

NET_RETURN_STORAGE_KEY = "alpha_ems_manager.net_return.{entry_id}"
NET_RETURN_STORAGE_VERSION = 1
#: Seconds a save is delayed so one refresh cycle never writes twice.
NET_RETURN_SAVE_DELAY = 60


class NetReturnStore:
    """Load, save and remove the accumulator document of one config entry."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass,
            NET_RETURN_STORAGE_VERSION,
            NET_RETURN_STORAGE_KEY.format(entry_id=entry_id),
        )
        self._document: dict[str, Any] | None = None
        self._loaded: dict[str, Any] | None = None

    @property
    def loaded(self) -> dict[str, Any] | None:
        """The document read at load time; ``None`` when absent or unusable."""
        return self._loaded

    async def async_load(self) -> None:
        """Read the stored document; absent, corrupt or newer data gives None."""
        self._loaded = None
        try:
            raw = await self._store.async_load()
        except Exception as err:
            _LOGGER.warning(
                "Net-return store could not be read (%s: %s); starting empty",
                type(err).__name__,
                err,
            )
            return
        if raw is None:
            return
        if not isinstance(raw, dict) or raw.get("version") != (
            NET_RETURN_STORAGE_VERSION
        ):
            _LOGGER.warning("Net-return store has an unknown version; starting empty")
            return
        self._loaded = raw

    def schedule_save(self, document: dict[str, Any]) -> None:
        """Remember ``document`` and schedule a delayed save of it."""
        self._document = document
        self._store.async_delay_save(self._data_to_save, NET_RETURN_SAVE_DELAY)

    async def async_flush(self) -> None:
        """Write the newest document now (used on unload); skipped when none."""
        if self._document is not None:
            await self._store.async_save(self._data_to_save())

    async def async_remove(self) -> None:
        """Delete the stored file and forget the held document."""
        self._document = None
        self._loaded = None
        await self._store.async_remove()

    def _data_to_save(self) -> dict[str, Any]:
        return dict(self._document or {})
