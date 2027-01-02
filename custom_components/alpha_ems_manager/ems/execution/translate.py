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

import math
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from ...const import (
    BATTERY_STATE_CHARGE,
    BATTERY_STATE_DISCHARGE,
    BATTERY_STATE_HOLD,
    BATTERY_STATE_PV_OFF,
    BATTERY_STATE_PV_ONLY_CHARGE,
    CONTROL_MIN_DWELL_STEPS,
    GRID_CHARGE_BELOW_HEADROOM,
    NEAR_FULL_CHARGE_ROW_MAX_KWH,
    NEAR_FULL_RELEASE_HEADROOM_KWH,
    NEAR_FULL_SUPPRESS_HEADROOM_KWH,
    NO_CHARGE,
    OTHER_INTENT,
)
from ..optimizer.result import PlanResult, StepPlan

if TYPE_CHECKING:
    from .decision import QuarterDecision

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
GRID_CHARGING_DISABLED = "grid_charging_disabled"
PV_CHARGE_NOT_STEERABLE = "pv_charge_not_steerable"
SELF_CONSUME = "lp_self_consume"
PV_EXPORT = "lp_pv_export"
SIMULTANEOUS_BATTERY = "lp_simultaneous_battery"
#: A row was smoothed to hold because the plan changed battery state inside the
#: minimum dwell, or switched directly between states that must pass through hold.
DWELL_SMOOTHED = "battery_dwell_smoothed"
#: A plain hold quarter between two charge quarters now carries the energy of the
#: second one, which was smoothed to hold. Shown in the plan series only.
DWELL_GAP_FILLED = "battery_dwell_gap_filled"

#: Which battery state may follow which one directly. Every other change must
#: pass through hold. Extend this table (and the state constants in ``const``)
#: for a new state; ``battery_transition_issues`` reads only the table.
ALLOWED_DIRECT_TRANSITIONS: dict[str, frozenset[str]] = {
    BATTERY_STATE_HOLD: frozenset(
        {
            BATTERY_STATE_CHARGE,
            BATTERY_STATE_DISCHARGE,
            BATTERY_STATE_PV_ONLY_CHARGE,
            BATTERY_STATE_PV_OFF,
        }
    ),
    BATTERY_STATE_CHARGE: frozenset(
        {BATTERY_STATE_HOLD, BATTERY_STATE_PV_ONLY_CHARGE, BATTERY_STATE_PV_OFF}
    ),
    # Coming from discharge, PV-only charge passes through hold.
    BATTERY_STATE_DISCHARGE: frozenset({BATTERY_STATE_HOLD}),
    BATTERY_STATE_PV_ONLY_CHARGE: frozenset({BATTERY_STATE_HOLD, BATTERY_STATE_CHARGE}),
    # PV off is a mode-2 command with the PV switch off; it never jumps from discharge.
    BATTERY_STATE_PV_OFF: frozenset({BATTERY_STATE_HOLD, BATTERY_STATE_CHARGE}),
}

ISSUE_DWELL = "dwell"
ISSUE_DIRECT = "direct_transition"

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
    #: Why a plain LP hold is not executed as a hold while the row states the
    #: executable action (``self_consume``, or ``hold`` when the floor binds).
    #: A cause, not a veto: it never makes a row non-executable.
    hold_reason: str | None = None
    retention_authorised: bool = False
    #: Curtail marker, not an intent: this quarter wants the PV switch off. Only
    #: executable while the extended-dispatch gate is open.
    pv_off: bool = False
    #: This charge row restores the reserve (it sits inside the shortfall); every
    #: other charge row is a trade row. Set by ``decision.mark_recovery_rows``.
    recovery: bool = False
    #: A hold gap that took over the charge energy of the next, smoothed quarter
    #: (``_fill_dwell_gaps``); not part of ``as_dict``.
    gap_filled: bool = False
    #: The frozen decision for this quarter (``decision.attach_decisions``);
    #: not part of ``as_dict``.
    decision: QuarterDecision | None = field(default=None, compare=False)

    def as_dict(self) -> dict:
        out = {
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
        if self.hold_reason:
            out["hold_reason"] = self.hold_reason
        if self.pv_off:
            out["pv_off"] = True
        if self.recovery:
            out["recovery"] = True
        return out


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


def _row(
    step: StepPlan,
    start: datetime,
    allow_grid_charging: bool = True,
    pv_charge_executable: bool = False,
) -> RowSpec:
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
        if reason is None and step.grid_charge_kwh <= _TOL and not pv_charge_executable:
            # PV-sourced charge cannot be steered: the import only serves the house.
            reason = PV_CHARGE_NOT_STEERABLE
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
        grid_authorised_kwh=(
            min(imp, step.grid_charge_kwh) if action == ACTION_CHARGE else 0.0
        ),
        grid_export_target_kwh=target,
        grid_export_caused_kwh=exp,
        desired_grid_kw=desired_kw,
        not_executable=reason,
        pv_off=action == ACTION_CURTAIL,
    )


