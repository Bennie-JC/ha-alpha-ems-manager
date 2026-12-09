"""Forecast quality metrics over forecast/actual pairs (pure Python)."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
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
