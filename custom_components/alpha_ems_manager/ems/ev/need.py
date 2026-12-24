"""Energy an EV still needs from the grid, from SoC, kWh or km. Never raises."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from . import const as c


@dataclass(frozen=True, slots=True)
class EvNeed:
    """Grid energy needed (``kwh`` >= 0), where it came from and why."""

    kwh: float
    source: str
    reason: str


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _frac(value: Any) -> float | None:
    v = _num(value)
    return v if v is not None and 0.0 <= v <= 1.0 else None


def _pos(value: Any) -> float | None:
    v = _num(value)
    return v if v is not None and v > 0.0 else None


def _result(kwh: float, source: str, efficiency: float) -> EvNeed:
    grid = kwh / efficiency
    if not math.isfinite(grid) or grid <= 0.0:
        return EvNeed(0.0, source, c.REASON_ALREADY_AT_TARGET)
    return EvNeed(grid, source, c.REASON_OK)


def required_energy_kwh(
    *,
    soc: Any = None,
    target_soc: Any = c.DEFAULT_EV_TARGET_SOC,
    battery_kwh: Any = None,
    charge_limit: Any = c.DEFAULT_EV_CHARGE_LIMIT,
    efficiency: Any = c.DEFAULT_EV_CHARGE_EFFICIENCY,
    manual_kwh: Any = None,
    manual_km: Any = None,
    kwh_per_100km: Any = None,
    kwh_per_pct: Any = None,
) -> EvNeed:
    """Grid kWh needed to reach the target.

    ``soc``, ``target_soc`` and ``charge_limit`` are fractions 0..1;
    ``battery_kwh`` is the net battery size. With a SoC the need is
    ``(min(target, charge_limit) - soc) * battery_kwh / efficiency``. Without
    a SoC, ``manual_kwh`` (battery energy) or ``manual_km`` with
    ``kwh_per_100km`` is used. With a SoC and a positive ``kwh_per_pct`` (grid
    kWh per SoC point, learned) the need is ``(min(target, charge_limit) - soc)
    * 100 * kwh_per_pct`` with source ``learned_efficiency``; battery size and
    efficiency are then not used. Invalid input gives 0 kWh and a reason.
    """
    eff = _num(efficiency)
    if eff is None or not 0.0 < eff <= 1.0:
        return EvNeed(0.0, c.SOURCE_NONE, c.REASON_INVALID_EFFICIENCY)
    if soc is not None:
        s = _frac(soc)
        if s is None:
            return EvNeed(0.0, c.SOURCE_SOC, c.REASON_INVALID_SOC)
        target = _frac(target_soc)
        if target is None:
            return EvNeed(0.0, c.SOURCE_SOC, c.REASON_INVALID_TARGET)
        limit = _frac(charge_limit)
        if limit is None:
            return EvNeed(0.0, c.SOURCE_SOC, c.REASON_INVALID_LIMIT)
        per_pct = _pos(kwh_per_pct)
        if per_pct is not None:
            grid = max(0.0, min(target, limit) - s) * 100.0 * per_pct
            if not math.isfinite(grid) or grid <= 0.0:
                return EvNeed(
                    0.0, c.SOURCE_LEARNED_EFFICIENCY, c.REASON_ALREADY_AT_TARGET
                )
            return EvNeed(grid, c.SOURCE_LEARNED_EFFICIENCY, c.REASON_OK)
        cap = _pos(battery_kwh)
        if cap is None:
            return EvNeed(0.0, c.SOURCE_SOC, c.REASON_INVALID_BATTERY)
        return _result(max(0.0, min(target, limit) - s) * cap, c.SOURCE_SOC, eff)
    if manual_kwh is not None:
        kwh = _num(manual_kwh)
        if kwh is None or kwh < 0.0:
            return EvNeed(0.0, c.SOURCE_MANUAL_KWH, c.REASON_INVALID_MANUAL_KWH)
        return _result(kwh, c.SOURCE_MANUAL_KWH, eff)
    if manual_km is not None:
        km = _num(manual_km)
        if km is None or km < 0.0:
            return EvNeed(0.0, c.SOURCE_MANUAL_KM, c.REASON_INVALID_MANUAL_KM)
        per100 = _pos(kwh_per_100km)
        if per100 is None:
            return EvNeed(0.0, c.SOURCE_MANUAL_KM, c.REASON_INVALID_CONSUMPTION)
        return _result(km * per100 / 100.0, c.SOURCE_MANUAL_KM, eff)
    return EvNeed(0.0, c.SOURCE_NONE, c.REASON_NO_INPUT)
