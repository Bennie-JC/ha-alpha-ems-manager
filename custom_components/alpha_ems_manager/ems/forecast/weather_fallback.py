"""Pure weather source chain: primary, secondary, then the current value.

Steps 1 (primary), 2 (secondary) and 5 (current temperature repeated) are
implemented here; steps 3 and 4 (stored and seasonal) are added later behind
the same signature. Quarters are matched to slots by timestamp. A stale
source is never used. No I/O, no clock access (``now`` is an argument).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .weather_merge import MergedQuarter

QUARTER = timedelta(minutes=15)
HOUR_S = 3600.0
DEFAULT_MAX_AGE_HOURLY_H = 3.0
DEFAULT_MAX_AGE_DAILY_H = 12.0
DEFAULT_MAX_MISSING = 0.2

SOURCE_PRIMARY = "primary"
SOURCE_SECONDARY = "secondary"
SOURCE_STORED = "stored"
SOURCE_SEASONAL = "seasonal"
SOURCE_CURRENT = "current"
STEP_CURRENT = 5


@dataclass(frozen=True)
class SourceForecast:
    """One fetched weather forecast, already merged into quarters."""

    name: str
    fetched_at: datetime
    has_hourly: bool
    quarters: tuple[MergedQuarter, ...]


@dataclass(frozen=True)
class WeatherStatus:
    """Which step of the chain produced the numbers (closed set, no ids)."""

    step: int
    source: str
    age_h: float | None
    points: int
    partial: bool


@dataclass(frozen=True)
class WeatherSelection:
    """Selected temperature series with the hours from now to each slot."""

    temperature_c: tuple[float, ...]
    lead_h: tuple[float, ...]
    status: WeatherStatus


def _age_h(now: datetime, source: SourceForecast) -> float:
    return (now - source.fetched_at).total_seconds() / HOUR_S


def _is_fresh(
    now: datetime, source: SourceForecast, max_hourly_h: float, max_daily_h: float
) -> bool:
    limit = max_hourly_h if source.has_hourly else max_daily_h
    return _age_h(now, source) <= limit


def _next_boundary(now: datetime) -> datetime:
    """``now`` rounded up to the next 15-minute boundary (itself if on it)."""
    base = now.replace(minute=now.minute // 15 * 15, second=0, microsecond=0)
    return base if base >= now else base + QUARTER


def _slot_values(
    source: SourceForecast, slots: Sequence[datetime]
) -> list[float | None]:
    by_start = {q.time: q.temperature_c for q in source.quarters}
    return [by_start.get(slot) for slot in slots]


def select_weather(
    now: datetime,
    steps: int,
    primary: SourceForecast | None,
    secondary: SourceForecast | None,
    current_c: float | None,
    max_age_hourly_h: float = DEFAULT_MAX_AGE_HOURLY_H,
    max_age_daily_h: float = DEFAULT_MAX_AGE_DAILY_H,
    max_missing: float = DEFAULT_MAX_MISSING,
) -> WeatherSelection | None:
    """Pick the temperature series for ``steps`` quarters, or ``None``."""
    if steps < 1:
        raise ValueError("steps must be at least 1")
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")

    chain = [
        (SOURCE_PRIMARY, 1, primary),
        (SOURCE_SECONDARY, 2, secondary),
    ]
    fresh = [
        (label, step, src)
        for label, step, src in chain
        if src is not None and _is_fresh(now, src, max_age_hourly_h, max_age_daily_h)
    ]

    upcoming = [q.time for _, _, src in fresh for q in src.quarters if q.time >= now]
    t0 = min(upcoming) if upcoming else _next_boundary(now)
    t0 = t0.astimezone(UTC)
    slots = [t0 + i * QUARTER for i in range(steps)]
    lead_h = tuple((slot - now).total_seconds() / HOUR_S for slot in slots)

    values = [
        (label, step, src, _slot_values(src, slots)) for label, step, src in fresh
    ]
    counts = {label: sum(v is not None for v in vals) for label, _, _, vals in values}

    chosen = next(
        (item for item in values if steps - counts[item[0]] <= max_missing * steps),
        None,
    )
    if chosen is None:
        chosen = next((item for item in values if counts[item[0]] > 0), None)
    if chosen is None:
        if current_c is None:
            return None
        return WeatherSelection(
            temperature_c=(float(current_c),) * steps,
            lead_h=lead_h,
            status=WeatherStatus(
                step=STEP_CURRENT,
                source=SOURCE_CURRENT,
                age_h=None,
                points=steps,
                partial=False,
            ),
        )

    label, step, src, own = chosen
    others = [vals for other, _, _, vals in values if other != label]
    out: list[float] = []
    partial = False
    for index, value in enumerate(own):
        if value is None:
            partial = True
            value = next(
                (vals[index] for vals in others if vals[index] is not None),
                current_c,
            )
            if value is None:
                return None
        out.append(float(value))

    return WeatherSelection(
        temperature_c=tuple(out),
        lead_h=lead_h,
        status=WeatherStatus(
            step=step,
            source=label,
            age_h=_age_h(now, src),
            points=counts[label],
            partial=partial,
        ),
    )
