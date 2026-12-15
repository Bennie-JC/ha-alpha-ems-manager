"""Heating component of the load forecast.

Pure module: no Home Assistant imports. Daily heating energy is
``slope * max(0, HEATING_BALANCE_C - mean_temp_c)`` with ``slope >= 0``, fitted
by ordinary least squares on clean daily base-load rows. It is independent of
``SignatureModel`` and of the stored ``thermal["base"]`` signature.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .signature_roles import BaseDay

HEATING_BALANCE_C = 16.0
MIN_CLEAN_DAYS = 14
MIN_HEATING_DAYS = 3

HEATING_OK = "ok"
HEATING_TOO_FEW_DAYS = "too_few_days"
HEATING_NO_SLOPE = "no_slope"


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
