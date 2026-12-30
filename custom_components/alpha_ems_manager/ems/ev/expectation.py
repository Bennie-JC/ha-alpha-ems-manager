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

from .const import LEARN_MIN_SESSIONS
from .need import EvNeed
from .sessions import ChargeSession, season_key

SOURCE_PLAN = "plan"
SOURCE_NEED = "need"
SOURCE_PATTERN = "pattern"
SOURCE_NONE = "none"
SOURCE_SESSIONS = "sessions"

REASON_PLANNED = "planned"
REASON_DEPARTURE_NEED = "departure_need"
REASON_PATTERN = "reliable_pattern"
REASON_PATTERN_UNRELIABLE = "pattern_unreliable"

# Reliability gate for a learned pattern (judgement call; shown to the user).
PATTERN_WINDOW_DAYS = 56
MIN_CHARGING_DAYS = 6
MAX_SPREAD = 0.35

# Session-based expectation for non-daily charging (judgement calls).
SESSION_WINDOW_DAYS = 365
MIN_SESSIONS = 6
MIN_SPAN_WEEKS = 4.0
MIN_SEASON_SESSIONS = 2
SEASON_FACTOR_BOUNDS = (0.5, 2.0)
REASON_SESSIONS = "session_pattern"
REASON_FEW_SESSIONS = "too_few_sessions"
REASON_FEW_SESSIONS_LOW_CONFIDENCE = "few_sessions_low_confidence"
#: Sessions that would give 100 % confidence in the low-confidence variant.
LOW_CONFIDENCE_FULL_SESSIONS = 24
#: Day parts of the split (name, first hour, end hour); hours are local.
DAY_PARTS: tuple[tuple[str, int, int], ...] = (
    ("night", 0, 6),
    ("morning", 6, 12),
    ("afternoon", 12, 18),
    ("evening", 18, 24),
)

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


@dataclass(frozen=True, slots=True)
class SessionExpectation:
    """Probability-weighted EV kWh for one day from learned charge sessions."""

    kwh: float
    reason: str
    confidence_percent: int
    sessions_per_week: float = 0.0
    mean_session_kwh: float = 0.0
    weekday_probability: float = 0.0
    season_factor: float = 1.0
    start_hour_weights: tuple[float, ...] = ()
    #: Measured-window facts (informational; never change ``kwh``).
    window_samples: int = 0
    mean_available_h: float | None = None
    mean_used_fraction: float | None = None
    window_unknown: int = 0


def _noon(day: date) -> datetime:
    return datetime.combine(day, time(12))


def _window_facts(
    used: Sequence[ChargeSession],
) -> tuple[int, float | None, float | None, int]:
    """Measured availability window of ``used``; never assumes a length.

    Only sessions with a known ``available_min`` count. The used fraction also
    needs a known ``charging_min`` and a positive window. Fewer than
    ``MIN_SESSIONS`` known windows leave both means ``None``.
    """
    known = [
        a for s in used if (a := _finite(s.available_min)) is not None and a >= 0.0
    ]
    unknown = len(used) - len(known)
    if len(known) < MIN_SESSIONS:
        return len(known), None, None, unknown
    mean_h = statistics.fmean(known) / 60.0
    fractions = []
    for s in used:
        a = _finite(s.available_min)
        c = _finite(s.charging_min)
        if a is not None and a > 0.0 and c is not None and c >= 0.0:
            fractions.append(min(c / a, 1.0))
    frac = statistics.fmean(fractions) if fractions else None
    return len(known), mean_h, frac, unknown


def _usable_sessions(
    sessions: Sequence[ChargeSession] | None, day: date, today: date
) -> list[ChargeSession]:
    last = min(day, today) - timedelta(days=1)
    first = last - timedelta(days=SESSION_WINDOW_DAYS - 1)
    return [
        s
        for s in (sessions or ())
        if (v := _finite(s.kwh)) is not None
        and v > 0.0
        and first <= s.start.date() <= last
    ]


def sessions_in_window(
    sessions: Sequence[ChargeSession] | None, day: date, today: date
) -> int:
    """Number of sessions that ``session_expectation`` would use; never raises."""
    try:
        return len(_usable_sessions(sessions, day, today))
    except Exception:
        return 0


