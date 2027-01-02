"""Lifetime write counter of the backup reserve register.

One ``.storage`` document per entry, ``{"total": int, "days": {day: count}}``:
every successful backup-reserve write counted here (flash wear, since ``since``;
seeded once from the ledger total when no document existed), plus the per-day counts of
the last ``RESERVE_WRITE_LIFETIME_KEEP_DAYS`` days. Diagnostics and a WARNING
only: nothing here reads back into a plan or write path, and counting never
writes to the inverter (storage only, delayed save). A document that cannot be
read loads empty.

30-day average: the sum of the counts of the 30 days ending today (today
included), divided by 30. A day without a record counts as 0, days older than
the window are ignored.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import (
    RESERVE_WRITE_LIFETIME_KEEP_DAYS,
    RESERVE_WRITE_LIFETIME_MAX_AVERAGE,
    RESERVE_WRITE_LIFETIME_MAX_TOTAL,
    RESERVE_WRITE_LIFETIME_SAVE_DELAY,
    RESERVE_WRITE_LIFETIME_STORAGE_KEY,
    RESERVE_WRITE_LIFETIME_STORAGE_VERSION,
)

_LOGGER = logging.getLogger(__name__)


def average_30d(days: dict[str, int], today: str) -> float:
    """Writes per day over the 30 days ending ``today``; gap days count as 0."""
    try:
        end = date.fromisoformat(today)
    except ValueError:
        return 0.0
    first = end - timedelta(days=RESERVE_WRITE_LIFETIME_KEEP_DAYS - 1)
    total = 0
    for key, count in days.items():
        try:
            day = date.fromisoformat(key)
        except ValueError:
            continue
        if first <= day <= end:
            total += count
    return total / RESERVE_WRITE_LIFETIME_KEEP_DAYS


def lifetime_warning(total: int, average: float) -> bool:
    """True when the total exceeds 6000 or the 30-day average exceeds 20."""
    return (
        total > RESERVE_WRITE_LIFETIME_MAX_TOTAL
        or average > RESERVE_WRITE_LIFETIME_MAX_AVERAGE
    )


def _prune(days: dict[str, int]) -> dict[str, int]:
    keep = sorted(days)[-RESERVE_WRITE_LIFETIME_KEEP_DAYS:]
    return {k: days[k] for k in keep}


class ReserveWriteLifetimeStore:
    """Lifetime and per-day write counts of one config entry."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass,
            RESERVE_WRITE_LIFETIME_STORAGE_VERSION,
            RESERVE_WRITE_LIFETIME_STORAGE_KEY.format(entry_id=entry_id),
        )
        self.total: int = 0
        self.days: dict[str, int] = {}
        #: First day a write was counted here (ISO day) or None.
        self.since: str | None = None
        #: True only when a stored document (a dict) was loaded.
        self.had_document: bool = False
        self._warned = False

    async def async_load(self) -> None:
        """Load the document; any problem leaves the store empty."""
        self.total = 0
        self.days = {}
        self.since = None
        self.had_document = False
        try:
            raw = await self._store.async_load()
            if isinstance(raw, dict):
                self.had_document = True
                total = raw.get("total")
                if isinstance(total, int) and not isinstance(total, bool):
                    self.total = max(total, 0)
                days = raw.get("days")
                if isinstance(days, dict):
                    for key, value in days.items():
                        if isinstance(value, int) and not isinstance(value, bool):
                            self.days[str(key)] = max(value, 0)
                    self.days = _prune(self.days)
                since = raw.get("since")
                if isinstance(since, str):
                    try:
                        self.since = date.fromisoformat(since).isoformat()
                    except ValueError:
                        self.since = None
                if self.since is None and self.days:
                    self.since = min(self.days)
        except Exception as err:  # diagnostics only: never block setup
            self.total = 0
            self.days = {}
            self.since = None
            self.had_document = False
            _LOGGER.warning(
                "Reserve write lifetime store could not be read (%s); starting empty",
                type(err).__name__,
            )

    def average_30d(self, today: str) -> float:
        return average_30d(self.days, today)

    def warning(self, today: str) -> bool:
        return lifetime_warning(self.total, self.average_30d(today))

    def record_write(self, today: str) -> None:
        """Count one successful write and log one WARNING per crossing."""
        self.total += 1
        if self.since is None:
            self.since = today
        self.days[today] = self.days.get(today, 0) + 1
        self.days = _prune(self.days)
        self.schedule_save()
        average = self.average_30d(today)
        if lifetime_warning(self.total, average):
            if not self._warned:
                self._warned = True
                _LOGGER.warning(
                    "Backup reserve register flash wear: %d lifetime writes "
                    "(limit %d), %.2f writes per day over 30 days (limit %d)",
                    self.total,
                    RESERVE_WRITE_LIFETIME_MAX_TOTAL,
                    average,
                    RESERVE_WRITE_LIFETIME_MAX_AVERAGE,
                )
        else:
            self._warned = False

    def _data(self) -> dict[str, Any]:
        self.days = _prune(self.days)
        data: dict[str, Any] = {"total": self.total, "days": dict(self.days)}
        if self.since is not None:
            data["since"] = self.since
        return data

    def seed(self, ledger_total: int, today: str) -> bool:
        """One-time seed from the ledger total when no document was stored."""
        if self.had_document:
            return False
        if ledger_total > 0:
            self.total = ledger_total
        self.since = today
        self.had_document = True
        self.schedule_save()
        return True

    def schedule_save(self) -> None:
        """Save soon (delayed, so a burst of writes is one disk write)."""
        self._store.async_delay_save(self._data, RESERVE_WRITE_LIFETIME_SAVE_DELAY)

    async def async_flush(self) -> None:
        """Write the current counts now (stop and unload)."""
        # ``async_save`` cancels the pending delayed write before writing.
        await self._store.async_save(self._data())

    async def async_remove(self) -> None:
        """Delete the stored file and drop the counts (entry removal)."""
        self.total = 0
        self.days = {}
        self.since = None
        await self._store.async_remove()
