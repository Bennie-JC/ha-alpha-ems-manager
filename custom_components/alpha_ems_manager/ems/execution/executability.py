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
    EV_BELOW_MIN = "ev_below_min"
    EV_ABOVE_MAX = "ev_above_max"
    EV_OVER_AMPS = "ev_over_amps"
    EV_TARGET_MISSED = "ev_target_missed"
    EV_DWELL = "ev_dwell"


@dataclass(frozen=True)
class Violation:
    code: ViolationCode
    step: int
    detail: str
    severity: Literal["error", "note"]


@dataclass(frozen=True)
class EvLimits:
    """EV charger limits. Energy is grid side (no charge efficiency).

    ``required_kwh`` is the grid-side energy the plan must deliver before
    ``departure_step``. ``min_dwell_steps`` is a step count, not minutes; the
    caller converts minutes to steps when it builds the limits.
    """

    min_kw: float
    max_kw: float
    max_current_a: float
    volts: float = 230.0
    phases: int = 3
    departure_step: int | None = None
    required_kwh: float | None = None
    min_dwell_steps: int = 1
    hysteresis_kw: float = 0.1


@dataclass(frozen=True)
class PlanLimits:
    max_charge_kw: float
    max_discharge_kw: float
    soc_min_kwh: float
    soc_max_kwh: float
    max_ac_kw: float
    max_export_kw: float | None
    ev: EvLimits | None = None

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
    *,
    ev_kw: Sequence[float] | None = None,
) -> list[Violation]:
    """Return the violations of ``plan``, ordered by step then code order.

    ``ev_kw`` (kW per step, grid side, same grid as the plan) is read only when
    ``limits.ev`` is set; then it must match the plan's step count or
    ``ValueError`` is raised. The EV violations follow the plan violations.
    """
    if limits.ev is not None and (ev_kw is None or len(ev_kw) != len(plan.steps)):
        raise ValueError("ev_kw needs one value per plan step when limits.ev is set")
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
    if limits.ev is not None and ev_kw is not None:
        out.extend(check_ev(ev_kw, limits.ev, dt_h))
    return out


def check_ev(ev_kw: Sequence[float], limits: EvLimits, dt_h: float) -> list[Violation]:
    """Return the EV violations of ``ev_kw``, ordered by step."""
    out: list[Violation] = []
    amps_per_kw = 1000.0 / (limits.volts * limits.phases)
    for i, p in enumerate(ev_kw):
        if 0 < p < limits.min_kw:
            out.append(
                Violation(
                    ViolationCode.EV_BELOW_MIN,
                    i,
                    f"EV {p:.3f} kW below minimum {limits.min_kw:.3f} kW",
                    "error",
                )
            )
        if p > limits.max_kw:
            out.append(
                Violation(
                    ViolationCode.EV_ABOVE_MAX,
                    i,
                    f"EV {p:.3f} kW > {limits.max_kw:.3f} kW",
                    "error",
                )
            )
        if p * amps_per_kw > limits.max_current_a + _TOL_KW:
            out.append(
                Violation(
                    ViolationCode.EV_OVER_AMPS,
                    i,
                    f"EV {p * amps_per_kw:.2f} A > {limits.max_current_a:.2f} A",
                    "error",
                )
            )
    last_change: int | None = None
    for t in range(1, len(ev_kw)):
        if abs(ev_kw[t] - ev_kw[t - 1]) > limits.hysteresis_kw:
            if last_change is not None and t - last_change < limits.min_dwell_steps:
                out.append(
                    Violation(
                        ViolationCode.EV_DWELL,
                        t,
                        f"EV power changed {t - last_change} step(s) after the "
                        f"previous change, minimum {limits.min_dwell_steps}",
                        "error",
                    )
                )
            last_change = t
    dep = limits.departure_step
    if (
        limits.required_kwh is not None
        and limits.required_kwh > 0
        and dep is not None
        and 0 <= dep < len(ev_kw)
    ):
        delivered = sum(ev_kw[:dep]) * dt_h
        if delivered < limits.required_kwh - 0.01:
            out.append(
                Violation(
                    ViolationCode.EV_TARGET_MISSED,
                    dep,
                    f"EV delivers {delivered:.3f} kWh before departure, "
                    f"{limits.required_kwh:.3f} kWh required",
                    "note",
                )
            )
    out.sort(key=lambda v: v.step)
    return out
