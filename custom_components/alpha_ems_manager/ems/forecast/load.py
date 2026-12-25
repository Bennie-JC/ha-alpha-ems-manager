"""Self-learning consumption forecast with rolling bias correction (pure Python)."""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

from .types import STEP_MINUTES, Forecaster, ForecastSeries, History

MIN_FORECAST_KWH = 0.05
ERROR_WINDOW = 672
MIN_ERRORS_FOR_BAND = 96
N_BUCKETS = 48
# Optional finer table: day of week x hour. Used per bucket once it has
# ``min_samples`` observations; otherwise the 48-bucket correction applies.
N_DOW_BUCKETS = 7 * 24
# Drift: the last DRIFT_MIN_ERRORS errors and the DRIFT_MIN_ERRORS before them
# must both have a mean beyond DRIFT_THRESHOLD, with the same sign.
DRIFT_MIN_ERRORS = 96
DRIFT_THRESHOLD = 0.25
# Each measured actual / forecast ratio is bounded to this range before it
# enters the EMA and the drift buffer, so one outlier quarter (a meter glitch,
# a one-off spike) cannot push a bucket to its final clamp. The final bucket
# clamp (``clamp``) still applies on top of this.
RATIO_OUTLIER_CLAMP = (0.25, 4.0)


def _bucket(ts: datetime, is_holiday: Callable[[date], bool] | None = None) -> int:
    """Hour of day x (weekday | weekend or holiday), from the timestamp's local time."""
    weekend = ts.weekday() >= 5 or (is_holiday is not None and is_holiday(ts.date()))
    return ts.hour + (24 if weekend else 0)


