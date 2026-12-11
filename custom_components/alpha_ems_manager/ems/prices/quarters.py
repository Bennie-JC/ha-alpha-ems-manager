"""Quarter-hour time model for the NL market day (92/96/100 quarters).

A market day is a Europe/Amsterdam calendar date. Its quarters are keyed by
their absolute UTC start, so the spring-forward day has 92 quarters, an
ordinary day 96 and the fall-back day 100 (both repeated hours 02:00-03:00).

The logic mirrors ``storage.utc_midnight`` and ``storage.expected_quarters_for``
(``storage.py`` is Home Assistant coupled, so it is copied rather than
imported). Everything is computed in UTC: both day boundaries are converted to
UTC before subtracting, because CPython does naive wall-clock arithmetic
between two aware datetimes that share one tzinfo object, which would report a
flat 96 quarters on every day.

This module imports nothing from Home Assistant.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, tzinfo
from zoneinfo import ZoneInfo

MARKET_TZ = ZoneInfo("Europe/Amsterdam")
QUARTER_SECONDS = 900
_QUARTER = timedelta(seconds=QUARTER_SECONDS)


def _utc_midnight(day: date, tz: tzinfo) -> datetime:
    """Return the UTC instant at which the local civil day ``day`` begins."""
    return datetime(day.year, day.month, day.day, tzinfo=tz).astimezone(UTC)


def _require_aware(instant_utc: datetime) -> None:
    if instant_utc.tzinfo is None or instant_utc.utcoffset() is None:
        raise ValueError("instant must be timezone-aware")


def market_day_quarters(day: date, tz: tzinfo = MARKET_TZ) -> tuple[datetime, ...]:
    """Return the ordered UTC quarter starts of the market day ``day``."""
    start = _utc_midnight(day, tz)
    end = _utc_midnight(day + timedelta(days=1), tz)
    count = round((end - start).total_seconds() / QUARTER_SECONDS)
    return tuple(start + _QUARTER * i for i in range(count))


def quarters_in_day(day: date, tz: tzinfo = MARKET_TZ) -> int:
    """Return how many quarters the market day ``day`` contains (92/96/100)."""
    return len(market_day_quarters(day, tz))


def market_day_of(instant_utc: datetime, tz: tzinfo = MARKET_TZ) -> date:
    """Return the market day that contains the instant."""
    _require_aware(instant_utc)
    return instant_utc.astimezone(tz).date()


def quarter_index(instant_utc: datetime, tz: tzinfo = MARKET_TZ) -> int:
    """Return the 0-based index of the instant's quarter within its market day.

    Instants inside a quarter map to that quarter. The index counts real
    quarters from local midnight, so it runs 0..91, 0..95 or 0..99.
    """
    _require_aware(instant_utc)
    day = market_day_of(instant_utc, tz)
    elapsed = (instant_utc.astimezone(UTC) - _utc_midnight(day, tz)).total_seconds()
    return int(elapsed // QUARTER_SECONDS)
