"""EV energy expected on one local day, from a real EV signal only (pure).

Order: planned kWh from the EV charge plan, else the need from a departure on
that day, else a learned weekday pattern that passes the reliability gate,
else 0. Today's session never feeds tomorrow, and no default kWh/day is used.

This is not ``ems/energy/expectation.py`` (the LP-plan energy expectation per
quarter); this module does not import or call it.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo

from .need import EvNeed

SOURCE_PLAN = "plan"
SOURCE_NEED = "need"
SOURCE_PATTERN = "pattern"
SOURCE_NONE = "none"

REASON_PLANNED = "planned"
REASON_DEPARTURE_NEED = "departure_need"
REASON_PATTERN = "reliable_pattern"
REASON_PATTERN_UNRELIABLE = "pattern_unreliable"

# Reliability gate for a learned pattern (judgement call; shown to the user).
PATTERN_WINDOW_DAYS = 56
MIN_CHARGING_DAYS = 6
MAX_SPREAD = 0.35

_STEP = timedelta(minutes=15)
_STEP_HOURS = 0.25


@dataclass(frozen=True, slots=True)
class EvExpectation:
    """EV kWh for a day, its source, the reason and (pattern only) reliability."""

    kwh: float
    source: str
    reason: str
    reliability_percent: int | None = None


def _finite(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _day_bounds(day: date, tz: tzinfo) -> tuple[datetime, datetime]:
    """UTC instants of local midnight at both ends (92/96/100 quarters)."""
    start = datetime.combine(day, time(0), tzinfo=tz).astimezone(UTC)
    end = datetime.combine(day + timedelta(days=1), time(0), tzinfo=tz).astimezone(UTC)
    return start, end


def planned_kwh(
    plan_start: datetime | None,
    plan_kw: Sequence[float] | None,
    day: date,
    tz: tzinfo,
) -> float:
    """Planned kWh of the quarters of the local ``day`` (kW series, 15 min)."""
    if plan_start is None or plan_start.tzinfo is None or not plan_kw:
        return 0.0
    lo, hi = _day_bounds(day, tz)
    first = plan_start.astimezone(UTC)
    total = 0.0
    for i, kw in enumerate(plan_kw):
        at = first + _STEP * i
        if at >= hi:
            break
        value = _finite(kw)
        if at >= lo and value is not None and value > 0.0:
            total += value * _STEP_HOURS
    return total


def pattern_kwh(
    history: Mapping[date, float] | None, day: date, today: date
) -> EvExpectation:
    """Mean kWh of past same-weekday charging days, only when reliable.

    Only days before both ``day`` and ``today`` count, so a session today never
    feeds tomorrow.
    """
    last = min(day, today) - timedelta(days=1)
    first = day - timedelta(days=PATTERN_WINDOW_DAYS)
    values: list[float] = []
    for d, raw in (history or {}).items():
        v = _finite(raw)
        if (
            v is not None
            and v > 0.0
            and first <= d <= last
            and d.weekday() == day.weekday()
        ):
            values.append(v)
    if len(values) < MIN_CHARGING_DAYS:
        return EvExpectation(0.0, SOURCE_NONE, REASON_PATTERN_UNRELIABLE)
    mean = statistics.fmean(values)
    spread = statistics.pstdev(values) / mean
    if spread > MAX_SPREAD:
        return EvExpectation(0.0, SOURCE_NONE, REASON_PATTERN_UNRELIABLE)
    return EvExpectation(
        mean, SOURCE_PATTERN, REASON_PATTERN, round(100 * (1 - spread))
    )


def expected_ev_kwh(
    *,
    day: date,
    today: date,
    tz: tzinfo,
    plan_start: datetime | None = None,
    plan_kw: Sequence[float] | None = None,
    need: EvNeed | None = None,
    departure: datetime | None = None,
    history: Mapping[date, float] | None = None,
) -> EvExpectation:
    """EV kWh expected on the local ``day``; never raises on bad input."""
    try:
        planned = planned_kwh(plan_start, plan_kw, day, tz)
        if planned > 0.0:
            return EvExpectation(planned, SOURCE_PLAN, REASON_PLANNED)
        if (
            need is not None
            and need.kwh > 0.0
            and math.isfinite(need.kwh)
            and departure is not None
            and departure.tzinfo is not None
            and departure.astimezone(tz).date() == day
        ):
            return EvExpectation(need.kwh, SOURCE_NEED, REASON_DEPARTURE_NEED)
        return pattern_kwh(history, day, today)
    except Exception:
        return EvExpectation(0.0, SOURCE_NONE, REASON_PATTERN_UNRELIABLE)
