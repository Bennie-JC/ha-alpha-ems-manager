"""Score a ForecastSeries against realised values (pure Python)."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from .types import ForecastSeries


@dataclass(frozen=True)
class ForecastScore:
    """Quality metrics of one forecast; read ``n`` before trusting coverage."""

    mae_kwh: float
    bias_pct: float | None
    pinball_p10: float
    pinball_p50: float
    pinball_p90: float
    coverage_p10_p90: float
    n: int
    #: Sum of the valid actual steps (kWh); None when not known.
    actual_kwh: float | None = None


def _pinball(q: float, y: float, f: float) -> float:
    d = y - f
    return max(q * d, (q - 1.0) * d)


def score(forecast: ForecastSeries, actual: Sequence[float]) -> ForecastScore:
    """Score the forecast against ``actual`` (kWh per quarter).

    Steps whose actual or forecast value is NaN are skipped and not counted
    in ``n``. ``bias_pct`` is None when the realised total is zero.
    Raises ValueError on a length mismatch or when no valid step remains.
    """
    if len(actual) != len(forecast.p50):
        raise ValueError("actual and forecast must have equal length")
    rows = [
        (y, lo, mid, hi)
        for y, lo, mid, hi in zip(
            actual, forecast.p10, forecast.p50, forecast.p90, strict=True
        )
        if not any(math.isnan(v) for v in (y, lo, mid, hi))
    ]
    n = len(rows)
    if n == 0:
        raise ValueError("no valid steps to score")
    sum_y = sum(r[0] for r in rows)
    sum_err = sum(r[2] - r[0] for r in rows)
    return ForecastScore(
        mae_kwh=sum(abs(r[2] - r[0]) for r in rows) / n,
        bias_pct=None if sum_y == 0 else 100.0 * sum_err / sum_y,
        pinball_p10=sum(_pinball(0.1, r[0], r[1]) for r in rows) / n,
        pinball_p50=sum(_pinball(0.5, r[0], r[2]) for r in rows) / n,
        pinball_p90=sum(_pinball(0.9, r[0], r[3]) for r in rows) / n,
        coverage_p10_p90=sum(1 for r in rows if r[1] <= r[0] <= r[3]) / n,
        n=n,
        actual_kwh=sum_y,
    )
