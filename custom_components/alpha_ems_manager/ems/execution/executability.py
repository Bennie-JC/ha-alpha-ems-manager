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

from ..assets.airco import SLACK_TOL, AircoPlan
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
    BOILER_SETPOINT_RANGE = "boiler_setpoint_range"
    BOILER_TEMP_BAND = "boiler_temp_band"
    BOILER_LEGIONELLA = "boiler_legionella"
    BOILER_CHANGES_PER_DAY = "boiler_changes_per_day"
    AIRCO_MODE_GATED = "airco_mode_gated"
    AIRCO_HEAT_AND_COOL = "airco_heat_and_cool"
    AIRCO_BAND = "airco_band"
    BATTERY_DWELL = "battery_dwell"
    BATTERY_TRANSITION = "battery_transition"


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
class BoilerLimits:
    """Boiler device range, given explicitly (no built-in constants).

    ``legionella_by_step`` indexes the temperature trajectory (one value per
    step boundary), like ``legionella_by_step`` of the buffer model.
    """

    setpoint_min_c: float
    setpoint_max_c: float
    max_changes_per_day: int
    t_min_c: float
    t_max_c: float
    legionella_min_c: float = 60.0
    legionella_by_step: int | None = None


@dataclass(frozen=True)
class BoilerPlan:
    """Planned boiler trajectory.

    ``temp_c`` has one value per step boundary (``n + 1`` entries);
    ``setpoint_c`` is optional and has one value per step.
    """

    temp_c: tuple[float, ...]
    setpoint_c: tuple[float, ...] | None = None


@dataclass(frozen=True)
class AircoLimits:
    """Airco gating as the ``AircoLoad`` was built with (None = allowed)."""

    heat_allowed: tuple[bool, ...] | None = None
    cool_allowed: tuple[bool, ...] | None = None
    t_min_c: float = 20.0
    t_max_c: float = 24.0


@dataclass(frozen=True)
class PlanLimits:
    max_charge_kw: float
    max_discharge_kw: float
    soc_min_kwh: float
    soc_max_kwh: float
    max_ac_kw: float
    max_export_kw: float | None
    ev: EvLimits | None = None
    boiler: BoilerLimits | None = None
    airco: AircoLimits | None = None
    #: Minimum steps a battery dispatch state is held; None skips the check.
    battery_min_dwell_steps: int | None = None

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
    boiler: BoilerPlan | None = None,
    airco: AircoPlan | None = None,
) -> list[Violation]:
    """Return the violations of ``plan``, ordered by step then code order.

    ``ev_kw`` (kW per step, grid side, same grid as the plan) is read only when
    ``limits.ev`` is set; then it must match the plan's step count or
    ``ValueError`` is raised. The EV violations follow the plan violations.
    ``boiler`` is read only when ``limits.boiler`` is set; then it is required
    and ``ValueError`` is raised without it. Its violations follow the EV ones.
    ``airco`` is read only when ``limits.airco`` is set and required then;
    its violations come last.
    """
    if limits.ev is not None and (ev_kw is None or len(ev_kw) != len(plan.steps)):
        raise ValueError("ev_kw needs one value per plan step when limits.ev is set")
    if limits.boiler is not None and boiler is None:
        raise ValueError("boiler plan needed when limits.boiler is set")
    if limits.airco is not None and airco is None:
        raise ValueError("airco plan needed when limits.airco is set")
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
            out.append(
                Violation(
                    ViolationCode.SIMULTANEOUS_BATTERY,
                    i,
                    "simultaneous charge and discharge",
                    "error",
                )
            )
    if limits.battery_min_dwell_steps is not None:
        out.extend(check_battery_dwell(plan, limits.battery_min_dwell_steps))
    if limits.ev is not None and ev_kw is not None:
        out.extend(check_ev(ev_kw, limits.ev, dt_h))
    if limits.boiler is not None and boiler is not None:
        out.extend(check_boiler(boiler, limits.boiler, dt_h))
    if limits.airco is not None and airco is not None:
        out.extend(check_airco(airco, limits.airco))
    return out


def check_battery_dwell(plan: PlanResult, min_dwell_steps: int) -> list[Violation]:
    """Return the battery state changes that break the dwell or transition table.

    The states come from the same translation the executor uses, so the check and
    the smoothing in ``plan_to_quarter_rows`` agree. Direct changes the table
    forbids are ``BATTERY_TRANSITION``; changes inside the dwell are ``BATTERY_DWELL``.
    """
    from . import translate

    states = translate.plan_battery_states(plan)
    out: list[Violation] = []
    for i, issue in translate.battery_transition_issues(states, min_dwell_steps):
        if issue == translate.ISSUE_DIRECT:
            code = ViolationCode.BATTERY_TRANSITION
            msg = f"{states[i - 1]} to {states[i]} must pass through hold"
        else:
            code = ViolationCode.BATTERY_DWELL
            msg = (
                f"{states[i - 1]} to {states[i]} before {min_dwell_steps} steps "
                "of dwell"
            )
        out.append(Violation(code, i, msg, "error"))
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


