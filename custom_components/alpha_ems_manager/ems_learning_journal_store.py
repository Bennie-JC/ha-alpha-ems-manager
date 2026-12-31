"""Learning journal: bounded lines of what the system learned (record only).

One ``.storage`` document per entry, ``{"lines": [line, ...]}``, oldest first.
Nothing in the control path reads it; diagnostics show it. The newest
``LEARNING_JOURNAL_MAX_LINES`` lines are kept and the serialised document is
capped at ``LEARNING_JOURNAL_MAX_BYTES`` (oldest lines go first, the newest is
always kept). A single line above ``LEARNING_JOURNAL_MAX_LINE_BYTES`` is
refused and counted.

A missing document loads empty. A document that cannot be read, or that
carries a newer major version than this code knows, loads empty and
read-only: nothing is written and the file on disk stays untouched.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import (
    LEARNING_JOURNAL_MAX_BYTES,
    LEARNING_JOURNAL_MAX_LINE_BYTES,
    LEARNING_JOURNAL_MAX_LINES,
    LEARNING_JOURNAL_SAVE_DELAY,
    LEARNING_JOURNAL_STORAGE_KEY,
    LEARNING_JOURNAL_STORAGE_VERSION,
)

_LOGGER = logging.getLogger(__name__)

TZ = ZoneInfo("Europe/Amsterdam")
CATEGORIES = (
    "ev",
    "boiler",
    "load_airco",
    "outliers",
    "solar",
    "battery_efficiency",
    "financial",
    "deviation",
)
STATUSES = ("shadow", "active", "reverted")
#: Every field of a line; absent values are stored as ``None``.
FIELDS = (
    "time",
    "category",
    "item",
    "old_value",
    "new_value",
    "evidence_days",
    "error_24h_before",
    "error_24h_after",
    "error_7d_before",
    "error_7d_after",
    "eur_effect",
    "would_change_strategy",
    "status",
)


def _size(obj: Any) -> int:
    return len(json.dumps(obj, separators=(",", ":"), default=str).encode())


class _JournalBackend(Store[dict[str, Any]]):
    """Store whose migration hook keeps older data and refuses a newer version."""

    async def _async_migrate_func(
        self,
        old_major_version: int,
        old_minor_version: int,
        old_data: dict[str, Any],
    ) -> dict[str, Any]:
        if old_major_version > LEARNING_JOURNAL_STORAGE_VERSION:
            raise ValueError(f"journal version {old_major_version} is newer")
        return old_data


class LearningJournalStore:
    """Bounded learning journal of one config entry."""

    def __init__(self, hass: HomeAssistant, entry_id: str, now: Any = None) -> None:
        self._store = _JournalBackend(
            hass,
            LEARNING_JOURNAL_STORAGE_VERSION,
            LEARNING_JOURNAL_STORAGE_KEY.format(entry_id=entry_id),
            atomic_writes=True,
        )
        self._now = now or (lambda: datetime.now(TZ))
        self._lines: list[dict[str, Any]] = []
        self._dirty = False
        self._read_only = False
        self._refused = 0

    @property
    def read_only(self) -> bool:
        """Whether the stored document could not be read and is protected."""
        return self._read_only

    @property
    def refused(self) -> int:
        """Lines refused (invalid, too large or read-only)."""
        return self._refused

    async def async_load(self) -> None:
        """Load the document; a missing one is empty, a newer one read-only."""
        self._lines = []
        self._dirty = False
        self._read_only = False
        try:
            raw = await self._store.async_load()
            if raw is None:
                return
            lines = raw["lines"]
            if not isinstance(lines, list) or any(
                not isinstance(v, dict) for v in lines
            ):
                raise ValueError("malformed journal document")
        except Exception as err:
            self._read_only = True
            self._lines = []
            _LOGGER.warning(
                "Learning journal could not be read (%s: %s); starting empty and "
                "leaving the stored file untouched",
                type(err).__name__,
                err,
            )
            return
        self._lines = [dict(v) for v in lines]

    def lines(self) -> list[dict[str, Any]]:
        """Return every stored line, oldest first."""
        return [dict(v) for v in self._lines]

    def append_line(
        self,
        category: str,
        item: str,
        *,
        old_value: Any = None,
        new_value: Any = None,
        evidence_days: int | None = None,
        error_24h_before: float | None = None,
        error_24h_after: float | None = None,
        error_7d_before: float | None = None,
        error_7d_after: float | None = None,
        eur_effect: float | None = None,
        would_change_strategy: bool | None = None,
        status: str = "shadow",
    ) -> bool:
        """Append one line; return whether it was kept.

        Refused (and counted) for an unknown category or status, an empty
        item, a value that is not JSON, a line above the line byte cap, or a
        read-only store.
        """
        if (
            self._read_only
            or category not in CATEGORIES
            or status not in STATUSES
            or not isinstance(item, str)
            or not item
        ):
            self._refused += 1
            return False
        line = {
            "time": self._now().astimezone(TZ).isoformat(timespec="seconds"),
            "category": category,
            "item": item,
            "old_value": old_value,
            "new_value": new_value,
            "evidence_days": evidence_days,
            "error_24h_before": error_24h_before,
            "error_24h_after": error_24h_after,
            "error_7d_before": error_7d_before,
            "error_7d_after": error_7d_after,
            "eur_effect": eur_effect,
            "would_change_strategy": would_change_strategy,
            "status": status,
        }
        try:
            json.dumps(line, allow_nan=False)
            size = _size(line)
        except (TypeError, ValueError):
            self._refused += 1
            return False
        if size > LEARNING_JOURNAL_MAX_LINE_BYTES:
            self._refused += 1
            return False
        self._lines.append(line)
        del self._lines[:-LEARNING_JOURNAL_MAX_LINES]
        total = _size(self._lines)
        while len(self._lines) > 1 and total > LEARNING_JOURNAL_MAX_BYTES:
            total -= _size(self._lines.pop(0)) + 1
        self._dirty = True
        self.schedule_save()
        return True

    def counts(self) -> dict[str, Any]:
        """Return counts by category and status (never raises)."""
        by_category: dict[str, int] = {}
        by_status: dict[str, int] = {}
        for line in self._lines:
            c, s = str(line.get("category")), str(line.get("status"))
            by_category[c] = by_category.get(c, 0) + 1
            by_status[s] = by_status.get(s, 0) + 1
        return {"by_category": by_category, "by_status": by_status}

    def _data(self) -> dict[str, Any]:
        return {"lines": self._lines}

    def schedule_save(self) -> None:
        """Schedule a delayed save when something changed."""
        if self._dirty and not self._read_only:
            self._store.async_delay_save(self._data, LEARNING_JOURNAL_SAVE_DELAY)

    async def async_flush(self) -> None:
        """Write pending lines immediately (stop and unload)."""
        if self._dirty and not self._read_only:
            await self._store.async_save(self._data())
            self._dirty = False

    async def async_remove(self) -> None:
        """Delete the stored document of this entry (not when read-only)."""
        if self._read_only:
            return
        self._lines = []
        self._dirty = False
        await self._store.async_remove()
