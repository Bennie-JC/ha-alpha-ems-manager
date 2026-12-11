"""Pure weather source chain: primary, secondary, stored, seasonal, current.

Step 1 (primary), 2 (secondary), 3 (stored forecast, future part only),
4 (seasonal profile per month and local hour) and 5 (current temperature
repeated). Quarters are matched to slots by timestamp. A stale source is never
used. No I/O, no clock access (``now`` is an argument).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from typing import Any

from .weather_merge import MergedQuarter

QUARTER = timedelta(minutes=15)
HOUR_S = 3600.0
DEFAULT_MAX_AGE_HOURLY_H = 3.0
DEFAULT_MAX_AGE_DAILY_H = 12.0
DEFAULT_MAX_MISSING = 0.2
MAX_STORED_AGE_H = 12.0
DEFAULT_PROFILE_MIN_DAYS = 14

SOURCE_PRIMARY = "primary"
SOURCE_SECONDARY = "secondary"
SOURCE_STORED = "stored"
SOURCE_SEASONAL = "seasonal"
SOURCE_CURRENT = "current"
STEP_STORED = 3
STEP_SEASONAL = 4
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


@dataclass(frozen=True)
class StoredForecast:
    """Last good forecast kept for a short outage (quarter series)."""

    issued_at: datetime
    start: datetime
    temperature_c: tuple[float | None, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "issued_at": self.issued_at.isoformat(),
            "start": self.start.isoformat(),
            "temperature_c": list(self.temperature_c),
        }

    @classmethod
    def from_dict(cls, data: Any) -> StoredForecast | None:
        """Rebuild from ``to_dict``; corrupt input gives ``None``."""
        try:
            issued = datetime.fromisoformat(data["issued_at"])
            start = datetime.fromisoformat(data["start"])
            raw = data["temperature_c"]
            if not isinstance(raw, (list, tuple)):
                return None
            if issued.utcoffset() is None or start.utcoffset() is None:
                return None
            values: list[float | None] = []
            for item in raw:
                if item is None:
                    values.append(None)
                elif (
                    isinstance(item, bool)
                    or not isinstance(item, (int, float))
                    or not math.isfinite(item)
                ):
                    return None
                else:
                    values.append(float(item))
        except (KeyError, TypeError, ValueError):
            return None
        return cls(issued_at=issued, start=start, temperature_c=tuple(values))


def build_seasonal_profile(
    obs: Sequence[tuple[datetime, float | None]],
    tz: tzinfo,
    min_days: int = DEFAULT_PROFILE_MIN_DAYS,
) -> dict[tuple[int, int], float] | None:
    """Mean temperature per (month, local hour); ``None`` with too few days."""
    sums: dict[tuple[int, int], list[float]] = {}
    days: set[Any] = set()
    for moment, value in obs:
        if value is None or not math.isfinite(value) or moment.utcoffset() is None:
            continue
        local = moment.astimezone(tz)
        days.add(local.date())
        sums.setdefault((local.month, local.hour), []).append(float(value))
    if len(days) < min_days or not sums:
        return None
    return {key: sum(vals) / len(vals) for key, vals in sums.items()}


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


def _stored_values(
    stored: StoredForecast, slots: Sequence[datetime]
) -> list[float | None]:
    out: list[float | None] = []
    for slot in slots:
        index, rest = divmod(slot - stored.start, QUARTER)
        usable = not rest and 0 <= index < len(stored.temperature_c)
        out.append(stored.temperature_c[index] if usable else None)
    return out


def select_weather(
    now: datetime,
    steps: int,
    primary: SourceForecast | None,
    secondary: SourceForecast | None,
    current_c: float | None,
    max_age_hourly_h: float = DEFAULT_MAX_AGE_HOURLY_H,
    max_age_daily_h: float = DEFAULT_MAX_AGE_DAILY_H,
    max_missing: float = DEFAULT_MAX_MISSING,
    stored: StoredForecast | None = None,
    profile: Mapping[tuple[int, int], float] | None = None,
    tz: tzinfo = UTC,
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

    # (label, step, age_h, per-slot values)
    values: list[tuple[str, int, float | None, list[float | None]]] = [
        (label, step, _age_h(now, src), _slot_values(src, slots))
        for label, step, src in fresh
    ]
    if stored is not None:
        stored_age = (now - stored.issued_at).total_seconds() / HOUR_S
        if stored_age <= MAX_STORED_AGE_H:
            values.append(
                (SOURCE_STORED, STEP_STORED, stored_age, _stored_values(stored, slots))
            )
    if profile is not None:
        values.append(
            (
                SOURCE_SEASONAL,
                STEP_SEASONAL,
                None,
                [
                    profile.get((local.month, local.hour))
                    for local in (slot.astimezone(tz) for slot in slots)
                ],
            )
        )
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

    label, step, age_h, own = chosen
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
            age_h=age_h,
            points=counts[label],
            partial=partial,
        ),
    )