def session_expectation(
    sessions: Sequence[ChargeSession] | None, day: date, today: date
) -> SessionExpectation:
    """Expected kWh on ``day``: sessions/week x weekday share x kWh x season.

    Only sessions that started before both ``day`` and ``today`` within
    ``SESSION_WINDOW_DAYS`` count. Fewer than ``MIN_SESSIONS`` gives 0 with a
    reason; no default kWh is ever used. The seasonal factor is the mean kWh of
    the sessions in the season of ``day`` over the overall mean (clamped), and
    stays 1 when that season has too few sessions.
    """
    return _session_expectation(sessions, day, today, MIN_SESSIONS, None)


def session_expectation_low_confidence(
    sessions: Sequence[ChargeSession] | None, day: date, today: date
) -> SessionExpectation:
    """``session_expectation`` that already answers from ``LEARN_MIN_SESSIONS``.

    From ``MIN_SESSIONS`` sessions the result is exactly that of
    ``session_expectation``. With 3 to 5 sessions the same maths runs, with the
    reason ``few_sessions_low_confidence`` and a confidence of
    ``100 * n / LOW_CONFIDENCE_FULL_SESSIONS``. Below 3 it gives 0 with
    ``too_few_sessions``; no kWh is invented. Sensor use only: the shadow plan
    keeps ``session_expectation``.
    """
    return _session_expectation(
        sessions, day, today, LEARN_MIN_SESSIONS, LOW_CONFIDENCE_FULL_SESSIONS
    )


def day_part_kwh(kwh: float, weights: Sequence[float]) -> dict[str, float] | None:
    """Split ``kwh`` over the day parts by start-hour weights; ``None`` if unusable."""
    total = sum(weights) if len(weights) == 24 else 0.0
    if total <= 0.0:
        return None
    return {
        name: round(kwh * sum(weights[lo:hi]) / total, 3) for name, lo, hi in DAY_PARTS
    }


def _session_expectation(
    sessions: Sequence[ChargeSession] | None,
    day: date,
    today: date,
    minimum: int,
    low_full: int | None,
) -> SessionExpectation:
    try:
        used = _usable_sessions(sessions, day, today)
        if len(used) < minimum:
            return SessionExpectation(0.0, REASON_FEW_SESSIONS, 0)
        last = min(day, today) - timedelta(days=1)
        mean = statistics.fmean(s.kwh for s in used)
        span_days = (last - min(s.start.date() for s in used)).days + 1
        weeks = min(max(span_days / 7, MIN_SPAN_WEEKS), SESSION_WINDOW_DAYS / 7)
        per_week = len(used) / weeks
        on_weekday = sum(1 for s in used if s.start.date().weekday() == day.weekday())
        p_day = on_weekday / len(used)
        in_season = [s.kwh for s in used if s.season == season_key(_noon(day))]
        factor = 1.0
        if len(in_season) >= MIN_SEASON_SESSIONS:
            lo, hi = SEASON_FACTOR_BOUNDS
            factor = min(max(statistics.fmean(in_season) / mean, lo), hi)
        hours = [0.0] * 24
        for s in used:
            hours[s.start_hour % 24] += 1.0
        weights = tuple(h / len(used) for h in hours)
        confidence = round(100 * min(1.0, len(used) / (4 * MIN_SESSIONS)))
        reason = REASON_SESSIONS
        if low_full is not None and len(used) < MIN_SESSIONS:
            confidence = round(100 * len(used) / low_full)
            reason = REASON_FEW_SESSIONS_LOW_CONFIDENCE
        w_n, w_h, w_frac, w_unknown = _window_facts(used)
        return SessionExpectation(
            per_week * p_day * mean * factor,
            reason,
            confidence,
            per_week,
            mean,
            p_day,
            factor,
            weights,
            w_n,
            w_h,
            w_frac,
            w_unknown,
        )
    except Exception:
        return SessionExpectation(0.0, REASON_FEW_SESSIONS, 0)


def session_expectation_horizon(
    sessions: Sequence[ChargeSession] | None, days: Sequence[date], today: date
) -> list[SessionExpectation]:
    """``session_expectation`` for each day of the planning horizon."""
    return [session_expectation(sessions, d, today) for d in days]
