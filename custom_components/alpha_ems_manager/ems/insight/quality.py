"""Forecast quality metrics over forecast/actual pairs (pure Python)."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from ..forecast.types import STEP_MINUTES, ForecastSeries, History

TARGET_COVERAGE = 0.8
COVERAGE_TOLERANCE = 0.1
DEFAULT_MIN_N = 96
DEFAULT_MIN_N_BY_LEAD = 24


@dataclass(frozen=True)
class QualityReport:
    """Quality summary of a set of forecasts against actuals."""

    coverage: float | None
    bias: float | None
    n: int
    by_lead: dict[int, float | None] = field(default_factory=dict)
    calibrated: bool = False


# One matched pair: lead in whole hours, p10, p50, p90, actual.
_Pair = tuple[int, float, float, float, float]


def _pairs(series: Sequence[ForecastSeries], actuals: History) -> Iterator[_Pair]:
    """Yield every forecast quarter that has an actual, matched by quarter start."""
    for s in series:
        if s.start < s.issued_at:
            raise ValueError("series start is before issued_at (not causal)")
    by_time = dict(actuals)
    step = timedelta(minutes=STEP_MINUTES)
    for s in series:
        for i, (lo, mid, hi) in enumerate(zip(s.p10, s.p50, s.p90, strict=True)):
            t: datetime = s.start + i * step
            actual = by_time.get(t)
            if actual is None:
                continue
            lead = int((t - s.issued_at).total_seconds() // 3600)
            yield lead, lo, mid, hi, actual


def coverage(
    series: Sequence[ForecastSeries], actuals: History, min_n: int = DEFAULT_MIN_N
) -> float | None:
    """Fraction of actuals inside the inclusive band [p10, p90]."""
    pairs = list(_pairs(series, actuals))
    if not pairs or len(pairs) < min_n:
        return None
    inside = sum(1 for _, lo, _, hi, a in pairs if lo <= a <= hi)
    return inside / len(pairs)


def bias(
    series: Sequence[ForecastSeries], actuals: History, min_n: int = DEFAULT_MIN_N
) -> float | None:
    """Relative bias of p50: sum(p50 - actual) / sum(actual)."""
    pairs = list(_pairs(series, actuals))
    if not pairs or len(pairs) < min_n:
        return None
    total = sum(a for *_, a in pairs)
    if total == 0:
        return None
    return sum(mid - a for _, _, mid, _, a in pairs) / total


def mae_by_lead(
    series: Sequence[ForecastSeries],
    actuals: History,
    min_n: int = DEFAULT_MIN_N_BY_LEAD,
) -> dict[int, float | None]:
    """Mean absolute error of p50 per lead-time bucket (whole hours)."""
    errors: dict[int, list[float]] = {}
    for lead, _, mid, _, a in _pairs(series, actuals):
        errors.setdefault(lead, []).append(abs(mid - a))
    return {
        lead: (sum(e) / len(e) if len(e) >= min_n else None)
        for lead, e in sorted(errors.items())
    }


def quality_report(
    series: Sequence[ForecastSeries], actuals: History, min_n: int = DEFAULT_MIN_N
) -> QualityReport:
    """Coverage, bias and MAE per lead; ``by_lead`` keeps its own min_n of 24."""
    cov = coverage(series, actuals, min_n)
    return QualityReport(
        coverage=cov,
        bias=bias(series, actuals, min_n),
        n=sum(1 for _ in _pairs(series, actuals)),
        by_lead=mae_by_lead(series, actuals),
        calibrated=cov is not None and abs(cov - TARGET_COVERAGE) <= COVERAGE_TOLERANCE,
    )


# One completed temperature pair: lead in whole hours, forecast and actual (deg C).
TempPair = tuple[int, float, float]
DEFAULT_TEMP_MIN_N = 24


def _finite(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and value == value
        and abs(value) != float("inf")
    )


def temperature_mae_by_lead(
    pairs: Iterable[tuple[int, float | None, float | None]],
    bucket_hours: int = 3,
    min_n: int = DEFAULT_TEMP_MIN_N,
) -> dict[str, float | None]:
    """Mean absolute temperature error per lead bucket, keyed ``"<N>h"``.

    ``N`` is the upper edge of the bucket (leads 0-2 h give ``"3h"``). A pair
    with a missing or non-finite forecast or actual, or a negative lead, is
    skipped. A bucket with fewer than ``min_n`` pairs holds ``None``.
    """
    width = max(int(bucket_hours), 1)
    errors: dict[int, list[float]] = {}
    for lead, forecast, actual in pairs:
        if not _finite(forecast) or not _finite(actual) or not _finite(lead):
            continue
        if lead < 0:
            continue
        errors.setdefault(int(lead) // width, []).append(abs(forecast - actual))
    return {
        f"{(bucket + 1) * width}h": (sum(e) / len(e) if len(e) >= min_n else None)
        for bucket, e in sorted(errors.items())
    }


def load_r2(actual: Sequence[float], predicted: Sequence[float]) -> float | None:
    """Coefficient of determination; ``None`` for < 2 points or no variance."""
    if len(actual) != len(predicted) or len(actual) < 2:
        return None
    mean = sum(actual) / len(actual)
    total = sum((a - mean) ** 2 for a in actual)
    if total <= 0:
        return None
    resid = sum((a - p) ** 2 for a, p in zip(actual, predicted, strict=True))
    return 1.0 - resid / total
