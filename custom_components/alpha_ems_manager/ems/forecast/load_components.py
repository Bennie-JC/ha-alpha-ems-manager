"""Heating component of the load forecast.

Pure module: no Home Assistant imports. Daily heating energy is
``slope * max(0, HEATING_BALANCE_C - mean_temp_c)`` with ``slope >= 0``, fitted
by ordinary least squares on clean daily base-load rows. It is independent of
``SignatureModel`` and of the stored ``thermal["base"]`` signature.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import numpy as np

from .types import ForecastSeries
from .weather_load import weather_load_series

if TYPE_CHECKING:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from .signature_roles import BaseDay

HEATING_BALANCE_C = 16.0
MIN_CLEAN_DAYS = 14
MIN_HEATING_DAYS = 3

HEATING_OK = "ok"
HEATING_TOO_FEW_DAYS = "too_few_days"
HEATING_NO_SLOPE = "no_slope"

FALLBACK_NONE = "none"
FALLBACK_NO_TEMPERATURE = "no_temperature"
FALLBACK_NO_HEATING = "no_heating"
FALLBACK_NO_HISTORY = "no_history"


def heating_energy_kwh(slope: float, temp_c: float) -> float:
    """Daily heating energy (kWh) at a mean temperature; zero at or above 16 C."""
    return slope * max(0.0, HEATING_BALANCE_C - temp_c)


def _result(status: str, slope: float, days: int) -> dict[str, Any]:
    return {
        "status": status,
        "slope_kwh_per_k": slope,
        "t_heat": HEATING_BALANCE_C,
        "days": days,
    }


def fit_heating(days: Sequence[BaseDay]) -> dict[str, Any]:
    """Fit ``base_kwh = a + slope * HDD`` with ``slope >= 0`` on the clean days."""
    pts: list[tuple[float, float]] = []
    for d in days:
        temp = d.row.mean_temp_c
        kwh = d.base_kwh
        if kwh is None or not math.isfinite(kwh):
            continue
        if temp is None or not math.isfinite(temp):
            continue
        pts.append((max(0.0, HEATING_BALANCE_C - temp), float(kwh)))
    n = len(pts)
    if n < MIN_CLEAN_DAYS:
        return _result(HEATING_TOO_FEW_DAYS, 0.0, n)
    if sum(1 for hdd, _ in pts if hdd > 0.0) < MIN_HEATING_DAYS:
        return _result(HEATING_NO_SLOPE, 0.0, n)
    mean_x = sum(x for x, _ in pts) / n
    mean_y = sum(y for _, y in pts) / n
    sxx = sum((x - mean_x) ** 2 for x, _ in pts)
    if sxx <= 0.0:
        return _result(HEATING_NO_SLOPE, 0.0, n)
    slope = sum((x - mean_x) * (y - mean_y) for x, y in pts) / sxx
    if not math.isfinite(slope) or slope <= 0.0:
        return _result(HEATING_NO_SLOPE, 0.0, n)
    return _result(HEATING_OK, slope, n)


class _Const:
    """Signature stand-in: base profile as is (``default``) or zero-width shape."""

    def __init__(self, status: str, slope: float = 0.0) -> None:
        self.status = status
        self._slope = slope

    def predict(self, temp_c: float) -> float:
        return heating_energy_kwh(self._slope, temp_c)


def compose_load(
    base_profile: np.ndarray,
    heating_slope: float,
    boiler_profile: Sequence[float] | None,
    temps_c: np.ndarray,
    sigma: np.ndarray,
    now: datetime,
    start: datetime,
    tz: ZoneInfo,
    sigma_table: Sequence[tuple[float, float]] | None = None,
) -> tuple[ForecastSeries, tuple[tuple[float, float, float], ...]]:
    """House load = base profile + heating + boiler, per quarter from ``start``.

    ``base_profile`` is the 96-slot mean base kWh (NaN = unfilled) on the
    non-heating, non-boiler basis. Heating is ``heating_energy_kwh`` per local
    day, spread over that day's quarters with the base-profile shape by the
    existing ``weather_load_series`` (not a second spreading routine).
    ``boiler_profile`` is kWh per quarter (``None`` = no boiler part). The
    P10/P90 band comes from ``sigma`` (or ``sigma_table``) on the heating part
    only; base and boiler are the same in all three. Returns the series and per
    quarter ``(base, heating, boiler)`` kWh; the P50 is their sum.
    """
    steps = len(temps_c)
    if boiler_profile is not None and len(boiler_profile) != steps:
        raise ValueError("boiler_profile must have one value per quarter")
    base, _ = weather_load_series(
        _Const("default"), base_profile, temps_c, sigma, now, start, tz
    )
    heat, _ = weather_load_series(
        _Const("ok", max(0.0, heating_slope)),
        base_profile,
        temps_c,
        sigma,
        now,
        start,
        tz,
        sigma_table=sigma_table,
    )
    boiler = [0.0] * steps if boiler_profile is None else list(boiler_profile)
    series = replace(
        base,
        p10=tuple(
            b + h + o for b, h, o in zip(base.p50, heat.p10, boiler, strict=True)
        ),
        p50=tuple(
            b + h + o for b, h, o in zip(base.p50, heat.p50, boiler, strict=True)
        ),
        p90=tuple(
            b + h + o for b, h, o in zip(base.p50, heat.p90, boiler, strict=True)
        ),
    )
    components = tuple(
        (float(b), float(h), float(o))
        for b, h, o in zip(base.p50, heat.p50, boiler, strict=True)
    )
    return series, components
