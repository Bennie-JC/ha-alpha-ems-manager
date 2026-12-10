"""Temperature uncertainty by lead time as a P10/P50/P90 series (pure Python)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from itertools import pairwise

from .types import STEP_MINUTES, ForecastSeries

# (lead hours, sigma in K). Assumed defaults, not measured values: hourly data
# (first 6 h) is tighter than daily data (up to 96 h and beyond).
DEFAULT_SIGMA_TABLE: tuple[tuple[float, float], ...] = (
    (0.0, 1.0),
    (6.0, 1.0),
    (96.0, 3.0),
)
# z-score of the 90th percentile of a normal distribution.
Z_P90 = 1.2816


def _validate_table(table: Sequence[tuple[float, float]]) -> None:
    if not table:
        raise ValueError("sigma table must not be empty")
    for (l0, s0), (l1, s1) in pairwise(table):
        if l1 <= l0:
            raise ValueError("sigma table leads must strictly increase")
        if s1 < s0:
            raise ValueError("sigma table sigmas must not decrease")


def sigma_k(
    lead_h: float, table: Sequence[tuple[float, float]] = DEFAULT_SIGMA_TABLE
) -> float:
    """Sigma in K at ``lead_h``: piecewise linear, clamped at both table ends."""
    _validate_table(table)
    if lead_h <= table[0][0]:
        return float(table[0][1])
    for (l0, s0), (l1, s1) in pairwise(table):
        if lead_h <= l1:
            return float(s0 + (s1 - s0) * (lead_h - l0) / (l1 - l0))
    return float(table[-1][1])


def temperature_series(
    values: Sequence[float | None],
    lead_h: Sequence[float],
    issued_at: datetime,
    start: datetime,
    table: Sequence[tuple[float, float]] | None = None,
) -> ForecastSeries:
    """Build a temperature ``ForecastSeries``; ``values`` are the P50 in degrees C.

    ``lead_h[i]`` is the lead time in hours of step ``i`` (supplied by the
    caller; ``issued_at`` is only passed through).
    """
    table = DEFAULT_SIGMA_TABLE if table is None else table
    _validate_table(table)
    if len(lead_h) != len(values):
        raise ValueError("lead_h and values must have equal length")
    if any(v is None for v in values):
        raise ValueError("values must not contain None")
    if any(lead < 0 for lead in lead_h):
        raise ValueError("lead_h must not be negative")
    p50 = tuple(float(v) for v in values)  # type: ignore[arg-type]
    sigmas = [sigma_k(lead, table) for lead in lead_h]
    return ForecastSeries(
        issued_at=issued_at,
        start=start,
        step_minutes=STEP_MINUTES,
        p10=tuple(m - Z_P90 * s for m, s in zip(p50, sigmas, strict=True)),
        p50=p50,
        p90=tuple(m + Z_P90 * s for m, s in zip(p50, sigmas, strict=True)),
    )