def row_battery_state(row: RowSpec) -> str:
    """The battery dispatch state a row commands; unexecutable rows are hold."""
    if row.not_executable is None:
        if row.action == ACTION_CHARGE:
            return BATTERY_STATE_CHARGE
        if row.action == ACTION_EXPORT:
            return BATTERY_STATE_DISCHARGE
    return BATTERY_STATE_HOLD


def is_plain_hold(step: StepPlan, start: datetime) -> bool:
    """True for an LP hold with no charge and no PV export (a real hold row)."""
    row = _row(step, start)
    return row.action == ACTION_HOLD and row.not_executable == NO_CHARGE


def step_has_no_battery_command(
    step: StepPlan,
    start: datetime,
    allow_grid_charging: bool = True,
    hold_executable: bool = False,
) -> bool:
    """True when the step's row commands nothing to the battery.

    That is a hold, a self-consume or a not-executable (e.g. PV-sourced) charge
    row; the inverter then self-consumes by itself. Export and curtail rows are
    never included. With ``hold_executable`` a plain no-charge hold is an
    explicit hold (mode 2, power 0) the executor writes, so it is a command.
    Pure: the flag is a plain value the caller derives from live state.
    """
    row = _row(step, start, allow_grid_charging)
    if row_battery_state(row) != BATTERY_STATE_HOLD:
        return False
    if hold_executable and is_plain_hold(step, start):
        return False
    if row.action in (ACTION_HOLD, ACTION_SELF_CONSUME):
        return True
    return row.action == ACTION_CHARGE and row.not_executable is not None


def plan_battery_states(plan: PlanResult) -> list[str]:
    """The battery state of every plan step, as the translation would row it."""
    start = datetime(2000, 1, 1, tzinfo=UTC)
    return [row_battery_state(_row(s, start)) for s in plan.steps]


def battery_transition_issues(
    states: Iterable[str],
    min_dwell_steps: int = CONTROL_MIN_DWELL_STEPS,
    table: dict[str, frozenset[str]] | None = None,
) -> list[tuple[int, str]]:
    """Return ``(index, issue)`` for every state change that breaks the rules.

    ``ISSUE_DIRECT`` is a change the table does not allow directly;
    ``ISSUE_DWELL`` is a change before the previous state was held for
    ``min_dwell_steps`` steps. The first state is taken as already settled,
    as nothing is known about what came before the plan.
    """
    table = ALLOWED_DIRECT_TRANSITIONS if table is None else table
    out: list[tuple[int, str]] = []
    prev: str | None = None
    run = 0
    for i, state in enumerate(states):
        if prev is not None and state != prev:
            if state not in table.get(prev, frozenset()):
                out.append((i, ISSUE_DIRECT))
            elif run < min_dwell_steps:
                out.append((i, ISSUE_DWELL))
            run = 0
        elif prev is None:
            run = min_dwell_steps
        prev = state
        run += 1
    return out


def _held(row: RowSpec) -> RowSpec:
    return replace(
        row,
        action=ACTION_HOLD,
        battery_kwh=0.0,
        grid_authorised_kwh=0.0,
        grid_export_target_kwh=0.0,
        not_executable=DWELL_SMOOTHED,
    )


def _smooth_battery_states(rows: tuple[RowSpec, ...]) -> tuple[RowSpec, ...]:
    """Replace a moving row by hold when its state change is not allowed.

    Only a change *into* movement is smoothed, and only to hold, which never
    moves the battery: a direct switch between moving states, or a move that
    starts before hold was kept for the minimum dwell. Leaving a moving state
    early is left alone (extending a move is not known to be safe) and is
    reported by the plan check instead.
    """
    out: list[RowSpec] = []
    states: list[str] = []
    for row in rows:
        state = row_battery_state(row)
        if states and state != BATTERY_STATE_HOLD:
            issues = battery_transition_issues([*states, state])
            smooth = (
                bool(issues)
                and issues[-1][0] == len(states)
                and (issues[-1][1] == ISSUE_DIRECT or states[-1] == BATTERY_STATE_HOLD)
            )
            if smooth:
                row, state = _held(row), BATTERY_STATE_HOLD
        states.append(state)
        out.append(row)
    return tuple(out)


