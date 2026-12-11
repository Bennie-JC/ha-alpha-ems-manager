"""Coarse multi-day PV extension (day +2 and +3) from daily totals (pure Python).

The quarter-hour shape is a generic half-sine between ``SUNRISE_H`` and
``SUNSET_H`` local time: no site data, no season. The P10/P90 factors are
placeholders, not measured errors. Consumers must not treat the bands as
calibrated; ``CoarseForecastSeries.coarse`` says so.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo

from .types import STEP_MINUTES, ForecastSeries

SUNRISE_H = 7.0
SUNSET_H = 19.0
# (P10, P90) factor on P50 for day +2 and day +3.
DEFAULT_SPREAD: tuple[tuple[float, float], ...] = ((0.70, 1.30), (0.60, 1.40))
MAX_DAYS = 2


@dataclass(frozen=True)
class CoarseForecastSeries:
    """A ``ForecastSeries`` whose shape is generic and whose band is a placeholder."""

    series: ForecastSeries
    days: int
    coarse: bool = True


def _local_midnight(tz: tzinfo, day: date) -> datetime:
    return datetime.combine(day, time(0), tzinfo=tz).astimezone(UTC)


def extend_days(
    tz: tzinfo,
    issued_at: datetime,
    first_day: date,
    days: int,
    daily_kwh: Sequence[float],
    spread: Sequence[tuple[float, float]] = DEFAULT_SPREAD,
) -> CoarseForecastSeries:
    """Spread daily PV totals (kWh) over quarters with a widening P10/P90 band."""
    if issued_at.tzinfo is None or issued_at.tzinfo.utcoffset(issued_at) is None:
        raise ValueError("issued_at must be timezone-aware")
    if tz is None:
        raise ValueError("tz is required")
    if not 1 <= days <= MAX_DAYS:
        raise ValueError(f"days must be between 1 and {MAX_DAYS}")
    if len(daily_kwh) != days:
        raise ValueError("daily_kwh must have one total per day")
    if len(spread) < days:
        raise ValueError("spread must have one entry per day")
    for total in daily_kwh:
        if not math.isfinite(total) or total < 0:
            raise ValueError("daily totals must be finite and non-negative")
    for lo, hi in spread[:days]:
        if not (math.isfinite(lo) and math.isfinite(hi)) or lo < 0:
            raise ValueError("spread factors must be finite and non-negative")
        if lo > 1 or hi < 1:
            raise ValueError("spread needs p10 factor <= 1 and p90 factor >= 1")

    step = timedelta(minutes=STEP_MINUTES)
    p10: list[float] = []
    p50: list[float] = []
    p90: list[float] = []
    start = _local_midnight(tz, first_day)
    for d in range(days):
        day_start = _local_midnight(tz, first_day + timedelta(days=d))
        day_end = _local_midnight(tz, first_day + timedelta(days=d + 1))
        count = round((day_end - day_start) / step)
        weights = []
        for k in range(count):
            mid = (day_start + k * step + step / 2).astimezone(tz)
            h = mid.hour + mid.minute / 60 + mid.second / 3600
            if SUNRISE_H <= h < SUNSET_H:
                weights.append(
                    math.sin(math.pi * (h - SUNRISE_H) / (SUNSET_H - SUNRISE_H))
                )
            else:
                weights.append(0.0)
        norm = sum(weights)
        lo, hi = spread[d]
        for w in weights:
            x = daily_kwh[d] * w / norm if norm > 0 else 0.0
            p10.append(x * lo)
            p50.append(x)
            p90.append(x * hi)

    series = ForecastSeries(
        issued_at=issued_at,
        start=start,
        step_minutes=STEP_MINUTES,
        p10=tuple(p10),
        p50=tuple(p50),
        p90=tuple(p90),
    )
    return CoarseForecastSeries(series=series, days=days)
