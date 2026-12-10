"""Pure resampling of hourly weather points to quarter-hour steps.

Temperature, humidity and cloud are interpolated linearly between two
neighbouring points; precipitation of a point is split equally over the four
quarters that start at its time. All arithmetic runs on UTC timestamps, so
DST days (92 or 100 local quarters) need no local-time handling. Nothing is
extrapolated and no value is zero-filled: unknown stays ``None``. No I/O, no
clock access.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from .weather import QuarterWeather, WeatherPoint

QUARTER = timedelta(minutes=15)
MAX_INTERPOLATION_GAP_H = 2.0
_QUARTERS_PER_HOUR = 4


def _lerp(a: float | None, b: float | None, frac: float) -> float | None:
    if a is None or b is None:
        return None
    return a + (b - a) * frac


def hourly_to_quarters(
    points: Sequence[WeatherPoint], start: datetime, steps: int
) -> tuple[QuarterWeather, ...]:
    """Return ``steps`` quarter values at ``start + 15 min * i``.

    Times are returned in UTC (absolute steps, DST-safe). ``start`` must be
    timezone-aware (a quarter boundary). A quarter is
    interpolated only between two neighbouring points at most
    ``MAX_INTERPOLATION_GAP_H`` hours apart; before the first point, after
    the last point or inside a larger gap its fields are ``None``. A field
    that is ``None`` on either neighbour is ``None`` for that field only.
    """
    if start.tzinfo is None or start.utcoffset() is None:
        raise ValueError("start must be timezone-aware")
    ordered = sorted(points, key=lambda p: p.time)
    stamps = [p.time.timestamp() for p in ordered]
    start_utc = start.astimezone(UTC)
    start_ts = start_utc.timestamp()
    step_s = QUARTER.total_seconds()
    max_gap_s = MAX_INTERPOLATION_GAP_H * 3600.0
    hour_s = 3600.0

    result: list[QuarterWeather] = []
    for i in range(max(steps, 0)):
        when = start_utc + QUARTER * i
        ts = start_ts + step_s * i
        idx = bisect_right(stamps, ts) - 1  # last point with time <= ts

        temperature = humidity = cloud = None
        if idx >= 0:
            left = ordered[idx]
            if stamps[idx] == ts:
                temperature = left.temperature_c
                humidity = left.humidity_pct
                cloud = left.cloud_pct
            elif idx + 1 < len(ordered) and stamps[idx + 1] - stamps[idx] <= max_gap_s:
                right = ordered[idx + 1]
                frac = (ts - stamps[idx]) / (stamps[idx + 1] - stamps[idx])
                temperature = _lerp(left.temperature_c, right.temperature_c, frac)
                humidity = _lerp(left.humidity_pct, right.humidity_pct, frac)
                cloud = _lerp(left.cloud_pct, right.cloud_pct, frac)

        precip = None
        if idx >= 0 and ts - stamps[idx] < hour_s:
            hourly = ordered[idx].precip_mm
            precip = None if hourly is None else hourly / _QUARTERS_PER_HOUR

        result.append(QuarterWeather(when, temperature, humidity, cloud, precip))
    return tuple(result)
