"""Translate an LP plan into per-quarter rows for the existing execution layer.

Data only: nothing here imports ``dispatch`` or any send path. Every quarter
gets one action: ``charge``, ``export`` (battery discharge while exporting),
``self_consume`` (discharge without export), ``curtail`` or ``hold``. Charge and
export are executable row kinds; export runs through Dispatch mode 2 with
positive power via the ``net_export`` intent, and the execution layer chooses
the mode itself. Self-consumption has no command. Everything else is carried as
a row marked ``not_executable`` and is never turned into a command.

Units: energy kWh per quarter, power kW, grid import positive. ``battery_kwh`` is
the AC energy the plan charges in the quarter, or for an export row the
discharge ceiling (AC kWh); ``grid_export_target_kwh`` is the meter export
objective. How much of an export is battery versus PV surplus is resolved live
from measured load and PV.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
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
ACTION_SELF_CONSUME = "self_consume"

NOT_SUPPORTED = "lp_action_not_supported"
BELOW_MINIMUM = "below_minimum_delivery"
NO_CHARGE = "lp_no_charge"
GRID_CHARGING_DISABLED = "grid_charging_disabled"
SELF_CONSUME = "lp_self_consume"
PV_EXPORT = "lp_pv_export"
OTHER_INTENT = "lp_other_intent"
SIMULTANEOUS_BATTERY = "lp_simultaneous_battery"

#: The row action that belongs to each intent.
_INTENT_ACTION = {"grid_charge": ACTION_CHARGE, "net_export": ACTION_EXPORT}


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


def _step_simultaneous(step: StepPlan) -> bool:
    return step.charge_ac_kwh > _TOL and step.discharge_ac_kwh > _TOL


def simultaneous_battery_reason(plan: PlanResult) -> str | None:
    """Return ``lp_simultaneous_battery`` when the plan charges and discharges at once.

    Computed from the steps themselves (a hand-built plan is caught too) and
    from ``plan.simultaneous_steps``. Such a plan must never be executed.
    """
    if plan.simultaneous_steps or any(_step_simultaneous(s) for s in plan.steps):
        return SIMULTANEOUS_BATTERY
    return None


def _row(step: StepPlan, start: datetime, allow_grid_charging: bool = True) -> RowSpec:
    charge = max(0.0, step.charge_ac_kwh)
    imp = max(0.0, step.import_kwh)
    exp = max(0.0, step.export_kwh)
    dis = max(0.0, step.discharge_ac_kwh)
    desired_kw = (imp - exp) / STEP_H
    target = exp
    if dis > _TOL and exp > _TOL:
        action, battery = ACTION_EXPORT, dis
        reason = BELOW_MINIMUM if exp < MIN_DELIVERY_KWH else None
    elif dis > _TOL:
        action, battery, reason, target = ACTION_SELF_CONSUME, 0.0, SELF_CONSUME, 0.0
    elif charge > _TOL:
        action, battery = ACTION_CHARGE, charge
        reason = BELOW_MINIMUM if charge < MIN_DELIVERY_KWH else None
        if not allow_grid_charging and imp > _TOL:
            reason = GRID_CHARGING_DISABLED
    elif exp > _TOL:
        action, battery, reason = ACTION_HOLD, 0.0, PV_EXPORT
    elif step.curtailed_kwh > _TOL:
        action, battery, reason, target = ACTION_CURTAIL, 0.0, NOT_SUPPORTED, 0.0
    else:
        action, battery, reason, target = ACTION_HOLD, 0.0, NO_CHARGE, 0.0
    if _step_simultaneous(step):
        # Never turned into an export or self-consume row: not executable.
        reason = SIMULTANEOUS_BATTERY
    return RowSpec(
        start=start,
        end=start + STEP,
        action=action,
        battery_kwh=battery,
        grid_authorised_kwh=imp if action == ACTION_CHARGE else 0.0,
        grid_export_target_kwh=target,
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
    simultaneous = set(plan.simultaneous_steps)
    rows = tuple(
        _row(s, first + s.step * STEP, allow_grid_charging) for s in plan.steps
    )
    return tuple(
        replace(r, not_executable=SIMULTANEOUS_BATTERY)
        if s.step in simultaneous and r.not_executable is None
        else r
        for s, r in zip(plan.steps, rows, strict=True)
    )


def rows_for_intent(rows: Iterable[RowSpec], intent: str) -> tuple[RowSpec, ...]:
    """Mark every row whose action does not belong to ``intent`` as other-intent.

    ``RowSpec.as_dict`` carries no action, so a row of another kind would read as
    executable once parsed back; ``not_executable`` is what tells them apart.
    """
    wanted = _INTENT_ACTION.get(intent)
    return tuple(
        r if r.action == wanted else replace(r, not_executable=OTHER_INTENT)
        for r in rows
    )
