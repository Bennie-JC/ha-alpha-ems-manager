"""Pure COP learner: slope and level of the linear COP curve per mode.

COP is not measurable without a heat meter. Only the daily airco electricity
against a weather-driven demand proxy (degree-days) is observable, so the
``DEFAULT_COP_*`` prior stays and only level ``c0`` and slope ``c1`` move.
Heating and cooling use disjoint day sets and are fitted independently.
No Home Assistant imports.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from .thermal import DEFAULT_COP_COOLING, DEFAULT_COP_HEATING, CopParams

# Thermal kWh demanded per degree-day. The absolute COP level is only
# identified relative to this documented convention; shrinkage keeps ``c0``
# near the prior when data is thin.
THERMAL_FACTOR_KWH_PER_DEGREE_DAY = 1.0
HEAT_BASE_C = 18.0
COOL_BASE_C = 24.0
MIN_DEGREE_DAYS = 1.0
MIN_ELECTRICITY_KWH = 0.5
BIN_WIDTH_C = 2.0
MIN_BIN_DAYS = 3
MIN_BINS = 3
SHRINK_K = 20.0  # days


@dataclass(frozen=True, slots=True)
class CopSample:
    """One local calendar day of airco electricity and outdoor temperature."""

    day: date
    mean_temp_c: float
    electricity_kwh: float


def _fit_mode(
    days: Sequence[tuple[float, float]], prior: CopParams, *, heating: bool
) -> CopParams:
    """Fit one mode from ``(mean_temp_c, observed_cop)`` pairs."""
    bins: dict[int, list[tuple[float, float]]] = defaultdict(list)
    for temp, cop in days:
        bins[math.floor(temp / BIN_WIDTH_C)].append((temp, cop))
    usable = [rows for rows in bins.values() if len(rows) >= MIN_BIN_DAYS]
    if len(usable) < MIN_BINS:
        return prior
    n = sum(len(rows) for rows in usable)
    weights = [float(len(rows)) for rows in usable]
    xs = [sum(t for t, _ in rows) / len(rows) for rows in usable]
    ys = [sum(c for _, c in rows) / len(rows) for rows in usable]
    w_sum = sum(weights)
    x_mean = sum(w * x for w, x in zip(weights, xs, strict=True)) / w_sum
    y_mean = sum(w * y for w, y in zip(weights, ys, strict=True)) / w_sum
    sxx = sum(w * (x - x_mean) ** 2 for w, x in zip(weights, xs, strict=True))
    if sxx <= 0.0:
        return prior
    sxy = sum(
        w * (x - x_mean) * (y - y_mean) for w, x, y in zip(weights, xs, ys, strict=True)
    )
    raw_c1 = sxy / sxx
    raw_c0 = y_mean - raw_c1 * x_mean
    shrink = n / (n + SHRINK_K)
    c0 = shrink * raw_c0 + (1.0 - shrink) * prior.c0
    c1 = shrink * raw_c1 + (1.0 - shrink) * prior.c1
    c1 = max(c1, 0.0) if heating else min(c1, 0.0)
    return CopParams(c0=c0, c1=c1)


def fit_cop(
    samples: Sequence[CopSample],
    prior_heat: CopParams = DEFAULT_COP_HEATING,
    prior_cool: CopParams = DEFAULT_COP_COOLING,
) -> tuple[CopParams, CopParams]:
    """Return ``(heating, cooling)`` params learned from daily samples.

    A mode with too little usable data returns its prior unchanged. The
    returned slopes satisfy the sign rules of ``cop_heating`` / ``cop_cooling``.
    """
    heat_days: list[tuple[float, float]] = []
    cool_days: list[tuple[float, float]] = []
    for sample in samples:
        if sample.electricity_kwh < MIN_ELECTRICITY_KWH:
            continue
        hdd = HEAT_BASE_C - sample.mean_temp_c
        cdd = sample.mean_temp_c - COOL_BASE_C
        if hdd >= MIN_DEGREE_DAYS:
            cop = THERMAL_FACTOR_KWH_PER_DEGREE_DAY * hdd / sample.electricity_kwh
            heat_days.append((sample.mean_temp_c, cop))
        elif cdd >= MIN_DEGREE_DAYS:
            cop = THERMAL_FACTOR_KWH_PER_DEGREE_DAY * cdd / sample.electricity_kwh
            cool_days.append((sample.mean_temp_c, cop))
    return (
        _fit_mode(heat_days, prior_heat, heating=True),
        _fit_mode(cool_days, prior_cool, heating=False),
    )
