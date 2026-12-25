"""Learned hot-water draw profile per quarter of the day (pure).

The stored boiler role series is electric kWh per quarter. Electricity lags the
draw (the tank is heated after the use), so the profile is smoothed over about
three hours and used as a proxy for when the water is drawn. The shape is then
scaled so that one day sums to the learned daily draw. Below ``MIN_PROFILE_DAYS``
complete days, or without a usable daily draw, the draw stays flat.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import date
from typing import Any

SLOTS = 96
MIN_PROFILE_DAYS = 7
#: Share of a day's quarters that must hold a reading for the day to count.
MIN_DAY_COVERAGE = 0.9
#: Circular moving-average width in quarters (3 h).
SMOOTH_QUARTERS = 12
SOURCE_LEARNED = "learned"
SOURCE_FLAT = "flat"


@dataclass(frozen=True)
class BoilerDrawProfile:
    """``draw`` holds ``SLOTS`` values (thermal kWh per quarter, local clock)."""

    source: str
    draw: tuple[float, ...]
    days_used: int


def _flat(daily_draw: float, days_used: int = 0) -> BoilerDrawProfile:
    return BoilerDrawProfile(SOURCE_FLAT, (daily_draw / SLOTS,) * SLOTS, days_used)


def _slot_means(days: Iterable[Any], role: str) -> tuple[list[float], int]:
    """Mean kWh per local slot over the complete days, and their count."""
    sums = [0.0] * SLOTS
    counts = [0] * SLOTS
    used = 0
    for record in days:
        series = (getattr(record, "role_kwh", None) or {}).get(role)
        count = int(getattr(record, "interval_count", 0) or 0)
        if not series or count <= 0:
            continue
        values = [
            (index, series[index])
            for index in range(min(count, len(series)))
            if isinstance(series[index], (int, float))
            and not isinstance(series[index], bool)
            and series[index] >= 0
        ]
        if len(values) < MIN_DAY_COVERAGE * count:
            continue
        used += 1
        for index, value in values:
            slot = record.local_slot(index)
            sums[slot] += float(value)
            counts[slot] += 1
    return [s / c if c else 0.0 for s, c in zip(sums, counts, strict=True)], used


def build_draw_profile(
    days: Iterable[Any],
    daily_draw: float,
    skip_days: Collection[date] = (),
    role: str = "boiler",
    min_days: int = MIN_PROFILE_DAYS,
) -> BoilerDrawProfile:
    """Profile summing to ``daily_draw``; flat when the history is too thin.

    ``skip_days`` (legionella window dates) are left out. ``daily_draw`` is the
    learned daily thermal draw; zero or negative gives a flat zero draw.
    """
    if not daily_draw > 0:
        return _flat(0.0)
    kept = [r for r in days if getattr(r, "day", None) not in skip_days]
    means, used = _slot_means(kept, role)
    if used < min_days:
        return _flat(daily_draw, used)
    half = SMOOTH_QUARTERS // 2
    smooth = [
        sum(means[(s + k) % SLOTS] for k in range(-half, half)) / SMOOTH_QUARTERS
        for s in range(SLOTS)
    ]
    total = sum(smooth)
    if not total > 0:
        return _flat(daily_draw, used)
    return BoilerDrawProfile(
        SOURCE_LEARNED, tuple(daily_draw * v / total for v in smooth), used
    )
