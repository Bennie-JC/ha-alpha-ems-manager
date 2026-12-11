"""Pure resampling of daily weather items to a quarter-hour profile.

Daily forecast items only carry a maximum (``temperature``) and a minimum
(``templow``). They are turned into a smooth day profile: the minimum is
placed at ``T_MIN_HOUR`` and the maximum at ``T_MAX_HOUR`` (local time) and
the temperature follows a half cosine between consecutive anchors, so the
series is continuous across midnight. Humidity, cloud and precipitation stay
``None``. No I/O, no clock access; the caller passes ``start``.

The profile constants are generic assumptions, not measured values; they are
module-level so later learning can replace them.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta, tzinfo

from .types import STEP_MINUTES
from .weather import QuarterWeather, WeatherPoint

T_MAX_HOUR = 15.0  # local hour of the daily maximum
T_MIN_HOUR = 5.5  # local hour of the daily minimum
# Assumption: used when an item has no ``templow``.
DEFAULT_DIURNAL_RANGE_K = 6.0
# A missing neighbour anchor is replaced by a flat extension of at most this long.
MAX_FLAT_EXTENSION = timedelta(hours=12)
# Anchors further apart than this are not interpolated (a day is missing).
MAX_INTERPOLATION_GAP = timedelta(hours=24)


def _anchor_time(day: date, hour: float, tz: tzinfo) -> datetime:
    minutes = round(hour * 60)
    naive = datetime.combine(day, time(minutes // 60, minutes % 60))
    return naive.replace(tzinfo=tz).astimezone(UTC)


def _anchors(
    points: Sequence[WeatherPoint], tz: tzinfo
) -> list[tuple[datetime, float]]:
    by_date: dict[date, WeatherPoint] = {}
    for point in points:
        by_date[point.time.astimezone(tz).date()] = point
    anchors: list[tuple[datetime, float]] = []
    for day, point in by_date.items():
        high = point.temperature_c
        low = (
            point.temperature_low_c
            if point.temperature_low_c is not None
            else high - DEFAULT_DIURNAL_RANGE_K
        )
        anchors.append((_anchor_time(day, T_MIN_HOUR, tz), low))
        anchors.append((_anchor_time(day, T_MAX_HOUR, tz), high))
    anchors.sort(key=lambda item: item[0])
    return anchors


def _value_at(when: datetime, anchors: list[tuple[datetime, float]]) -> float | None:
    previous: tuple[datetime, float] | None = None
    following: tuple[datetime, float] | None = None
    for anchor in anchors:
        if anchor[0] <= when:
            previous = anchor
        else:
            following = anchor
            break
    if previous is not None and following is not None:
        span = following[0] - previous[0]
        if span <= MAX_INTERPOLATION_GAP:
            frac = (when - previous[0]) / span
            return (
                previous[1]
                + (following[1] - previous[1]) * (1.0 - math.cos(math.pi * frac)) / 2.0
            )
    candidates = [
        (abs(when - anchor[0]), anchor[1])
        for anchor in (previous, following)
        if anchor is not None
    ]
    if not candidates:
        return None
    distance, value = min(candidates, key=lambda item: item[0])
    return value if distance <= MAX_FLAT_EXTENSION else None


def daily_to_quarters(
    points: Sequence[WeatherPoint], start: datetime, steps: int, tz: tzinfo
) -> tuple[QuarterWeather, ...]:
    """Resample daily items to ``steps`` quarters from the UTC ``start``."""
    anchors = _anchors(points, tz)
    step = timedelta(minutes=STEP_MINUTES)
    result: list[QuarterWeather] = []
    for index in range(max(steps, 0)):
        when = start + step * index
        result.append(
            QuarterWeather(
                time=when,
                temperature_c=_value_at(when, anchors),
                humidity_pct=None,
                cloud_pct=None,
                precip_mm=None,
            )
        )
    return tuple(result)
