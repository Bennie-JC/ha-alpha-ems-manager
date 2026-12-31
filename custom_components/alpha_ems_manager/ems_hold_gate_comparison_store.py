"""Persistent day records of the old against new hold-gate comparison.

One ``.storage`` document per entry, ``{"days": {day: record}}``. Diagnostics
only: nothing here reads back into a write path. A document that cannot be read
loads empty; older day records are decoded with defaults.
"""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import (
    HOLD_GATE_COMPARISON_SAVE_DELAY,
    HOLD_GATE_COMPARISON_STORAGE_KEY,
    HOLD_GATE_COMPARISON_STORAGE_VERSION,
)
from .ems.insight.hold_gate_comparison import (
    decode_day,
    encode_day,
    prune_days,
)

_LOGGER = logging.getLogger(__name__)


class HoldGateComparisonStore:
    """Bounded day records of one config entry."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass,
            HOLD_GATE_COMPARISON_STORAGE_VERSION,
            HOLD_GATE_COMPARISON_STORAGE_KEY.format(entry_id=entry_id),
        )
        self.days: dict[str, dict[str, Any]] = {}

    async def async_load(self) -> None:
        """Load the document; any problem leaves the store empty."""
        self.days = {}
        try:
            raw = await self._store.async_load()
            days = raw.get("days") if isinstance(raw, dict) else None
            if isinstance(days, dict):
                for key, value in days.items():
                    record = decode_day(value, str(key))
                    if record is not None:
                        self.days[record["day"]] = record
                self.days = prune_days(self.days)
        except Exception as err:  # diagnostics only: never block setup
            self.days = {}
            _LOGGER.warning(
                "Hold gate comparison store could not be read (%s); starting empty",
                type(err).__name__,
            )

    def _data(self) -> dict[str, Any]:
        return {"days": {k: encode_day(v) for k, v in prune_days(self.days).items()}}

    def schedule_save(self) -> None:
        """Save soon (delayed, so a burst of samples is one write)."""
        self._store.async_delay_save(self._data, HOLD_GATE_COMPARISON_SAVE_DELAY)

    async def async_flush(self) -> None:
        """Write the current days now (stop and unload)."""
        # ``async_save`` cancels the pending delayed write before writing.
        await self._store.async_save(self._data())

    async def async_remove(self) -> None:
        """Delete the stored file and drop the days (entry removal)."""
        self.days = {}
        await self._store.async_remove()
