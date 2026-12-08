"""Self-learning consumption forecast with rolling bias correction (pure Python)."""

from __future__ import annotations

import math
from collections import deque
from datetime import datetime, timedelta
from typing import Any

from .types import STEP_MINUTES, Forecaster, ForecastSeries, History

MIN_FORECAST_KWH = 0.05
ERROR_WINDOW = 672
MIN_ERRORS_FOR_BAND = 96
N_BUCKETS = 48


def _bucket(ts: datetime) -> int:
    """Hour of day x (weekday | weekend), from the timestamp's own local time."""
    return ts.hour + (24 if ts.weekday() >= 5 else 0)


def _percentile(sorted_values: list[float], q: float) -> float:
    """Linear-interpolated percentile (q in 0..1) of a sorted, non-empty list."""
    pos = q * (len(sorted_values) - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    frac = pos - lo
    return sorted_values[lo] * (1 - frac) + sorted_values[hi] * frac


class BiasCorrectedLoadForecaster:
    """Wraps a base forecaster; learns a multiplicative bias per time bucket."""

    def __init__(
        self,
        base: Forecaster,
        alpha: float = 0.1,
        min_samples: int = 8,
        clamp: tuple[float, float] = (0.5, 2.0),
    ) -> None:
        if not 0 < alpha <= 1:
            raise ValueError("alpha must be in (0, 1]")
        if min_samples < 0:
            raise ValueError("min_samples must be >= 0")
        if not 0 < clamp[0] <= 1 <= clamp[1]:
            raise ValueError("clamp must satisfy 0 < low <= 1 <= high")
        self._base = base
        self._alpha = alpha
        self._min_samples = min_samples
        self._clamp = (float(clamp[0]), float(clamp[1]))
        self._ratio = [1.0] * N_BUCKETS
        self._count = [0] * N_BUCKETS
        self._errors: deque[float] = deque(maxlen=ERROR_WINDOW)

    def _correction(self, bucket: int) -> float:
        if self._count[bucket] < self._min_samples:
            return 1.0
        return self._ratio[bucket]

    def record(self, ts: datetime, actual_kwh: float, forecast_kwh: float) -> None:
        """Learn from one realised quarter; ``forecast_kwh`` is the base forecast."""
        if not (math.isfinite(actual_kwh) and math.isfinite(forecast_kwh)):
            return
        if forecast_kwh < MIN_FORECAST_KWH or actual_kwh < 0:
            return
        b = _bucket(ts)
        corrected = self._correction(b) * forecast_kwh
        self._errors.append(actual_kwh / corrected - 1.0)
        r = (1 - self._alpha) * self._ratio[b] + self._alpha * (
            actual_kwh / forecast_kwh
        )
        self._ratio[b] = min(max(r, self._clamp[0]), self._clamp[1])
        self._count[b] += 1

    def forecast(
        self, history: History, issued_at: datetime, horizon_steps: int
    ) -> ForecastSeries:
        base = self._base.forecast(history, issued_at, horizon_steps)
        use_band = len(self._errors) >= MIN_ERRORS_FOR_BAND
        if use_band:
            errs = sorted(self._errors)
            lo = min(0.0, _percentile(errs, 0.1))
            hi = max(0.0, _percentile(errs, 0.9))
        step = timedelta(minutes=base.step_minutes)
        p10: list[float] = []
        p50: list[float] = []
        p90: list[float] = []
        for i, (b10, b50, b90) in enumerate(
            zip(base.p10, base.p50, base.p90, strict=True)
        ):
            r = self._correction(_bucket(base.start + i * step))
            mid = b50 * r
            if use_band:
                p10.append(mid * (1 + lo))
                p90.append(mid * (1 + hi))
            else:
                p10.append(b10 * r)
                p90.append(b90 * r)
            p50.append(mid)
        return ForecastSeries(
            issued_at=base.issued_at,
            start=base.start,
            step_minutes=STEP_MINUTES,
            p10=tuple(p10),
            p50=tuple(p50),
            p90=tuple(p90),
        )

    def to_state(self) -> dict[str, Any]:
        """JSON-safe snapshot of the learned state."""
        return {
            "ratio": list(self._ratio),
            "count": list(self._count),
            "errors": list(self._errors),
        }

    def load_state(self, state: dict[str, Any]) -> None:
        ratio = [float(x) for x in state["ratio"]]
        count = [int(x) for x in state["count"]]
        if len(ratio) != N_BUCKETS or len(count) != N_BUCKETS:
            raise ValueError(f"state needs {N_BUCKETS} buckets")
        errors = [float(x) for x in state["errors"]]
        self._ratio = [min(max(r, self._clamp[0]), self._clamp[1]) for r in ratio]
        self._count = count
        self._errors = deque(errors[-ERROR_WINDOW:], maxlen=ERROR_WINDOW)

    @classmethod
    def from_state(
        cls, state: dict[str, Any], base: Forecaster, **kwargs: Any
    ) -> BiasCorrectedLoadForecaster:
        obj = cls(base, **kwargs)
        obj.load_state(state)
        return obj
