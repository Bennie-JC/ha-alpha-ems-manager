"""Quarter-measurement store with one ``.storage`` partition per month.

Each month lives under its own key ``<domain>.<entry>.q.<YYYY-MM>`` and holds
``{"days": {day: record}}`` (the S1 layout of ``storage_layout``). Only months
that changed are rewritten, so a save never touches the whole history. A
partition that cannot be read loads empty and read-only: nothing is written to
it and the file on disk stays untouched. The store is not wired into the
integration yet; the old ``.learning`` store stays the live one.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import (
    DEFAULT_QUARTER_RETENTION_DAYS,
    QUARTER_STORAGE_KEY,
    QUARTER_STORAGE_VERSION,
    QUARTER_STORE_SAVE_DELAY,
)
from .storage_layout import month_of

_LOGGER = logging.getLogger(__name__)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _month_before(month: str) -> str:
    year, mon = int(month[:4]), int(month[5:7])
    return f"{year - 1:04d}-12" if mon == 1 else f"{year:04d}-{mon - 1:02d}"


class EmsQuarterStore:
    """Monthly partitions of per-day quarter measurements."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        retention_days: int = DEFAULT_QUARTER_RETENTION_DAYS,
        now: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._hass = hass
        self._entry_id = entry_id
        self._retention_days = max(1, int(retention_days))
        self._now = now
        self._stores: dict[str, Store[dict[str, Any]]] = {}
        self._months: dict[str, dict[str, Any]] = {}
        self._dirty: set[str] = set()
        self._read_only: set[str] = set()

    @property
    def read_only(self) -> bool:
        """Whether any partition failed to load and is write-protected."""
        return bool(self._read_only)

    def read_only_months(self) -> list[str]:
        """Return the write-protected months, oldest first."""
        return sorted(self._read_only)

    def _store(self, month: str) -> Store[dict[str, Any]]:
        store = self._stores.get(month)
        if store is None:
            store = Store(
                self._hass,
                QUARTER_STORAGE_VERSION,
                QUARTER_STORAGE_KEY.format(entry_id=self._entry_id, month=month),
                atomic_writes=True,
            )
            self._stores[month] = store
        return store

    def _cutoff(self) -> str:
        return (self._now().date() - timedelta(days=self._retention_days)).isoformat()

    def _window_months(self) -> list[str]:
        """Return the months that can hold a retained day, oldest first."""
        current = month_of(self._now().date().isoformat())
        first = month_of(self._cutoff())
        months = [current]
        while months[-1] > first:
            months.append(_month_before(months[-1]))
        return sorted(months)

    async def async_load(self) -> None:
        """Load every partition inside the retention window."""
        self._months = {}
        self._dirty = set()
        self._read_only = set()
        for month in self._window_months():
            try:
                raw = await self._store(month).async_load()
                if raw is None:
                    continue
                days = raw["days"]
                if not isinstance(days, dict) or any(
                    not isinstance(k, str)
                    or month_of(k) != month
                    or not isinstance(v, dict)
                    for k, v in days.items()
                ):
                    raise ValueError("malformed partition")
            except Exception as err:
                self._read_only.add(month)
                self._months[month] = {"days": {}}
                _LOGGER.warning(
                    "Quarter partition %s could not be read (%s: %s); starting "
                    "empty and leaving the stored file untouched",
                    month,
                    type(err).__name__,
                    err,
                )
                continue
            self._months[month] = {"days": dict(days)}

    def months(self) -> list[str]:
        """Return the loaded months, oldest first."""
        return sorted(self._months)

    def get_month(self, month: str) -> dict[str, Any] | None:
        """Return the partition document of ``month``, or None."""
        return self._months.get(month)

    def get_day(self, day: str) -> dict[str, Any] | None:
        """Return the stored record of ISO ``day``, or None."""
        part = self._months.get(month_of(day))
        return None if part is None else part["days"].get(day)

    def days(self) -> list[str]:
        """Return every stored day, oldest first."""
        return sorted(d for part in self._months.values() for d in part["days"])

    def put_day(self, day: str, record: dict[str, Any]) -> bool:
        """Store ``record`` for ISO ``day``; return whether it was kept.

        Only that month becomes dirty. Days older than the retention are
        refused, and a read-only month is never changed.
        """
        date.fromisoformat(day)
        month = month_of(day)
        if day < self._cutoff() or month in self._read_only:
            return False
        part = self._months.setdefault(month, {"days": {}})
        if part["days"].get(day) == record:
            return True
        part["days"][day] = record
        self._dirty.add(month)
        self._prune()
        self.schedule_save()
        return True

    def _prune(self) -> None:
        """Drop raw days older than the retention (marks a touched month dirty)."""
        cutoff = self._cutoff()
        for month, part in self._months.items():
            old = [d for d in part["days"] if d < cutoff]
            if old and month not in self._read_only:
                for day in old:
                    del part["days"][day]
                self._dirty.add(month)

    def schedule_save(self) -> None:
        """Schedule delayed saves for the dirty months only."""
        for month in sorted(self._dirty - self._read_only):
            self._store(month).async_delay_save(
                lambda m=month: self._months[m], QUARTER_STORE_SAVE_DELAY
            )

    async def async_flush(self) -> None:
        """Write the dirty months immediately (used on unload)."""
        for month in sorted(self._dirty - self._read_only):
            if self._months[month]["days"]:
                await self._store(month).async_save(self._months[month])
            self._dirty.discard(month)

    async def async_prune(self) -> None:
        """Prune old days and delete partitions that became empty."""
        self._prune()
        for month in sorted(self._months):
            if month in self._read_only or self._months[month]["days"]:
                continue
            del self._months[month]
            self._dirty.discard(month)
            await self._store(month).async_remove()
        await self.async_flush()

    async def async_remove(self) -> None:
        """Delete every partition (loaded or inside the window) of this entry."""
        months = set(self._months) | set(self._window_months())
        self._months = {}
        self._dirty = set()
        for month in sorted(months):
            await self._store(month).async_remove()
