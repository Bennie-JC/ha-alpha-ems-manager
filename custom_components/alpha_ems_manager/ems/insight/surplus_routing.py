"""Shadow what-if: route the PV surplus the battery cannot absorb, boiler then car.

Pure, no HA imports, no solver, no actuator. Memory only: the outcome is
``executable=False`` and is read by no LP, plan or dispatch module.

Per quarter the boiler goes first, up to its room. The rest goes to a connected
car, only when it is at least the charger's minimum power at the *configured*
phase count (1 phase: ``charger_power_kw(ev_min_current_a, 1)`` = 1.38 kW at
6 A; 3 phases: 4.14 kW), and up to the car's cap for the quarter. What is left
is the export of the rule, to compare with the export of the joint solve.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from ..planner.ev_inputs import charger_power_kw

#: A what-if result is never an instruction.
EXECUTABLE = False


@dataclass(frozen=True)
class SurplusRouting:
    """Totals over the horizon (kWh); ``executable`` is always ``False``."""

    surplus_kwh: float
    boiler_kwh: float
    car_kwh: float
    export_after_kwh: float
    executable: bool = EXECUTABLE

    @property
    def routed_kwh(self) -> float:
        return self.boiler_kwh + self.car_kwh


def _finite(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def route_surplus(
    surplus_kwh: Sequence[float],
    boiler_room_kwh: Sequence[float] | None,
    *,
    step_h: float,
    car_connected: bool,
    ev_min_current_a: float,
    ev_phases: int,
    ev_max_kw: float | None = None,
) -> SurplusRouting | None:
    """Route ``surplus_kwh`` per step; ``None`` when there is no usable surplus data."""
    step = _finite(step_h)
    if not surplus_kwh or step is None or step <= 0:
        return None
    amps = _finite(ev_min_current_a)
    min_kw = charger_power_kw(amps, int(ev_phases)) if amps is not None else None
    cap_kw = None
    if min_kw is not None:
        cap = _finite(ev_max_kw)
        cap_kw = max(cap if cap is not None else 0.0, min_kw)
    total = boiler = car = 0.0
    for i, raw in enumerate(surplus_kwh):
        left = _finite(raw)
        if left is None:
            return None
        left = max(left, 0.0)
        total += left
        room = 0.0
        if boiler_room_kwh is not None and i < len(boiler_room_kwh):
            room = max(_finite(boiler_room_kwh[i]) or 0.0, 0.0)
        to_boiler = min(left, room)
        boiler += to_boiler
        left -= to_boiler
        # Strictly below the minimum the charger cannot start (1e-9: rounding).
        can_charge = car_connected and min_kw is not None and cap_kw is not None
        if can_charge and left >= min_kw * step - 1e-9:
            to_car = min(left, cap_kw * step)
            car += to_car
    return SurplusRouting(total, boiler, car, max(total - boiler - car, 0.0))