def _fill_dwell_gaps(
    lp_rows: tuple[RowSpec, ...], smoothed: tuple[RowSpec, ...]
) -> tuple[RowSpec, ...]:
    """Move a smoothed charge quarter's energy one quarter earlier into the hold gap.

    Pattern: executable charge row i-1, plain hold row i, row i+1 smoothed from an
    executable LP charge. Price-neutral (energy and power are unchanged). A fill
    that makes ``battery_transition_issues`` report a new issue is dropped.
    """
    out = list(smoothed)
    for i in range(1, len(out) - 1):
        prev, gap, nxt = out[i - 1], out[i], out[i + 1]
        lp_next = lp_rows[i + 1]
        if not (
            row_battery_state(prev) == BATTERY_STATE_CHARGE
            and gap.action == ACTION_HOLD
            and gap.not_executable == NO_CHARGE
            and nxt.not_executable == DWELL_SMOOTHED
            and row_battery_state(lp_next) == BATTERY_STATE_CHARGE
        ):
            continue
        filled = replace(
            gap,
            action=ACTION_CHARGE,
            battery_kwh=lp_next.battery_kwh,
            grid_authorised_kwh=lp_next.grid_authorised_kwh,
            desired_grid_kw=lp_next.desired_grid_kw,
            not_executable=None,
            gap_filled=True,
        )
        old = {n for n, _ in battery_transition_issues(map(row_battery_state, out))}
        trial = [*out[:i], filled, *out[i + 1 :]]
        new = {n for n, _ in battery_transition_issues(map(row_battery_state, trial))}
        if new <= old:
            out = trial
    return tuple(out)


def _shift_charge_runs(
    lp_rows: tuple[RowSpec, ...], rows: tuple[RowSpec, ...]
) -> tuple[RowSpec, ...]:
    """Move a charge run that follows a plain hold gap one quarter earlier.

    Pattern: executable charge row i-1, plain hold row i, row i+1 smoothed from an
    executable LP charge, and LP rows i+1..j all executable charge. Rows i..j-1
    take the energy of LP rows i+1..j (power stays within an existing LP charge
    row) and row j becomes a plain hold, so the LP charge energy is kept. A shift
    that makes ``battery_transition_issues`` report a new issue is dropped.
    """
    out = list(rows)

    def lp_charge(k: int) -> bool:
        return (
            row_battery_state(lp_rows[k]) == BATTERY_STATE_CHARGE
            and lp_rows[k].action == ACTION_CHARGE
        )

    for i in range(1, len(out) - 1):
        prev, gap, nxt = out[i - 1], out[i], out[i + 1]
        if not (
            row_battery_state(prev) == BATTERY_STATE_CHARGE
            and gap.action == ACTION_HOLD
            and gap.not_executable == NO_CHARGE
            and nxt.not_executable == DWELL_SMOOTHED
            and lp_charge(i + 1)
        ):
            continue
        j = i + 1
        while j + 1 < len(out) and lp_charge(j + 1):
            j += 1
        trial = list(out)
        for k in range(i, j):
            src = lp_rows[k + 1]
            trial[k] = replace(
                out[k],
                action=ACTION_CHARGE,
                battery_kwh=src.battery_kwh,
                grid_authorised_kwh=src.grid_authorised_kwh,
                grid_export_target_kwh=src.grid_export_target_kwh,
                desired_grid_kw=src.desired_grid_kw,
                not_executable=None,
                gap_filled=True,
            )
        trial[j] = replace(
            out[j],
            action=gap.action,
            battery_kwh=gap.battery_kwh,
            grid_authorised_kwh=gap.grid_authorised_kwh,
            grid_export_target_kwh=gap.grid_export_target_kwh,
            desired_grid_kw=gap.desired_grid_kw,
            not_executable=NO_CHARGE,
            gap_filled=False,
        )
        old = {n for n, _ in battery_transition_issues(map(row_battery_state, out))}
        new = {n for n, _ in battery_transition_issues(map(row_battery_state, trial))}
        if new <= old:
            out = trial
    return tuple(out)


def near_full_headroom_kwh(soc_pct: float, capacity_kwh: float) -> float:
    """Energy the battery can still take: (100 - SoC) / 100 x capacity."""
    return (100.0 - soc_pct) / 100.0 * capacity_kwh


