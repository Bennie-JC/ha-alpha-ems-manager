"""Learned hot-water draw profile per quarter of the day (pure).

The stored boiler role series is electric kWh per quarter. Electricity lags the
draw (the tank is heated after the use), so the profile is smoothed over about
three hours and used as a proxy for when the water is drawn. The shape is then
scaled so that one day sums to the learned daily draw. Below ``MIN_PROFILE_DAYS``
complete days, or without a usable daily draw, the draw stays flat.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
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
#: Complete days of one day type (workday or weekend) needed for its own profile.
MIN_DAY_TYPE_DAYS = 10
DAY_TYPE_WORKDAY = "workday"
DAY_TYPE_WEEKEND = "weekend"
DAY_TYPE_POOLED = "pooled"


def day_type_of(day: date) -> str:
    """``weekend`` for Saturday and Sunday, else ``workday``."""
    return DAY_TYPE_WEEKEND if day.weekday() >= 5 else DAY_TYPE_WORKDAY


@dataclass(frozen=True)
class BoilerDrawProfile:
    """``draw`` holds ``SLOTS`` values (thermal kWh per quarter, local clock)."""

    source: str
    draw: tuple[float, ...]
    days_used: int
    day_type: str = DAY_TYPE_POOLED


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
    plan_day: date | None = None,
    min_type_days: int = MIN_DAY_TYPE_DAYS,
) -> BoilerDrawProfile:
    """Profile summing to ``daily_draw``; flat when the history is too thin.

    ``skip_days`` (legionella window dates) are left out. ``daily_draw`` is the
    learned daily thermal draw; zero or negative gives a flat zero draw.
    With ``plan_day`` the profile uses only days of the same type (workday or
    weekend) once at least ``min_type_days`` such days qualify (and
    ``min_days`` overall); otherwise the pooled profile is used unchanged.
    """
    if not daily_draw > 0:
        return _flat(0.0)
    kept = [r for r in days if getattr(r, "day", None) not in skip_days]
    means, used = _slot_means(kept, role)
    day_type = DAY_TYPE_POOLED
    if plan_day is not None and used >= min_days:
        wanted = day_type_of(plan_day)
        same = [
            r
            for r in kept
            if isinstance(getattr(r, "day", None), date)
            and day_type_of(r.day) == wanted
        ]
        typed_means, typed_used = _slot_means(same, role)
        if typed_used >= min_type_days and sum(typed_means) > 0:
            means, used, day_type = typed_means, typed_used, wanted
    if used < min_days and day_type == DAY_TYPE_POOLED:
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
        SOURCE_LEARNED,
        tuple(daily_draw * v / total for v in smooth),
        used,
        day_type,
    )


def apply_band_correction(
    profile: BoilerDrawProfile, fractions: Sequence[float]
) -> BoilerDrawProfile:
    """Profile with each quarter scaled by ``1 + fraction`` of its day band.

    ``fractions`` holds one value per equal band of the day (the plan-error
    bands). All zero (or a shape that does not fit) returns ``profile`` itself.
    """
    bands = len(fractions)
    if bands == 0 or SLOTS % bands != 0 or not any(fractions):
        return profile
    width = SLOTS // bands
    return BoilerDrawProfile(
        profile.source,
        tuple(v * (1.0 + fractions[i // width]) for i, v in enumerate(profile.draw)),
        profile.days_used,
        profile.day_type,
    )
