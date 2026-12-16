"""Persistent store for published day-ahead price days.

One ``.storage`` document holds the prices per market day (UTC quarter start
-> EUR/kWh) with source, ``fetched_at``, status and quarter count, so a restart
needs no new API calls. A failing load (corrupt JSON, a newer unknown version,
a malformed document) logs one warning, starts empty and puts the store in
read-only mode for this run: no save is attempted and the file on disk stays
untouched.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import (
    DEFAULT_PRICE_RETENTION_DAYS,
    PRICE_STORAGE_KEY,
    PRICE_STORAGE_VERSION,
    PRICE_STORE_MIN_KEEP_DAYS,
    PRICE_STORE_SAVE_DELAY,
)
from .ems.prices.quarters import market_day_of
from .ems.prices.types import PriceDay

_LOGGER = logging.getLogger(__name__)

#: Source label of days persisted from realized or external-sensor prices.
PRICE_DAY_SOURCE_EXTERNAL = "external"


class StoredPriceDay:
    """A stored price day with its fetch time."""

    __slots__ = ("day", "fetched_at")

    def __init__(self, day: PriceDay, fetched_at: datetime) -> None:
        self.day = day
        self.fetched_at = fetched_at


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _day_to_dict(item: StoredPriceDay) -> dict[str, Any]:
    day = item.day
    return {
        "source": day.source,
        "fetched_at": item.fetched_at.isoformat(),
        "complete": day.complete,
        "reason": day.reason,
        "resolution": day.resolution,
        "quarter_count": len(day.prices),
        "prices": {start.isoformat(): price for start, price in day.prices},
    }


def _day_from_dict(key: str, raw: dict[str, Any]) -> StoredPriceDay:
    prices = tuple(
        sorted(
            (datetime.fromisoformat(start), float(price))
            for start, price in raw["prices"].items()
        )
    )
    if any(start.tzinfo is None for start, _ in prices):
        raise ValueError("naive quarter start")
    fetched_at = datetime.fromisoformat(raw["fetched_at"])
    if fetched_at.tzinfo is None:
        raise ValueError("naive fetched_at")
    if int(raw["quarter_count"]) != len(prices):
        raise ValueError("quarter_count mismatch")
    reason = raw.get("reason")
    day = PriceDay(
        day=date.fromisoformat(key),
        source=str(raw["source"]),
        prices=prices,
        complete=bool(raw["complete"]),
        reason=None if reason is None else str(reason),
        resolution=str(raw.get("resolution") or "quarter"),
    )
    return StoredPriceDay(day, fetched_at)


class PriceStore:
    """Load, update, prune, save and remove the price days of one entry."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        retention_days: int = DEFAULT_PRICE_RETENTION_DAYS,
        *,
        now: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass,
            PRICE_STORAGE_VERSION,
            PRICE_STORAGE_KEY.format(entry_id=entry_id),
        )
        self._retention_days = max(0, int(retention_days))
        self._now = now
        self._days: dict[date, StoredPriceDay] = {}
        self._read_only = False
        self._listeners: list[Callable[[], None]] = []

    @property
    def retention_days(self) -> int:
        """Days of history kept; 0 means unlimited."""
        return self._retention_days

    @property
    def read_only(self) -> bool:
        """Whether a failed load disabled writes for this run."""
        return self._read_only

    async def async_load(self) -> None:
        """Load the stored days; start empty and read-only when unreadable."""
        self._days = {}
        try:
            raw = await self._store.async_load()
            if raw is None:
                return
            days = {
                date.fromisoformat(key): _day_from_dict(key, value)
                for key, value in raw["days"].items()
            }
        except Exception as err:
            self._read_only = True
            self._days = {}
            _LOGGER.warning(
                "Price store could not be read (%s: %s); starting empty and "
                "leaving the stored file untouched",
                type(err).__name__,
                err,
            )
            return
        self._days = days

    def put_day(self, day: PriceDay, fetched_at: datetime) -> bool:
        """Store ``day``; return whether it was kept.

        An incomplete day never replaces a complete one. Prunes old days and
        schedules a delayed save.
        """
        current = self._days.get(day.day)
        if current is not None and current.day.complete and not day.complete:
            return False
        changed = (
            current is None
            or current.day.prices != day.prices
            or current.day.complete != day.complete
        )
        self._days[day.day] = StoredPriceDay(day, fetched_at)
        self._prune()
        self.schedule_save()
        if changed:
            for listener in list(self._listeners):
                try:
                    listener()
                except Exception:  # a listener must never break the store
                    _LOGGER.debug("price store listener failed", exc_info=True)
        return True

    def add_change_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call ``listener`` when a day is added or its prices change."""
        self._listeners.append(listener)

        def _remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return _remove

    def get_day(self, day: date) -> PriceDay | None:
        """Return the stored day, or None."""
        item = self._days.get(day)
        return None if item is None else item.day

    def fetched_at(self, day: date) -> datetime | None:
        """Return when the stored day was fetched, or None."""
        item = self._days.get(day)
        return None if item is None else item.fetched_at

    def missing_days(self, window: Iterable[date]) -> list[date]:
        """Return the days of ``window`` without a complete stored day."""
        return [
            d
            for d in window
            if (item := self._days.get(d)) is None or not item.day.complete
        ]

    def days(self) -> list[date]:
        """Return the stored days, oldest first."""
        return sorted(self._days)

    def schedule_save(self) -> None:
        """Schedule a delayed save (no-op in read-only mode)."""
        if self._read_only:
            return
        self._store.async_delay_save(self._data_to_save, PRICE_STORE_SAVE_DELAY)

    async def async_flush(self) -> None:
        """Write the document immediately (used on unload)."""
        if self._read_only:
            return
        await self._store.async_save(self._data_to_save())

    async def async_remove(self) -> None:
        """Delete the stored file and drop the days."""
        self._days = {}
        await self._store.async_remove()

    def _prune(self) -> None:
        if self._retention_days == 0:
            return
        keep = max(self._retention_days, PRICE_STORE_MIN_KEEP_DAYS)
        cutoff = market_day_of(self._now()) - timedelta(days=keep)
        for old in [d for d in self._days if d < cutoff]:
            del self._days[old]

    def _data_to_save(self) -> dict[str, Any]:
        return {
            "days": {
                d.isoformat(): _day_to_dict(self._days[d]) for d in sorted(self._days)
            }
        }
