"""Persistent write-budget shadow day records (diagnostics only).

One ``.storage`` document per entry, ``{"days": {day: [record, ...]}}``, the
last ``WRITE_BUDGET_SHADOW_KEEP_DAYS`` days. Nothing here reads back into a
plan or write path. A document that cannot be read loads empty.
"""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import (
    WRITE_BUDGET_SHADOW_KEEP_DAYS,
    WRITE_BUDGET_SHADOW_SAVE_DELAY,
    WRITE_BUDGET_SHADOW_STORAGE_KEY,
    WRITE_BUDGET_SHADOW_STORAGE_VERSION,
)

_LOGGER = logging.getLogger(__name__)


def _prune(days: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    keep = sorted(days)[-WRITE_BUDGET_SHADOW_KEEP_DAYS:]
    return {k: days[k] for k in keep}


class WriteBudgetShadowStore:
    """Bounded shadow day records of one config entry."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass,
            WRITE_BUDGET_SHADOW_STORAGE_VERSION,
            WRITE_BUDGET_SHADOW_STORAGE_KEY.format(entry_id=entry_id),
        )
        self.days: dict[str, list[dict[str, Any]]] = {}

    async def async_load(self) -> None:
        """Load the document; any problem leaves the store empty."""
        self.days = {}
        try:
            raw = await self._store.async_load()
            days = raw.get("days") if isinstance(raw, dict) else None
            if isinstance(days, dict):
                for key, value in days.items():
                    if isinstance(value, list):
                        self.days[str(key)] = [r for r in value if isinstance(r, dict)]
                self.days = _prune(self.days)
        except Exception as err:  # diagnostics only: never block setup
            self.days = {}
            _LOGGER.warning(
                "Write budget shadow store could not be read (%s); starting empty",
                type(err).__name__,
            )

    def _data(self) -> dict[str, Any]:
        self.days = _prune(self.days)
        return {"days": {k: list(v) for k, v in self.days.items()}}

    def schedule_save(self) -> None:
        """Save soon (delayed, so a burst of decisions is one write)."""
        self._store.async_delay_save(self._data, WRITE_BUDGET_SHADOW_SAVE_DELAY)

    async def async_flush(self) -> None:
        """Write the current days now (stop and unload)."""
        # ``async_save`` cancels the pending delayed write before writing.
        await self._store.async_save(self._data())

    async def async_remove(self) -> None:
        """Delete the stored file and drop the days (entry removal)."""
        self.days = {}
        await self._store.async_remove()
