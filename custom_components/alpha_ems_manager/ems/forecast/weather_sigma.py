"""Temperature uncertainty by lead time as a P10/P50/P90 series (pure Python)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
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


SIGMA_FLOOR_K = 0.5  # a learned sigma never claims more certainty than this


def _learned_sigma(entry: object) -> float | None:
    """The ``sigma_k`` of a filled bucket entry, else ``None``."""
    from .weather_errors import MIN_PAIRS

    if not isinstance(entry, Mapping):
        return None
    n, sigma = entry.get("n"), entry.get("sigma_k")
    for value in (n, sigma):
        if isinstance(value, bool) or not isinstance(value, int | float):
            return None
    if n < MIN_PAIRS or not math.isfinite(sigma) or sigma < 0:
        return None
    return float(sigma)


def sigma_table_from_learned(
    error_table: object,
) -> tuple[tuple[float, float], ...] | None:
    """Sigma table for ``sigma_k`` from the learned ``error_table``.

    One point per lead bucket at its mid lead: the learned sigma (floored at
    ``SIGMA_FLOOR_K``) for a filled bucket, the default at that lead for an
    empty one. The sigmas are made non-decreasing with a running maximum.
    ``None`` when the table is missing or no bucket is filled.
    """
    from .weather_errors import BUCKETS

    if not isinstance(error_table, Mapping):
        return None
    points: list[tuple[float, float]] = []
    filled = False
    peak = 0.0
    for lower, mid in BUCKETS:
        learned = _learned_sigma(error_table.get(str(int(lower))))
        if learned is None:
            sigma = sigma_k(mid)
        else:
            filled = True
            sigma = max(SIGMA_FLOOR_K, learned)
        peak = max(peak, sigma)
        points.append((mid, peak))
    return tuple(points) if filled else None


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