_SETPOINT_CHANGE_C = 0.5
_TOL_TEMP_C = 1e-6
_TOL_LEGIONELLA_C = 1e-9


def check_boiler(
    plan: BoilerPlan, limits: BoilerLimits, dt_h: float
) -> list[Violation]:
    """Return the boiler violations of ``plan``, ordered by step.

    The band and legionella checks use ``temp_c``. The range and change-count
    checks run only when ``setpoint_c`` is given. Changes are counted in
    windows of ``round(24 / dt_h)`` steps from the plan start, not calendar
    days, so a real day's changes can be split over two windows.
    """
    out: list[Violation] = []
    for i, t in enumerate(plan.temp_c):
        if t < limits.t_min_c - _TOL_TEMP_C or t > limits.t_max_c + _TOL_TEMP_C:
            out.append(
                Violation(
                    ViolationCode.BOILER_TEMP_BAND,
                    i,
                    f"boiler {t:.2f} C outside "
                    f"[{limits.t_min_c:.2f}, {limits.t_max_c:.2f}] C",
                    "error",
                )
            )
    k = limits.legionella_by_step
    if (
        k is not None
        and 0 <= k < len(plan.temp_c)
        and plan.temp_c[k] < limits.legionella_min_c - _TOL_LEGIONELLA_C
    ):
        out.append(
            Violation(
                ViolationCode.BOILER_LEGIONELLA,
                k,
                f"boiler {plan.temp_c[k]:.2f} C below legionella minimum "
                f"{limits.legionella_min_c:.2f} C",
                "error",
            )
        )
    sp = plan.setpoint_c
    if sp is not None:
        for i, v in enumerate(sp):
            if v < limits.setpoint_min_c or v > limits.setpoint_max_c:
                out.append(
                    Violation(
                        ViolationCode.BOILER_SETPOINT_RANGE,
                        i,
                        f"boiler setpoint {v:.2f} C outside "
                        f"[{limits.setpoint_min_c:.2f}, "
                        f"{limits.setpoint_max_c:.2f}] C",
                        "error",
                    )
                )
        window = max(1, round(24.0 / dt_h))
        changes: dict[int, list[int]] = {}
        for t in range(1, len(sp)):
            if abs(sp[t] - sp[t - 1]) > _SETPOINT_CHANGE_C:
                changes.setdefault(t // window, []).append(t)
        for steps in changes.values():
            if len(steps) > limits.max_changes_per_day:
                out.append(
                    Violation(
                        ViolationCode.BOILER_CHANGES_PER_DAY,
                        steps[limits.max_changes_per_day],
                        f"{len(steps)} boiler setpoint changes in one 24 h "
                        f"window, maximum {limits.max_changes_per_day}",
                        "error",
                    )
                )
    out.sort(key=lambda v: v.step)
    return out


def check_airco(plan: AircoPlan, limits: AircoLimits) -> list[Violation]:
    """Return the airco violations of ``plan``, ordered by step.

    The mode checks (gating, heat and cool together) need the electrical
    split ``heat_kw``/``cool_kw``; a plan without it (older code) skips them.
    The band check reports the slack of the plan.
    """
    out: list[Violation] = []
    for t, (h, c) in enumerate(zip(plan.heat_kw, plan.cool_kw, strict=False)):
        heat = h > _TOL_KW
        cool = c > _TOL_KW
        for on, allowed, mode in (
            (heat, limits.heat_allowed, "heating"),
            (cool, limits.cool_allowed, "cooling"),
        ):
            if on and allowed is not None and t < len(allowed) and not allowed[t]:
                out.append(
                    Violation(
                        ViolationCode.AIRCO_MODE_GATED,
                        t,
                        f"airco {mode} planned while the mode is not allowed",
                        "error",
                    )
                )
        if heat and cool:
            out.append(
                Violation(
                    ViolationCode.AIRCO_HEAT_AND_COOL,
                    t,
                    f"airco heats ({h:.3f} kW) and cools ({c:.3f} kW) in one step",
                    "error",
                )
            )
    bad = [i for i, s in enumerate(plan.slack_c) if s > SLACK_TOL]
    if bad:
        worst = max(plan.slack_c)
        out.append(
            Violation(
                ViolationCode.AIRCO_BAND,
                bad[0],
                f"airco comfort band "
                f"[{limits.t_min_c:.1f}, {limits.t_max_c:.1f}] C left by up to "
                f"{worst:.3g} C in {len(bad)} step(s)",
                "error",
            )
        )
    out.sort(key=lambda v: v.step)
    return out
