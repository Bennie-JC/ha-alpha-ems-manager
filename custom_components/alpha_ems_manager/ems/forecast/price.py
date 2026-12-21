"""Price forecast beyond the day-ahead publication limit with P10-P90 (pure Python).

``PriceForecaster.extend`` returns published prices unchanged (zero spread)
up to the last published quarter and a modelled series after it.

Model: the median price per (weekday class, local quarter-of-day) over the
last ``PROFILE_DAYS`` days of history, scaled by the ratio of the latest
published day mean to the profile mean for that day, shrunk 50 % toward 1.
The spread comes from residuals of the same method back-tested on the
history per lead day (day 1, day 2); it is forced non-decreasing in lead.
With fewer than ``MIN_HISTORY_DAYS`` days of history the result is flat at
the last known mean with ±50 % bands and ``quality='low'``.
"""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, tzinfo
from typing import Literal

from .types import STEP_MINUTES, ForecastSeries

PROFILE_DAYS = 28
MIN_HISTORY_DAYS = 7
SHRINK = 0.5
SCALE_MIN = 0.5
SCALE_MAX = 2.0
LOW_BAND = 0.5
LEAD_DAYS = 2
BAND_LOW_Q = 0.1
BAND_HIGH_Q = 0.9

_STEP = timedelta(minutes=STEP_MINUTES)
_DAY = timedelta(days=1)

_Key = tuple[int, int]  # (weekday class, local quarter-of-day)


@dataclass(frozen=True)
class PriceForecast:
    """Published prices followed by a modelled P10/P50/P90 series."""

    series: ForecastSeries
    quality: Literal["ok", "low"]
    last_published: datetime
    days: int = 0


def _require_aware(name: str, value: datetime) -> None:
    if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
        raise ValueError(f"{name} must be timezone-aware")


def _key(ts: datetime, tz: tzinfo) -> _Key:
    local = ts.astimezone(tz)
    cls = 0 if local.weekday() < 5 else local.weekday() - 4
    return cls, local.hour * 4 + local.minute // STEP_MINUTES