def suppress_charge_rows_near_full(
    rows: tuple[RowSpec, ...],
    soc_pct: float | None,
    capacity_kwh: float | None,
    previous_suppressed: bool = False,
) -> tuple[tuple[RowSpec, ...], bool]:
    """Turn small grid_charge rows into holds while the battery is nearly full.

    Pure: the hysteresis state goes in (``previous_suppressed``) and comes back
    with the rows. Suppression starts at a headroom of at most
    ``NEAR_FULL_SUPPRESS_HEADROOM_KWH`` and holds until it reaches
    ``NEAR_FULL_RELEASE_HEADROOM_KWH``. A row is suppressed when it is an
    executable grid charge of at most ``NEAR_FULL_CHARGE_ROW_MAX_KWH`` of grid
    energy, or of more grid energy than the headroom (the battery cannot take
    it, so the row would never be executed); it becomes a hold row with
    ``GRID_CHARGE_BELOW_HEADROOM``. An unknown SoC or capacity suppresses nothing
    and keeps the state.
    """
    if (
        soc_pct is None
        or capacity_kwh is None
        or not math.isfinite(soc_pct)
        or not math.isfinite(capacity_kwh)
        or capacity_kwh <= 0.0
    ):
        return rows, previous_suppressed
    headroom = near_full_headroom_kwh(soc_pct, capacity_kwh)
    if previous_suppressed:
        active = headroom < NEAR_FULL_RELEASE_HEADROOM_KWH
    else:
        active = headroom <= NEAR_FULL_SUPPRESS_HEADROOM_KWH
    if not active:
        return rows, False
    out = tuple(
        replace(
            r,
            action=ACTION_HOLD,
            battery_kwh=0.0,
            grid_authorised_kwh=0.0,
            desired_grid_kw=r.desired_grid_kw - r.grid_authorised_kwh / STEP_H,
            not_executable=GRID_CHARGE_BELOW_HEADROOM,
        )
        if (
            r.action == ACTION_CHARGE
            and r.not_executable is None
            and r.grid_authorised_kwh > 0.0
            and (
                r.grid_authorised_kwh <= NEAR_FULL_CHARGE_ROW_MAX_KWH
                or r.grid_authorised_kwh > headroom
            )
        )
        else r
        for r in rows
    )
    return out, True


def plan_to_quarter_rows(
    plan: PlanResult,
    now: datetime,
    allow_grid_charging: bool = True,
    smooth_battery_states: bool = True,
    pv_charge_executable: bool = False,
    dwell_run_shift: bool = False,
    suppress_charge_near_full: bool = False,
    soc_pct: float | None = None,
    battery_capacity_kwh: float | None = None,
    previous_suppressed: bool = False,
) -> tuple[RowSpec, ...]:
    """Return one row per plan step, step 0 starting on the quarter of ``now``.

    With ``allow_grid_charging`` False a charge row that imports energy is
    refused (``grid_charging_disabled``); the other rows are untouched.

    A charge row the LP sources from PV (no grid-charged part) is
    ``pv_charge_not_steerable`` unless ``pv_charge_executable`` is True.

    A move that breaks the battery dwell or transition table is smoothed to a
    hold row marked ``battery_dwell_smoothed``, so it is never silent.
    When a plain hold quarter separates two charge quarters and the second one is
    smoothed, the hold gap takes over its energy (``gap_filled``).
    With ``dwell_run_shift`` (default off) a charge run that follows a plain hold
    gap and that smoothing cut is moved one quarter earlier, so the LP charge
    energy is kept; the last quarter of the run becomes a plain hold
    (``_shift_charge_runs``). The default output is unchanged.
    ``smooth_battery_states`` False returns the rows as the LP planned them.
    With ``suppress_charge_near_full`` (default off) a small grid_charge row the
    nearly full battery cannot take becomes a hold row
    (``grid_charge_below_headroom``), see ``suppress_charge_rows_near_full``;
    callers that keep the hysteresis state call that function themselves.
    """
    first = _floor_quarter(now)
    simultaneous = set(plan.simultaneous_steps)
    rows = tuple(
        _row(s, first + s.step * STEP, allow_grid_charging, pv_charge_executable)
        for s in plan.steps
    )
    rows = tuple(
        replace(r, not_executable=SIMULTANEOUS_BATTERY)
        if s.step in simultaneous and r.not_executable is None
        else r
        for s, r in zip(plan.steps, rows, strict=True)
    )
    if suppress_charge_near_full:
        rows, _ = suppress_charge_rows_near_full(
            rows, soc_pct, battery_capacity_kwh, previous_suppressed
        )
    if not smooth_battery_states:
        return rows
    out = _fill_dwell_gaps(rows, _smooth_battery_states(rows))
    return _shift_charge_runs(rows, out) if dwell_run_shift else out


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
