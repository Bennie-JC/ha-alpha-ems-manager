"""Planned versus executed battery energy over a window of quarters (pure).

The single place that counts planned and measured battery energy per window.
``planned_battery_kwh`` is the first row of whichever plan applied in a quarter,
so a replan re-counts energy that was never executed and a plain sum over a
window can exceed what the battery can physically move. This helper caps the
planned sum per direction from the SoC path.

Bases: planned values and the caps are battery AC kWh (the plan's basis); the
measured values stay battery DC kWh at the terminals and are never converted.

Segments: maximal runs of consecutive quarters (``slot_start`` 15 min apart)
with the same planned sign. A planned 0 or None ends a run. Each segment is
capped from the SoC at its own start, so discharge, charge, discharge is capped
per segment. The spec is only read: the SoC floor is never changed.

Measured sums use the sign of the measurement (charge positive), over every
quarter; quarter counts follow the planned direction.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from ..assets.battery import BatterySpec

PLANNED_BASIS = "battery_ac"
MEASURED_BASIS = "battery_dc"
QUARTER = timedelta(minutes=15)
_EPS = 1e-9


@dataclass(frozen=True)
class QuarterEnergy:
    """One quarter: planned AC kWh and measured DC kWh (charge positive)."""

    slot_start: datetime | None
    planned_kwh: float | None
    measured_kwh: float | None
    soc_start_pct: float | None
    soc_end_pct: float | None = None


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _sign(q: QuarterEnergy) -> int:
    planned = _num(q.planned_kwh)
    if planned is None or planned == 0:
        return 0
    return 1 if planned > 0 else -1


def _segments(quarters: list[QuarterEnergy]) -> list[list[QuarterEnergy]]:
    out: list[list[QuarterEnergy]] = []
    cur: list[QuarterEnergy] = []
    for q in quarters:
        sign = _sign(q)
        if sign == 0:
            cur = []
            continue
        if (
            cur
            and _sign(cur[-1]) == sign
            and cur[-1].slot_start is not None
            and q.slot_start is not None
            and q.slot_start - cur[-1].slot_start == QUARTER
        ):
            cur.append(q)
            continue
        cur = [q]
        out.append(cur)
    return out


def _direction(
    segments: list[list[QuarterEnergy]], measured: float, spec: BatterySpec, sign: int
) -> dict[str, Any]:
    eta_charge, eta_discharge = spec.nominal_efficiencies()
    raw = capped = feasible = 0.0
    quarters = measured_quarters = 0
    unknown = False
    for seg in segments:
        seg_raw = sum(abs(_num(q.planned_kwh) or 0.0) for q in seg)
        quarters += len(seg)
        measured_quarters += sum(1 for q in seg if _num(q.measured_kwh) is not None)
        raw += seg_raw
        soc = _num(seg[0].soc_start_pct)
        if soc is None:
            unknown = True
            capped += seg_raw
            continue
        if sign < 0:
            dc = (soc / 100.0 - spec.min_soc_frac) * spec.capacity_kwh
            cap = max(dc, 0.0) * eta_discharge
        else:
            dc = (spec.max_soc_frac - soc / 100.0) * spec.capacity_kwh
            cap = max(dc, 0.0) / eta_charge
        feasible += cap
        capped += min(seg_raw, cap)
    known = bool(segments)
    return {
        "planned_raw_kwh": raw,
        "feasible_max_kwh": feasible,
        "planned_capped_kwh": capped,
        "measured_kwh": measured,
        "quarters": quarters,
        "measured_quarters": measured_quarters,
        "unmeasured_quarters": quarters - measured_quarters,
        "cap_unknown": unknown,
        "cap_applied": None if unknown or not known else capped < raw - _EPS,
        "over_feasible": None if unknown or not known else raw > feasible + _EPS,
    }


def window_energy(
    quarters: Iterable[QuarterEnergy], spec: BatterySpec
) -> dict[str, Any]:
    """Planned (AC, capped) versus measured (DC) energy per direction.

    With an unknown start SoC on a segment, that segment keeps its raw sum,
    ``feasible_max_kwh`` covers the known segments only, and ``cap_applied``
    and ``over_feasible`` are None for the direction.
    """
    rows = list(quarters)
    segments = _segments(rows)
    charged = discharged = 0.0
    for q in rows:
        measured = _num(q.measured_kwh)
        if measured is None:
            continue
        if measured > 0:
            charged += measured
        else:
            discharged += -measured
    return {
        "planned_basis": PLANNED_BASIS,
        "measured_basis": MEASURED_BASIS,
        "charge": _direction(
            [s for s in segments if _sign(s[0]) > 0], charged, spec, 1
        ),
        "discharge": _direction(
            [s for s in segments if _sign(s[0]) < 0], discharged, spec, -1
        ),
    }
