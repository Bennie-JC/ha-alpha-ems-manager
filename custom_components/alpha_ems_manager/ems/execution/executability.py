"""Pure check of a solved plan against hardware limits.

No Home Assistant import, no I/O, no clock. ``check_plan`` reports the steps
of a plan that real hardware could not execute. The limits come from the same
spec objects the LP used (``PlanLimits.from_specs``).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from ..assets.battery import BatterySpec
from ..assets.pv import InverterSpec
from ..optimizer.result import PlanResult

# Same size as ``_TOL`` in optimizer/result.py.
_TOL_KW = 1e-6
_TOL_KWH = 1e-6


class ViolationCode(StrEnum):
    BATTERY_CHARGE_LIMIT = "battery_charge_limit"
    BATTERY_DISCHARGE_LIMIT = "battery_discharge_limit"
    SOC_WINDOW = "soc_window"
    INVERTER_AC_LIMIT = "inverter_ac_limit"
    EXPORT_LIMIT = "export_limit"
    SIMULTANEOUS_BATTERY = "simultaneous_battery"


@dataclass(frozen=True)
class Violation:
    code: ViolationCode
    step: int
    detail: str
    severity: Literal["error", "note"]


@dataclass(frozen=True)
class PlanLimits:
    max_charge_kw: float
    max_discharge_kw: float
    soc_min_kwh: float
    soc_max_kwh: float
    max_ac_kw: float
    max_export_kw: float | None

    @classmethod
    def from_specs(
        cls,
        battery: BatterySpec,
        inverter: InverterSpec,
        max_export_kw: float | None,
    ) -> PlanLimits:
        return cls(
            max_charge_kw=battery.max_charge_kw,
            max_discharge_kw=battery.max_discharge_kw,
            soc_min_kwh=battery.capacity_kwh * battery.min_soc_frac,
            soc_max_kwh=battery.capacity_kwh * battery.max_soc_frac,
            max_ac_kw=inverter.max_ac_kw,
            max_export_kw=max_export_kw,
        )


def check_plan(
    plan: PlanResult,
    limits: PlanLimits,
    prices: Sequence[float],
    dt_h: float,
) -> list[Violation]:
    """Return the violations of ``plan``, ordered by step then code order."""
    simultaneous = set(plan.simultaneous_steps)
    out: list[Violation] = []
    for s in plan.steps:
        i = s.step
        charge_kw = s.charge_ac_kwh / dt_h
        if charge_kw > limits.max_charge_kw + _TOL_KW:
            out.append(
                Violation(
                    ViolationCode.BATTERY_CHARGE_LIMIT,
                    i,
                    f"charge {charge_kw:.3f} kW > {limits.max_charge_kw:.3f} kW",
                    "error",
                )
            )
        discharge_kw = s.discharge_ac_kwh / dt_h
        if discharge_kw > limits.max_discharge_kw + _TOL_KW:
            out.append(
                Violation(
                    ViolationCode.BATTERY_DISCHARGE_LIMIT,
                    i,
                    f"discharge {discharge_kw:.3f} kW > "
                    f"{limits.max_discharge_kw:.3f} kW",
                    "error",
                )
            )
        if (
            s.soc_kwh > limits.soc_max_kwh + _TOL_KWH
            or s.soc_kwh < limits.soc_min_kwh - _TOL_KWH
        ):
            out.append(
                Violation(
                    ViolationCode.SOC_WINDOW,
                    i,
                    f"soc {s.soc_kwh:.3f} kWh outside "
                    f"[{limits.soc_min_kwh:.3f}, {limits.soc_max_kwh:.3f}] kWh",
                    "error",
                )
            )
        ac_kwh = s.pv_used_kwh + s.discharge_ac_kwh - s.spill_kwh
        if ac_kwh > limits.max_ac_kw * dt_h + _TOL_KWH:
            out.append(
                Violation(
                    ViolationCode.INVERTER_AC_LIMIT,
                    i,
                    f"AC {ac_kwh / dt_h:.3f} kW > {limits.max_ac_kw:.3f} kW",
                    "error",
                )
            )
        if (
            limits.max_export_kw is not None
            and s.export_kwh > limits.max_export_kw * dt_h + _TOL_KWH
        ):
            out.append(
                Violation(
                    ViolationCode.EXPORT_LIMIT,
                    i,
                    f"export {s.export_kwh / dt_h:.3f} kW > "
                    f"{limits.max_export_kw:.3f} kW",
                    "error",
                )
            )
        if i in simultaneous:
            negative = i < len(prices) and prices[i] < 0
            out.append(
                Violation(
                    ViolationCode.SIMULTANEOUS_BATTERY,
                    i,
                    "simultaneous charge and discharge",
                    "note" if negative else "error",
                )
            )
    return out
