"""One-off startup backfill of past price days from recorder statistics.

Read only: the hourly mean statistics of the Frank current-price sensor are
read through the recorder's executor and stored through ``PriceStore.put_day``
(source ``backfill_recorder``, resolution ``hour``). Nothing is written to Home
Assistant or a device. The run is bounded (``BACKFILL_MAX_DAYS_PER_RUN`` days,
``BACKFILL_MAX_ATTEMPTS`` reads) and a complete stored day is never replaced.

The Frank current-price sensor is the consumer price the cross-check compares
with the all-in import price, so it is not a market price. Storing its means as
market prices would add markup, energy tax and VAT twice. The coordinator
therefore withholds that sensor (``REASON_SUPPLIER_SERIES_NOT_MARKET``) until a
market-priced source is available.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant

from .const import (
    BACKFILL_MAX_ATTEMPTS,
    BACKFILL_MAX_DAYS_PER_RUN,
    BACKFILL_RETRY_DELAY_S,
)
from .ems.prices.quarters import market_day_of, market_day_quarters
from .ems.prices.types import PriceDay
from .ems_price_store import PriceStore
from .year_stats import read_hourly_statistics

_LOGGER = logging.getLogger(__name__)

PRICE_DAY_SOURCE_BACKFILL = "backfill_recorder"
REASON_NO_HISTORY = "source_has_no_history"
REASON_SUPPLIER_SERIES_NOT_MARKET = "supplier_series_not_market"
REASON_NO_RECORDER = "recorder_unavailable"
REASON_READ_FAILED = "read_failed"
REASON_STORE_READ_ONLY = "store_read_only"
REASON_NOTHING_MISSING = "nothing_missing"


def _utc_now() -> datetime:
    return datetime.now(UTC)


def missing_past_days(
    store: PriceStore, today: date, retention_days: int, limit: int
) -> list[date]:
    """Return the past days without a complete stored day, newest first."""
    span = max(0, retention_days) or limit
    window = [today - timedelta(days=n) for n in range(1, span + 1)]
    return store.missing_days(window)[:limit]


def _hour_means(rows: Any) -> dict[datetime, float]:
    means: dict[datetime, float] = {}
    for row in rows or ():
        start, mean = row.get("start"), row.get("mean")
        if start is None or mean is None:
            continue
        if not isinstance(start, datetime):
            start = datetime.fromtimestamp(float(start), UTC)
        means[start.astimezone(UTC)] = float(mean)
    return means


def build_backfill_day(day: date, means: dict[datetime, float]) -> PriceDay | None:
    """Spread hourly means over four equal quarters; None unless the day is full."""
    prices: list[tuple[datetime, float]] = []
    for quarter in market_day_quarters(day):
        hour = quarter.replace(minute=0, second=0, microsecond=0)
        if hour not in means:
            return None
        prices.append((quarter, means[hour]))
    return PriceDay(
        day=day,
        source=PRICE_DAY_SOURCE_BACKFILL,
        prices=tuple(prices),
        complete=True,
        resolution="hour",
    )


class PriceBackfill:
    """Fill missing past days once per start; keeps its outcome for diagnostics."""

    def __init__(
        self,
        hass: HomeAssistant,
        store: PriceStore,
        entity_id: Callable[[], str | None],
        *,
        blocked_reason: Callable[[], str | None] = lambda: None,
        now: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._hass = hass
        self._store = store
        self._entity_id = entity_id
        self._blocked_reason = blocked_reason
        self._now = now
        self.backfilled_days = 0
        self.last_run: datetime | None = None
        self.reason: str | None = None

    async def async_run(self) -> int:
        """Run the backfill; never raises. Returns the number of days added."""
        try:
            return await self._run()
        except asyncio.CancelledError:
            raise
        except Exception:
            _LOGGER.debug("Price backfill failed", exc_info=True)
            self.reason = REASON_READ_FAILED
            return 0
        finally:
            self.last_run = self._now()

    async def _run(self) -> int:
        store = self._store
        if store.read_only:
            self.reason = REASON_STORE_READ_ONLY
            return 0
        blocked = self._blocked_reason()
        if blocked:
            self.reason = blocked
            return 0
        entity = self._entity_id()
        if not entity:
            self.reason = REASON_NO_HISTORY
            return 0
        today = market_day_of(self._now())
        days = missing_past_days(
            store, today, store.retention_days, BACKFILL_MAX_DAYS_PER_RUN
        )
        if not days:
            self.reason = REASON_NOTHING_MISSING
            return 0
        if "recorder" not in self._hass.config.components:
            self.reason = REASON_NO_RECORDER
            return 0
        start = market_day_quarters(min(days))[0]
        end = market_day_quarters(max(days))[-1] + timedelta(minutes=15)
        means = await self._read_with_retries(entity, start, end)
        if means is None:
            self.reason = REASON_READ_FAILED
            return 0
        if not means:
            self.reason = REASON_NO_HISTORY
            return 0
        added = 0
        for day in days:
            built = build_backfill_day(day, means)
            if built is None:
                _LOGGER.debug("Price backfill skipped %s: incomplete history", day)
                continue
            current = store.get_day(day)
            if current is not None and current.complete:
                continue
            if store.put_day(built, self._now()):
                added += 1
        self.backfilled_days += added
        self.reason = None if added else REASON_NO_HISTORY
        return added

    async def _read_with_retries(
        self, entity: str, start: datetime, end: datetime
    ) -> dict[datetime, float] | None:
        from homeassistant.components.recorder import get_instance

        for attempt in range(1, BACKFILL_MAX_ATTEMPTS + 1):
            try:
                rows = await get_instance(self._hass).async_add_executor_job(
                    read_hourly_statistics,
                    self._hass,
                    {entity},
                    start,
                    end,
                    {"mean"},
                )
                return _hour_means(rows.get(entity))
            except asyncio.CancelledError:
                raise
            except Exception:
                if attempt >= BACKFILL_MAX_ATTEMPTS:
                    _LOGGER.warning(
                        "Price backfill skipped: the recorder read failed %d times",
                        attempt,
                    )
                    return None
                await asyncio.sleep(BACKFILL_RETRY_DELAY_S)
        return None
