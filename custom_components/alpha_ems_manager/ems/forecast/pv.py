"""PV forecast per roof orientation with a learned correction (pure Python)."""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from typing import Any

from .types import STEP_MINUTES, ForecastSeries

BUCKETS = ("morning", "midday", "afternoon")
MORNING_END_HOUR = 11
MIDDAY_END_HOUR = 15
MIN_FORECAST_KWH = 0.2
FACTOR_MIN = 0.5
FACTOR_MAX = 1.5
DEFAULT_ALPHA = 0.3
DEFAULT_RHO = 0.8


def bucket_of(ts: datetime) -> str:
    """Time-of-day bucket of a timestamp, using its own (local) clock hour."""
    if ts.hour < MORNING_END_HOUR:
        return "morning"
    if ts.hour < MIDDAY_END_HOUR:
        return "midday"
    return "afternoon"


class ArrayCorrection:
    """Learns a correction factor per (array, time-of-day bucket) from actuals."""

    def __init__(self, alpha: float = DEFAULT_ALPHA) -> None:
        if not 0.0 <= alpha <= 1.0:
            raise ValueError("alpha must be within [0, 1]")
        self.alpha = alpha
        self._factors: dict[str, dict[str, float]] = {}
        # (array, bucket, day) -> [actual_sum, forecast_sum]
        self._pending: dict[tuple[str, str, date], list[float]] = {}

    def update(
        self, array: str, ts: datetime, actual_kwh: float, forecast_kwh: float
    ) -> None:
        acc = self._pending.setdefault((array, bucket_of(ts), ts.date()), [0.0, 0.0])
        acc[0] += actual_kwh
        acc[1] += forecast_kwh

    def close_day(self, day: date) -> None:
        for key in [k for k in self._pending if k[2] == day]:
            actual_sum, forecast_sum = self._pending.pop(key)
            if forecast_sum < MIN_FORECAST_KWH:
                continue
            array, bucket, _ = key
            old = self._factors.get(array, {}).get(bucket, 1.0)
            new = (1 - self.alpha) * old + self.alpha * (actual_sum / forecast_sum)
            new = min(FACTOR_MAX, max(FACTOR_MIN, new))
            self._factors.setdefault(array, {})[bucket] = new

    def factor(self, array: str, ts: datetime) -> float:
        return self._factors.get(array, {}).get(bucket_of(ts), 1.0)

    def to_dict(self) -> dict[str, Any]:
        return {
            "alpha": self.alpha,
            "factors": {a: dict(b) for a, b in self._factors.items()},
            "pending": [
                [a, b, d.isoformat(), s[0], s[1]]
                for (a, b, d), s in sorted(self._pending.items())
            ],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ArrayCorrection:
        obj = cls(alpha=float(data["alpha"]))
        obj._factors = {
            a: {b: float(v) for b, v in bs.items()} for a, bs in data["factors"].items()
        }
        for a, b, d, act, fc in data["pending"]:
            obj._pending[(a, b, date.fromisoformat(d))] = [float(act), float(fc)]
        return obj


class PvForecaster:
    """Combines per-orientation forecasts into one P10/P50/P90 series."""

    @staticmethod
    def combine(
        per_array: dict[str, ForecastSeries],
        correction: ArrayCorrection,
        rho: float = DEFAULT_RHO,
    ) -> ForecastSeries:
        if not per_array:
            raise ValueError("per_array must not be empty")
        if not 0.0 <= rho <= 1.0:
            raise ValueError("rho must be within [0, 1]")
        first = next(iter(per_array.values()))
        for name, s in per_array.items():
            if s.start != first.start or len(s.p50) != len(first.p50):
                raise ValueError(f"series {name!r} does not align with the others")
        step = timedelta(minutes=STEP_MINUTES)
        p10: list[float] = []
        p50: list[float] = []
        p90: list[float] = []
        for i in range(len(first.p50)):
            ts = first.start + i * step
            total = 0.0
            lo: list[float] = []
            hi: list[float] = []
            for name, s in per_array.items():
                f = correction.factor(name, ts)
                mid = s.p50[i] * f
                total += mid
                lo.append(mid - s.p10[i] * f)
                hi.append(s.p90[i] * f - mid)
            dev_lo = rho * sum(lo) + (1 - rho) * math.sqrt(sum(d * d for d in lo))
            dev_hi = rho * sum(hi) + (1 - rho) * math.sqrt(sum(d * d for d in hi))
            p50.append(total)
            p10.append(min(total, max(0.0, total - dev_lo)))
            p90.append(total + dev_hi)
        return ForecastSeries(
            issued_at=first.issued_at,
            start=first.start,
            step_minutes=STEP_MINUTES,
            p10=tuple(p10),
            p50=tuple(p50),
            p90=tuple(p90),
        )
