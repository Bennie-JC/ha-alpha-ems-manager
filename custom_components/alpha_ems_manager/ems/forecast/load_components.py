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

from ...const import FORECAST_WINDOW_WEIGHTS, FORECAST_WINDOWS

if TYPE_CHECKING:
    from ...storage import DayRecord
    from .signature_roles import BaseDay

HEATING_BALANCE_C = 16.0
MIN_CLEAN_DAYS = 14
MIN_HEATING_DAYS = 3

HEATING_OK = "ok"
HEATING_TOO_FEW_DAYS = "too_few_days"
HEATING_NO_SLOPE = "no_slope"

BOILER_ROLE = "boiler"
BOILER_SLOTS = 96
BOILER_OK = "ok"
BOILER_NO_ROLE = "no_boiler"
BOILER_MODELLED = "modelled"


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


def boiler_profile(
    days: Sequence[DayRecord],
    blend_windows: Sequence[int] = FORECAST_WINDOWS,
    modelled: bool = False,
) -> tuple[list[float], str]:
    """Learned boiler energy per local quarter slot (kWh) and a status.

    The blend of the per-slot role means over ``blend_windows`` with
    ``FORECAST_WINDOW_WEIGHTS`` renormalised over the windows that hold boiler
    data. It is the weather-path counterpart of ``add_back_flexible``: the base
    profile already excludes the boiler, so this is added on top once. Zeros
    with ``BOILER_MODELLED`` when the boiler is an LP asset (never added twice)
    and with ``BOILER_NO_ROLE`` when there is no boiler history.
    """
    from ...ems_history import role_quarter_means

    zeros = [0.0] * BOILER_SLOTS
    if modelled:
        return zeros, BOILER_MODELLED
    ordered = sorted(days, key=lambda r: r.day)
    blended = [0.0] * BOILER_SLOTS
    total = 0.0
    for window in blend_windows:
        recent = ordered[-window:]
        if not any(
            s is not None for r in recent for s in (r.role_kwh.get(BOILER_ROLE) or ())
        ):
            continue
        weight = FORECAST_WINDOW_WEIGHTS.get(window, 0.0)
        means = role_quarter_means(recent, BOILER_ROLE, window)
        for i, value in enumerate(means):
            blended[i] += weight * value
        total += weight
    if total <= 0.0:
        return zeros, BOILER_NO_ROLE
    return [max(0.0, v / total) for v in blended], BOILER_OK
