"""Persistent store of compact decision rows (one row per closed local day).

One ``.storage`` document per entry, ``{"days": {day: row}}``. Rows are free-form
dicts of a bounded schema supplied by the callers. The newest
``DECISION_DAY_RETENTION_DAYS`` calendar days are kept, counted back from the
newest stored date. The serialised document is capped at
``DECISION_DAY_MAX_BYTES``: the oldest days go first, but never below
``DECISION_DAY_MIN_RETENTION_DAYS`` stored days. A row above
``DECISION_DAY_MAX_ROW_BYTES`` serialised is refused and counted.

A late row for a stored day only fills fields that are still ``None`` (or
absent); a filled field is never overwritten.

A document that cannot be read, or that carries a newer major version than this
code knows, loads empty and read-only: nothing is written and the file on disk
stays untouched.
"""

from __future__ import annotations

import json
import logging
from datetime import date, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import (
    DECISION_DAY_MAX_BYTES,
    DECISION_DAY_MAX_ROW_BYTES,
    DECISION_DAY_MIN_RETENTION_DAYS,
    DECISION_DAY_RETENTION_DAYS,
    DECISION_DAY_SAVE_DELAY,
    DECISION_DAY_STORAGE_KEY,
    DECISION_DAY_STORAGE_VERSION,
)
from .ems.insight.decision_row import SCHEMA as ROW_SCHEMA
from .ems.insight.decision_row import normalise_holds

_LOGGER = logging.getLogger(__name__)

#: Distinct reasons kept per gap kind (and distinct kinds per day).
MAX_GAP_REASONS_PER_KIND = 16
MAX_GAP_KEY_CHARS = 48
GAP_OVERFLOW = "other"


def _size(obj: Any) -> int:
    """Return the compact serialised size in bytes."""
    return len(json.dumps(obj, separators=(",", ":"), default=str).encode())


class _DecisionBackend(Store[dict[str, Any]]):
    """Store whose migration hook keeps older data and refuses a newer version."""

    async def _async_migrate_func(
        self,
        old_major_version: int,
        old_minor_version: int,
        old_data: dict[str, Any],
    ) -> dict[str, Any]:
        if old_major_version > DECISION_DAY_STORAGE_VERSION:
            raise ValueError(f"decision store version {old_major_version} is newer")
        return old_data


