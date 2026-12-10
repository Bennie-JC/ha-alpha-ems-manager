"""Translate an LP plan into per-quarter rows for the existing execution layer.

Data only: nothing here imports ``dispatch`` or any send path. The only actuator
is Dispatch mode 2, which exists for charging; the execution layer chooses the
mode itself from the action. Discharge, export and curtail quarters are carried
as rows marked ``not_executable`` and are never turned into commands.

Units: energy kWh, power kW, grid import positive. ``battery_kwh`` is the AC
energy the plan charges in the quarter.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from ..optimizer.result import PlanResult, StepPlan

STEP = timedelta(minutes=15)
STEP_H = 0.25
#: Minimum delivery of one quarter at the 0.1 kW helper step (0.1 kW * 0.25 h).
MIN_DELIVERY_KWH = 0.025
_TOL = 1e-6

ACTION_CHARGE = "charge"
ACTION_DISCHARGE = "discharge"
ACTION_EXPORT = "export"
ACTION_CURTAIL = "curtail"
ACTION_HOLD = "hold"

NOT_SUPPORTED = "lp_action_not_supported"
BELOW_MINIMUM = "below_minimum_delivery"
NO_CHARGE = "lp_no_charge"
GRID_CHARGING_DISABLED = "grid_charging_disabled"


@dataclass(frozen=True, slots=True)
class RowSpec:
    """One quarter, with the fields ``execution.QuarterRow`` reads."""

    start: datetime
    end: datetime
    action: str
    battery_kwh: float
    grid_authorised_kwh: float
    grid_export_target_kwh: float
    grid_export_caused_kwh: float
    desired_grid_kw: float
    not_executable: str | None = None
    retention_authorised: bool = False

    def as_dict(self) -> dict:
        return {
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "battery_kwh": self.battery_kwh,
            "grid_authorised_kwh": self.grid_authorised_kwh,
            "grid_export_target_kwh": self.grid_export_target_kwh,
            "grid_export_caused_kwh": self.grid_export_caused_kwh,
            "desired_grid_kw": self.desired_grid_kw,
            "not_executable": self.not_executable,
            "retention_authorised": self.retention_authorised,
        }


def _floor_quarter(now: datetime) -> datetime:
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    now = now.astimezone(UTC)
    return now.replace(minute=now.minute // 15 * 15, second=0, microsecond=0)


def _row(step: StepPlan, start: datetime, allow_grid_charging: bool = True) -> RowSpec:
    charge = max(0.0, step.charge_ac_kwh)
    imp = max(0.0, step.import_kwh)
    exp = max(0.0, step.export_kwh)
    other = (
        ACTION_DISCHARGE
        if step.discharge_ac_kwh > _TOL
        else ACTION_EXPORT
        if exp > _TOL
        else ACTION_CURTAIL
        if step.curtailed_kwh > _TOL
        else None
    )
    desired_kw = (imp - exp) / STEP_H
    if other is not None:
        action, battery, reason = other, charge, NOT_SUPPORTED
    elif charge > _TOL:
        action, battery = ACTION_CHARGE, charge
        reason = BELOW_MINIMUM if charge < MIN_DELIVERY_KWH else None
        if not allow_grid_charging and imp > _TOL:
            reason = GRID_CHARGING_DISABLED
    else:
        action, battery, reason = ACTION_HOLD, 0.0, NO_CHARGE
    return RowSpec(
        start=start,
        end=start + STEP,
        action=action,
        battery_kwh=battery,
        grid_authorised_kwh=imp if action == ACTION_CHARGE else 0.0,
        grid_export_target_kwh=exp,
        grid_export_caused_kwh=exp,
        desired_grid_kw=desired_kw,
        not_executable=reason,
    )


def plan_to_quarter_rows(
    plan: PlanResult, now: datetime, allow_grid_charging: bool = True
) -> tuple[RowSpec, ...]:
    """Return one row per plan step, step 0 starting on the quarter of ``now``.

    With ``allow_grid_charging`` False a charge row that imports energy is
    refused (``grid_charging_disabled``); the other rows are untouched.
    """
    first = _floor_quarter(now)
    return tuple(
        _row(s, first + s.step * STEP, allow_grid_charging) for s in plan.steps
    )