def _quantile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    pos = q * (len(ordered) - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


class _Model:
    """Weekly profile fitted on ``history`` entries inside [cutoff-28d, cutoff)."""

    def __init__(
        self, history: list[tuple[datetime, float]], cutoff: datetime, tz: tzinfo
    ) -> None:
        self.tz = tz
        start = cutoff - timedelta(days=PROFILE_DAYS)
        groups: dict[_Key, list[float]] = defaultdict(list)
        days: set[date] = set()
        for ts, value in history:
            if start <= ts < cutoff:
                groups[_key(ts, tz)].append(value)
                days.add(ts.astimezone(tz).date())
        self.days = len(days)
        self.profile = {k: statistics.median(v) for k, v in groups.items()}

    def scale(self, anchor: Mapping[datetime, float]) -> float:
        """Shrunk ratio of the anchor day mean to the profile mean."""
        pairs = [
            (v, self.profile[_key(ts, self.tz)])
            for ts, v in anchor.items()
            if _key(ts, self.tz) in self.profile
        ]
        if not pairs:
            return 1.0
        profile_mean = sum(p for _, p in pairs) / len(pairs)
        if profile_mean <= 0:
            return 1.0
        ratio = (sum(v for v, _ in pairs) / len(pairs)) / profile_mean
        ratio = min(max(ratio, SCALE_MIN), SCALE_MAX)
        return 1.0 + SHRINK * (ratio - 1.0)

    def predict(self, ts: datetime, scale: float) -> float | None:
        base = self.profile.get(_key(ts, self.tz))
        return None if base is None else base * scale


def _local_midnight(day: date, tz: tzinfo) -> datetime:
    return datetime.combine(day, time(0), tzinfo=tz)


def _backtest(
    history: list[tuple[datetime, float]], tz: tzinfo
) -> dict[int, list[float]]:
    """Residuals (actual - predicted) per lead day for the same method."""
    by_day: dict[date, list[tuple[datetime, float]]] = defaultdict(list)
    for ts, value in history:
        by_day[ts.astimezone(tz).date()].append((ts, value))
    residuals: dict[int, list[float]] = {d: [] for d in range(1, LEAD_DAYS + 1)}
    for anchor_day, anchor in by_day.items():
        cutoff = _local_midnight(anchor_day + timedelta(days=1), tz)
        model: _Model | None = None
        for lead_day in range(1, LEAD_DAYS + 1):
            target = by_day.get(anchor_day + timedelta(days=lead_day))
            if not target:
                continue
            if model is None:
                model = _Model(history, cutoff, tz)
                if model.days < MIN_HISTORY_DAYS:
                    break
                scale = model.scale(dict(anchor))
            for ts, value in target:
                pred = model.predict(ts, scale)
                if pred is not None:
                    residuals[lead_day].append(value - pred)
    return residuals


def _bands(residuals: dict[int, list[float]]) -> dict[int, tuple[float, float]] | None:
    """Non-decreasing (down, up) offsets per lead day, or None without data."""
    out: dict[int, tuple[float, float]] = {}
    down = up = 0.0
    seen = False
    for lead_day in range(1, LEAD_DAYS + 1):
        res = residuals[lead_day]
        if res:
            seen = True
            down = max(down, -min(_quantile(res, BAND_LOW_Q), 0.0))
            up = max(up, max(_quantile(res, BAND_HIGH_Q), 0.0))
        out[lead_day] = (down, up)
    return out if seen else None


class PriceForecaster:
    """Extends published day-ahead prices over the optimiser horizon."""

    def extend(
        self,
        known: Mapping[datetime, float],
        horizon_end: datetime,
        as_of: datetime,
        tz: tzinfo,
    ) -> PriceForecast:
        _require_aware("horizon_end", horizon_end)
        _require_aware("as_of", as_of)
        if not known:
            raise ValueError("known must not be empty")
        for ts in known:
            _require_aware("known timestamp", ts)
        epoch_step = int(_STEP.total_seconds())
        start_s = int(as_of.timestamp()) // epoch_step * epoch_step
        start = datetime.fromtimestamp(start_s, as_of.tzinfo)
        if horizon_end <= start:
            raise ValueError("horizon_end must be after as_of")

        last_published = max(known)
        published = {ts: v for ts, v in known.items() if ts >= as_of}
        history = sorted((ts, v) for ts, v in known.items() if ts < as_of)
        anchor_day = last_published.astimezone(tz).date()
        anchor = {
            ts: v for ts, v in known.items() if ts.astimezone(tz).date() == anchor_day
        }

        model = _Model(history, as_of, tz)
        bands = None
        if model.days >= MIN_HISTORY_DAYS:
            bands = _bands(_backtest(history, tz))
        quality: Literal["ok", "low"] = "ok" if bands is not None else "low"
        scale = model.scale(anchor)
        flat = sum(anchor.values()) / len(anchor)

        stamps: list[datetime] = []
        ts = start
        while ts < horizon_end:
            stamps.append(ts)
            ts = datetime.fromtimestamp(ts.timestamp() + epoch_step, as_of.tzinfo)
        p10: list[float] = []
        p50: list[float] = []
        p90: list[float] = []
        for ts in stamps:
            if ts in published:
                value = published[ts]
                p10.append(value)
                p50.append(value)
                p90.append(value)
                continue
            lead = ts - last_published
            if bands is None:
                mid = flat
                down = up = LOW_BAND * abs(flat)
            else:
                mid = model.predict(ts, scale)
                if mid is None:
                    mid = flat
                steps = max(lead // _STEP, 1)
                lead_day = min((steps - 1) // 96 + 1, LEAD_DAYS)
                down, up = bands[lead_day]
            p10.append(mid - down)
            p50.append(mid)
            p90.append(mid + up)
        series = ForecastSeries(
            issued_at=as_of,
            start=start,
            step_minutes=STEP_MINUTES,
            p10=tuple(p10),
            p50=tuple(p50),
            p90=tuple(p90),
        )
        return PriceForecast(
            series=series,
            quality=quality,
            last_published=last_published,
            days=model.days,
        )