class DecisionDayStore:
    """Compact decision rows of one config entry."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store = _DecisionBackend(
            hass,
            DECISION_DAY_STORAGE_VERSION,
            DECISION_DAY_STORAGE_KEY.format(entry_id=entry_id),
            atomic_writes=True,
        )
        self._days: dict[str, dict[str, Any]] = {}
        self._dirty = False
        self._read_only = False
        self._refused = 0

    @property
    def read_only(self) -> bool:
        """Whether the stored document could not be read and is protected."""
        return self._read_only

    @property
    def refused(self) -> int:
        """Rows refused because they were too large for the row or byte cap."""
        return self._refused

    async def async_load(self) -> None:
        """Load the document; an unreadable or newer one leaves the store read-only."""
        self._days = {}
        self._dirty = False
        self._read_only = False
        try:
            raw = await self._store.async_load()
            if raw is None:
                return
            days = raw["days"]
            if not isinstance(days, dict) or any(
                not isinstance(k, str) or not isinstance(v, dict)
                for k, v in days.items()
            ):
                raise ValueError("malformed decision document")
            for key in days:
                date.fromisoformat(key)
        except Exception as err:
            self._read_only = True
            self._days = {}
            _LOGGER.warning(
                "Decision day store could not be read (%s: %s); starting empty and "
                "leaving the stored file untouched",
                type(err).__name__,
                err,
            )
            return
        self._days = {k: dict(v) for k, v in days.items()}

    def days(self) -> list[str]:
        """Return every stored day, oldest first."""
        return sorted(self._days)

    def get_row(self, day: str) -> dict[str, Any] | None:
        """Return the stored row of ISO ``day``, or None."""
        row = self._days.get(day)
        return None if row is None else dict(row)

    def rows(self) -> list[dict[str, Any]]:
        """Return every stored row, oldest first."""
        return [dict(self._days[d]) for d in sorted(self._days)]

    def put_row(self, day: str, row: dict[str, Any]) -> bool:
        """Store ``row`` for ISO ``day``; return whether the store accepted it.

        A new day is stored whole. For a stored day only the fields that are
        still ``None`` (or absent) are filled from ``row``; a filled field is
        never overwritten. A read-only store, a day older than the retention and
        a row above the row cap (counted) are refused; so is a row that would
        push the document above the byte cap even at the minimum retention.
        """
        date.fromisoformat(day)
        if self._read_only:
            return False
        existing = self._days.get(day)
        if existing is None:
            if day < self._cutoff(day):
                return False
            merged = dict(row)
        else:
            merged = dict(existing)
            for name, value in row.items():
                if merged.get(name) is None and value is not None:
                    merged[name] = value
            if merged == existing:
                return True
        return self._commit(day, merged)

    def put_holds(self, day: str, holds: list[dict[str, Any]]) -> bool:
        """Replace the settled-holds list of ISO ``day`` (capped by the row module).

        A day without a row gets a stub with only ``date`` and ``holds``; the
        close-of-day row later fills its remaining ``None``/absent fields.
        """
        date.fromisoformat(day)
        if self._read_only:
            return False
        capped = normalise_holds(holds)
        existing = self._days.get(day)
        if existing is None:
            if day < self._cutoff(day):
                return False
            merged: dict[str, Any] = {"date": day, "schema": ROW_SCHEMA}
        else:
            merged = dict(existing)
        merged["holds"] = capped
        if merged == existing:
            return True
        return self._commit(day, merged)

    def add_gap_count(self, day: str, kind: str, reason: str) -> bool:
        """Count one dispatch gap record of ``kind``/``reason`` on ISO ``day``.

        The count is the true number per local day (the coordinator's record list
        is capped). A day without a row gets a stub with ``date``, ``schema`` and
        ``gap_counts``; the close-of-day row only fills ``None`` fields, so the
        counts are never overwritten. At most ``MAX_GAP_REASONS_PER_KIND``
        distinct reasons (and kinds) are kept, the overflow counts under ``other``.
        """
        date.fromisoformat(day)
        if self._read_only:
            return False
        existing = self._days.get(day)
        if existing is None:
            if day < self._cutoff(day):
                return False
            merged: dict[str, Any] = {"date": day, "schema": ROW_SCHEMA}
        else:
            merged = dict(existing)
        counts = {
            k: dict(v)
            for k, v in (merged.get("gap_counts") or {}).items()
            if isinstance(v, dict)
        }
        kind = str(kind)[:MAX_GAP_KEY_CHARS]
        reason = str(reason)[:MAX_GAP_KEY_CHARS]
        if kind not in counts and len(counts) >= MAX_GAP_REASONS_PER_KIND:
            kind = GAP_OVERFLOW
        reasons = counts.setdefault(kind, {})
        if reason not in reasons and len(reasons) >= MAX_GAP_REASONS_PER_KIND:
            reason = GAP_OVERFLOW
        reasons[reason] = int(reasons.get(reason, 0)) + 1
        merged["gap_counts"] = counts
        return self._commit(day, merged)

    def add_minutes_below_reserve(self, day: str, minutes: float) -> bool:
        """Add ``minutes`` (>= 0) below the write floor to ISO ``day``'s total.

        ``0`` still creates the total, so a day with a SoC read that never fell
        below the floor reads 0 and not "no source". A day without a row gets a
        stub with ``date``, ``schema`` and ``minutes_below_reserve``; the
        close-of-day row only fills ``None`` fields, so the total is kept.
        """
        date.fromisoformat(day)
        if self._read_only:
            return False
        existing = self._days.get(day)
        if existing is None:
            if day < self._cutoff(day):
                return False
            merged: dict[str, Any] = {"date": day, "schema": ROW_SCHEMA}
        else:
            merged = dict(existing)
        previous = merged.get("minutes_below_reserve")
        base = float(previous) if isinstance(previous, (int, float)) else 0.0
        merged["minutes_below_reserve"] = round(base + max(0.0, float(minutes)), 2)
        if merged == existing:
            return True
        return self._commit(day, merged)

    def _commit(self, day: str, merged: dict[str, Any]) -> bool:
        if _size(merged) > DECISION_DAY_MAX_ROW_BYTES:
            self._refused += 1
            return False
        previous = dict(self._days)
        self._days[day] = merged
        self._prune()
        if _size(self._data()) > DECISION_DAY_MAX_BYTES:
            self._days = previous
            self._refused += 1
            return False
        self._dirty = True
        self.schedule_save()
        return True

    def _cutoff(self, candidate: str | None = None) -> str:
        newest = max([*self._days, *([candidate] if candidate else [])], default=None)
        if newest is None:
            return ""
        return (
            date.fromisoformat(newest) - timedelta(days=DECISION_DAY_RETENTION_DAYS - 1)
        ).isoformat()

    def _prune(self) -> None:
        cutoff = self._cutoff()
        for day in [d for d in self._days if d < cutoff]:
            del self._days[day]
        while (
            len(self._days) > DECISION_DAY_MIN_RETENTION_DAYS
            and _size(self._data()) > DECISION_DAY_MAX_BYTES
        ):
            del self._days[min(self._days)]

    def schedule_save(self) -> None:
        """Schedule a delayed save when something changed."""
        if self._dirty and not self._read_only:
            self._store.async_delay_save(self._data, DECISION_DAY_SAVE_DELAY)

    def _data(self) -> dict[str, Any]:
        return {"days": self._days}

    async def async_flush(self) -> None:
        """Write pending rows immediately (stop and unload)."""
        if self._dirty and not self._read_only:
            await self._store.async_save(self._data())
            self._dirty = False

    async def async_remove(self) -> None:
        """Delete the stored document of this entry."""
        self._days = {}
        self._dirty = False
        await self._store.async_remove()
