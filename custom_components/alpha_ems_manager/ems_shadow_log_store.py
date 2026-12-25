"""Persistent store of the per-quarter shadow log (EV, climate, boiler).

One ``.storage`` document per entry, ``{"rows": [row, ...]}`` with the compact
rows of ``ems.insight.shadow_log``. A row for the same quarter and component
replaces the earlier one. Rows older than ``SHADOW_LOG_RETENTION_DAYS`` before
the newest row are dropped; when the serialised document would exceed
``SHADOW_LOG_MAX_BYTES`` the oldest rows go first and
``retention_days_effective`` reports the shorter span. The retention is never
lowered to fit.

A document that cannot be read, or that carries a newer version than this code
knows, loads empty and read-only: nothing is written and the file on disk stays
untouched.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import (
    SHADOW_LOG_MAX_BYTES,
    SHADOW_LOG_RETENTION_DAYS,
    SHADOW_LOG_SAVE_DELAY,
    SHADOW_LOG_STORAGE_KEY,
    SHADOW_LOG_STORAGE_VERSION,
)
from .ems.insight.shadow_log import summarise, valid_row

_LOGGER = logging.getLogger(__name__)
_MINUTES_PER_DAY = 1440


class _ShadowBackend(Store[dict[str, Any]]):
    """Store whose migration hook refuses a newer version."""

    async def _async_migrate_func(
        self,
        old_major_version: int,
        old_minor_version: int,
        old_data: dict[str, Any],
    ) -> dict[str, Any]:
        if old_major_version > SHADOW_LOG_STORAGE_VERSION:
            raise ValueError(f"shadow log version {old_major_version} is newer")
        return old_data


class ShadowLogStore:
    """Shadow log rows of one config entry."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        *,
        max_bytes: int = SHADOW_LOG_MAX_BYTES,
    ) -> None:
        self._store = _ShadowBackend(
            hass,
            SHADOW_LOG_STORAGE_VERSION,
            SHADOW_LOG_STORAGE_KEY.format(entry_id=entry_id),
            atomic_writes=True,
        )
        self._max_bytes = max_bytes
        self._rows: dict[tuple[int, str], dict[str, Any]] = {}
        self._dirty = False
        self._read_only = False
        self._effective: float = float(SHADOW_LOG_RETENTION_DAYS)

    @property
    def read_only(self) -> bool:
        """Whether the stored document could not be read and is protected."""
        return self._read_only

    @property
    def retention_days_effective(self) -> float:
        """Days kept: the retention, or the shorter span the size cap left."""
        return self._effective

    @property
    def rows(self) -> list[dict[str, Any]]:
        """The rows, oldest first (copies)."""
        return [dict(self._rows[k]) for k in sorted(self._rows)]

    async def async_load(self) -> None:
        """Load the document; an unreadable or newer one leaves the store read-only."""
        self._rows = {}
        self._dirty = False
        self._read_only = False
        self._effective = float(SHADOW_LOG_RETENTION_DAYS)
        try:
            raw = await self._store.async_load()
            if raw is None:
                return
            rows = raw["rows"]
            if not isinstance(rows, list) or not all(valid_row(r) for r in rows):
                raise ValueError("malformed shadow log document")
        except Exception as err:
            self._read_only = True
            self._rows = {}
            _LOGGER.warning(
                "Shadow log store could not be read (%s: %s); starting empty and "
                "leaving the stored file untouched",
                type(err).__name__,
                err,
            )
            return
        self._rows = {(r["q"], r["c"]): dict(r) for r in rows}
        self._trim()

    def put(self, row: dict[str, Any]) -> bool:
        """Add or replace a row; False when refused (read-only or malformed)."""
        if self._read_only or not valid_row(row):
            return False
        self._rows[(row["q"], row["c"])] = dict(row)
        self._trim()
        self._dirty = True
        self.schedule_save()
        return True

    def summary(self) -> dict[str, Any]:
        """Diagnostics block: counts, unknown reasons and the last rows."""
        return summarise(self._rows.values(), self._effective)

    def _trim(self) -> None:
        if not self._rows:
            self._effective = float(SHADOW_LOG_RETENTION_DAYS)
            return
        newest = max(q for q, _ in self._rows)
        floor = newest - SHADOW_LOG_RETENTION_DAYS * _MINUTES_PER_DAY
        for key in [k for k in self._rows if k[0] < floor]:
            del self._rows[key]
        self._effective = float(SHADOW_LOG_RETENTION_DAYS)
        ordered = sorted(self._rows)
        size = len(json.dumps(self._data(), separators=(",", ":")))
        if size <= self._max_bytes:
            return
        drop = 0
        while drop < len(ordered) - 1 and size > self._max_bytes:
            size -= (
                len(json.dumps(self._rows[ordered[drop]], separators=(",", ":"))) + 1
            )
            drop += 1
        for key in ordered[:drop]:
            del self._rows[key]
        span = (ordered[-1][0] - ordered[drop][0]) / _MINUTES_PER_DAY
        self._effective = round(min(span, SHADOW_LOG_RETENTION_DAYS - 0.01), 2)

    def schedule_save(self) -> None:
        """Schedule a delayed save when something changed."""
        if self._dirty and not self._read_only:
            self._store.async_delay_save(self._data, SHADOW_LOG_SAVE_DELAY)

    def _data(self) -> dict[str, Any]:
        return {"rows": [self._rows[k] for k in sorted(self._rows)]}

    async def async_flush(self) -> None:
        """Write pending rows immediately (stop and unload)."""
        if self._dirty and not self._read_only:
            await self._store.async_save(self._data())
            self._dirty = False

    async def async_remove(self) -> None:
        """Delete the stored document of this entry."""
        self._rows = {}
        self._dirty = False
        await self._store.async_remove()