def _dow_bucket(
    ts: datetime, is_holiday: Callable[[date], bool] | None = None
) -> int | None:
    """Day-of-week x hour bucket; None on a holiday (stays on the weekend bucket)."""
    if is_holiday is not None and is_holiday(ts.date()):
        return None
    return ts.weekday() * 24 + ts.hour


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
        is_holiday: Callable[[date], bool] | None = None,
        drift_threshold: float = DRIFT_THRESHOLD,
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
        self._dow_ratio = [1.0] * N_DOW_BUCKETS
        self._dow_count = [0] * N_DOW_BUCKETS
        self._errors: deque[float] = deque(maxlen=ERROR_WINDOW)
        self._is_holiday = is_holiday
        self._drift_threshold = drift_threshold
        # (bucket, actual / base forecast) of the most recent errors.
        self._recent: deque[tuple[int, float]] = deque(maxlen=DRIFT_MIN_ERRORS)
        # (day-of-week bucket, same ratio), only for non-holiday samples.
        self._recent_dow: deque[tuple[int, float]] = deque(maxlen=DRIFT_MIN_ERRORS)
        self._resets = 0

    def _correction(self, bucket: int) -> float:
        if self._count[bucket] < self._min_samples:
            return 1.0
        return self._ratio[bucket]

    def _effective(self, ts: datetime) -> float:
        """Day-of-week ratio when learned, else the weekday/weekend bucket."""
        d = _dow_bucket(ts, self._is_holiday)
        if d is not None and self._dow_count[d] >= self._min_samples:
            return self._dow_ratio[d]
        return self._correction(_bucket(ts, self._is_holiday))

    def is_mature(self, ts: datetime) -> bool:
        """Whether ``_effective`` uses a learned ratio for ``ts`` (local time).

        True when the day-of-week bucket or the weekday/weekend bucket holds at
        least ``min_samples`` observations; otherwise the correction is 1.0 and
        the series is still the uncorrected base forecast.
        """
        d = _dow_bucket(ts, self._is_holiday)
        if d is not None and self._dow_count[d] >= self._min_samples:
            return True
        return self._count[_bucket(ts, self._is_holiday)] >= self._min_samples

    def bucket_stats(self) -> dict[str, int]:
        """Read-only bucket counters: total, at either clamp edge, immature.

        Covers the weekday/weekend buckets and the day-of-week buckets;
        ``immature`` counts buckets below ``min_samples``. Never changes state.
        """
        pairs = [
            *zip(self._ratio, self._count, strict=True),
            *zip(self._dow_ratio, self._dow_count, strict=True),
        ]
        low, high = self._clamp
        return {
            "buckets": len(pairs),
            "at_clamp_low": sum(1 for r, c in pairs if c > 0 and r <= low),
            "at_clamp_high": sum(1 for r, c in pairs if c > 0 and r >= high),
            "immature": sum(1 for _, c in pairs if c < self._min_samples),
        }

    def correction_for(self, ts: datetime) -> float:
        """Bias correction for ``ts`` (local time), 1.0 when unlearned."""
        return self._effective(ts)

    def record(self, ts: datetime, actual_kwh: float, forecast_kwh: float) -> None:
        """Learn from one realised quarter; ``forecast_kwh`` is the base forecast."""
        if not (math.isfinite(actual_kwh) and math.isfinite(forecast_kwh)):
            return
        if forecast_kwh < MIN_FORECAST_KWH or actual_kwh < 0:
            return
        b = _bucket(ts, self._is_holiday)
        corrected = self._effective(ts) * forecast_kwh
        self._errors.append(actual_kwh / corrected - 1.0)
        measured = min(
            max(actual_kwh / forecast_kwh, RATIO_OUTLIER_CLAMP[0]),
            RATIO_OUTLIER_CLAMP[1],
        )
        r = (1 - self._alpha) * self._ratio[b] + self._alpha * measured
        self._ratio[b] = min(max(r, self._clamp[0]), self._clamp[1])
        self._count[b] += 1
        d = _dow_bucket(ts, self._is_holiday)
        if d is not None:
            self._dow_count[d] += 1
            # Plain mean while the bucket is still unlearned, then the usual EMA.
            n = self._dow_count[d]
            a = 1.0 / n if n <= self._min_samples else self._alpha
            dr = (1 - a) * self._dow_ratio[d] + a * measured
            self._dow_ratio[d] = min(max(dr, self._clamp[0]), self._clamp[1])
        self._recent.append((b, measured))
        if d is not None:
            self._recent_dow.append((d, measured))
        self._check_drift()

    def _check_drift(self) -> None:
        n = DRIFT_MIN_ERRORS
        if len(self._errors) < 2 * n:
            return
        errs = list(self._errors)
        last = sum(errs[-n:]) / n
        before = sum(errs[-2 * n : -n]) / n
        t = self._drift_threshold
        if not (abs(last) > t and abs(before) > t and (last > 0) == (before > 0)):
            return
        sums: dict[int, list[float]] = {}
        dow_sums: dict[int, list[float]] = {}
        for b, ratio in self._recent:
            sums.setdefault(b, []).append(ratio)
        for d, ratio in self._recent_dow:
            dow_sums.setdefault(d, []).append(ratio)
        old_ratio = list(self._ratio)
        for b, ratios in sums.items():
            r = sum(ratios) / len(ratios)
            self._ratio[b] = min(max(r, self._clamp[0]), self._clamp[1])
        # Day-of-week buckets without a recent sample cannot be reseeded: keep
        # their shape but follow the level shift of their 48-bucket ratio.
        for d in range(N_DOW_BUCKETS):
            if d not in dow_sums:
                hour = d % 24
                for b in (hour, hour + 24):
                    if b in sums and old_ratio[b] > 0:
                        shifted = self._dow_ratio[d] * self._ratio[b] / old_ratio[b]
                        self._dow_ratio[d] = min(
                            max(shifted, self._clamp[0]), self._clamp[1]
                        )
                        break
        for d, ratios in dow_sums.items():
            r = sum(ratios) / len(ratios)
            self._dow_ratio[d] = min(max(r, self._clamp[0]), self._clamp[1])
        self._errors.clear()
        self._recent.clear()
        self._recent_dow.clear()
        self._resets += 1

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
            r = self._effective(base.start + i * step)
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
            "resets": self._resets,
            "dow_ratio": list(self._dow_ratio),
            "dow_count": list(self._dow_count),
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
        self._resets = int(state.get("resets", 0))
        dow_ratio = [float(x) for x in state.get("dow_ratio", [1.0] * N_DOW_BUCKETS)]
        dow_count = [int(x) for x in state.get("dow_count", [0] * N_DOW_BUCKETS)]
        if len(dow_ratio) != N_DOW_BUCKETS or len(dow_count) != N_DOW_BUCKETS:
            raise ValueError(f"state needs {N_DOW_BUCKETS} day-of-week buckets")
        self._dow_ratio = [
            min(max(r, self._clamp[0]), self._clamp[1]) for r in dow_ratio
        ]
        self._dow_count = dow_count
        self._recent.clear()
        self._recent_dow.clear()

    @classmethod
    def from_state(
        cls, state: dict[str, Any], base: Forecaster, **kwargs: Any
    ) -> BiasCorrectedLoadForecaster:
        obj = cls(base, **kwargs)
        obj.load_state(state)
        return obj
