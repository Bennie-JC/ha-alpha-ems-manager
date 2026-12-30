"""Plan-versus-execution record per quarter (pure, no HA imports).

Compares the planned battery AC energy of a quarter (the LP's inverter-side
``charge_ac_kwh`` / ``discharge_ac_kwh``, carried by ``RowSpec.battery_kwh``) with the
DC energy the
``BatteryFlowMeter`` measured for that quarter (the instant samples here only
count samples, grid power and SoC; they never give battery power or energy).
Sign convention: charge positive.
"""

from __future__ import annotations

import contextlib
import math
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta, tzinfo
from statistics import median
from typing import Any

from ..assets.battery import BatterySpec
from .window_energy import QuarterEnergy, window_energy

QUARTER = timedelta(minutes=15)
#: ``measured_reason`` of a closed quarter that awaits ``resolve``.
REASON_PENDING = "pending"
#: Basis of the measured battery energy: the flow meter counts DC energy at
#: the battery terminals (counter deltas or integrated battery power), not AC.
EXECUTED_BASIS_DC = "dc"
RING_SIZE = 96
_PLAN_KEEP = 8
#: ``const.DISPATCH_LIMIT_DIRECTION_GATE``; copied because this module stays
#: free of Home Assistant imports (a test pins that the two are equal).
_DIRECTION_GATE = "direction_gate"
#: A sample answers the command when the battery is within this share of it.
_RESPONSE_TOLERANCE = 0.1
_RESPONSE_FLOOR_KW = 0.01
#: Days of hold-divergence counters kept (the oldest day is dropped).
HOLD_DAYS_KEEP = 7
#: Version of the persisted hold-leak payload (``export_leaks``).
HOLD_LEAK_STORE_VERSION = 1
#: ... and ended more than this above the write floor.
HOLD_LEAK_RESERVE_MARGIN_PCT = 1.0
#: A no-command quarter diverges when the battery energy differs by more than this.
HOLD_BATTERY_THRESHOLD_KWH = 0.1
#: A planned quarter counts for ``daily_not_executed`` from this planned energy.
NOT_EXECUTED_MIN_PLANNED_KWH = 0.1
#: ... and is not executed when the measured energy in the planned direction is
#: below this fraction of the planned energy.
NOT_EXECUTED_FRACTION = 0.5
#: ``gap_reason`` when the SoC path (or the battery) needed for the cap is unknown.
REASON_CAP_UNKNOWN = "cap_unknown"
#: A hold quarter leaks when the battery lost more than this energy (kWh).
HOLD_LEAK_KWH_THRESHOLD = HOLD_BATTERY_THRESHOLD_KWH
#: A no-command quarter diverges when the grid import differs by more than this.
HOLD_IMPORT_THRESHOLD_KWH = 0.1
#: A no-command quarter also diverges when the mean absolute battery power
#: exceeds this: a small but sustained flow can stay below the energy threshold.
#: Self-consume quarters are exempt: normal discharge into the house is judged
#: by the energy gap alone.
HOLD_BATTERY_POWER_THRESHOLD_KW = 0.1
#: Planned action of a self-consume row (same value as ems.execution.translate;
#: insight stays free of imports from the rest of the package).
_ACTION_SELF_CONSUME = "self_consume"
ACTION_HOLD = "hold"
#: Actions of an admitted target (same values as ems.execution.translate).
_ACTION_CHARGE = "charge"
_ACTION_EXPORT = "export"
#: Execution states in which the admitted target is the running quarter's plan
#: (values of const.EXECUTION_STATE_PREPARED / _RUNNING).
_ADMITTED_STATES = ("prepared", "running")
#: Booked as ``planned_action`` while the LP does not steer the battery (own
#: mode, recovery or first-action gate): the plan is shadow only, the native
#: mode decides. Such quarters are never counted as planned holds.
ACTION_NATIVE = "native"
#: Steering values of ``note_steering``.
STEERING_LP = "lp"
STEERING_OWN_MODE = "own_mode"
STEERING_RECOVERY_GATE = "recovery_gate"


#: ``WindowLeak.reason`` codes: a window quarter has no resolved trace yet, or
#: its battery energy is not measured.
REASON_WINDOW_UNRESOLVED = "window_unresolved"
REASON_WINDOW_UNMEASURED = "window_unmeasured"


def _floor(moment: datetime) -> datetime:
    moment = moment.astimezone(UTC)
    return moment.replace(minute=moment.minute // 15 * 15, second=0, microsecond=0)


def _parse(iso: str) -> datetime:
    """An ISO timestamp as an aware datetime (naive input is read as UTC)."""
    moment = datetime.fromisoformat(iso)
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


@dataclass(frozen=True)
class WindowCommanded:
    """Measured discharge of commanded hold quarters; see ``window_commanded``.

    ``quarters`` are ``(quarter_start_iso, kwh_lost, price_eur_kwh)`` (the price
    may be None). When ``complete`` is False they are empty and ``reason``
    names why.
    """

    quarters: tuple[tuple[str, float, float | None], ...]
    complete: bool
    reason: str | None


@dataclass(frozen=True)
class WindowLeak:
    """Measured hold leak of a quarter window; see ``window_leak``.

    ``quarters`` are ``(quarter_start_iso, kwh_lost)`` of the leaking quarters
    (adjusted for over-limit energy), ``excluded_kwh`` the excluded energy.
    When ``complete`` is False they are empty and ``reason`` names why.
    """

    quarters: tuple[tuple[str, float], ...]
    excluded_kwh: float
    complete: bool
    reason: str | None


def admitted_target_for_quarter(
    execution_report: Any, quarter_start: datetime
) -> tuple[str, float] | None:
    """Return the admitted target ``(action, signed AC kWh)`` of a quarter.

    Only while the published execution report is prepared or running, its
    quarter intent is ``grid_charge`` or ``net_export`` and its admitted plan
    holds an executable row starting at ``quarter_start``. Rows carry unsigned
    magnitudes: charge is positive, export negative. None otherwise.
    """
    if not isinstance(execution_report, dict):
        return None
    if execution_report.get("state") not in _ADMITTED_STATES:
        return None
    quarter = execution_report.get("quarter")
    intent = quarter.get("intent") if isinstance(quarter, dict) else None
    if intent == "grid_charge":
        action, sign = _ACTION_CHARGE, 1.0
    elif intent == "net_export":
        action, sign = _ACTION_EXPORT, -1.0
    else:
        return None
    admitted = execution_report.get("admitted_plan")
    rows = admitted.get("rows") if isinstance(admitted, dict) else None
    for row in rows or ():
        if not isinstance(row, dict) or row.get("executable") is not True:
            continue
        try:
            start = datetime.fromisoformat(str(row.get("start")))
            energy = float(row["battery_kwh"])
        except (KeyError, TypeError, ValueError):
            continue
        if start.tzinfo is None:
            continue
        if start == quarter_start:
            # Adding zero turns an exported ``-0.0`` into ``0.0``.
            return action, sign * abs(energy) + 0.0
    return None


@dataclass(frozen=True)
class _PlanRecord:
    """What was planned for one quarter."""

    battery_kwh: float
    no_command: bool = False
    import_kwh: float = 0.0
    day: date | None = None
    action: str | None = None
    #: Import price in EUR/kWh of the quarter (not the export price).
    price: float | None = None
    #: Hold value in EUR/kWh of the plan step of the quarter, when known.
    hold_value_eur_kwh: float | None = None
    #: The executable row's planned fields (diagnostics only).
    grid_export_target_kwh: float | None = None
    row_battery_kwh: float | None = None
    #: Action of the first solve for the quarter and the number of solves
    #: recorded for it (diagnostics only).
    first_action: str | None = None
    solve_count: int = 1
    #: The re-solved LP row's action and AC energy, kept apart from the admitted
    #: target that may be booked as ``action`` / ``battery_kwh`` (diagnostics only).
    lp_row_action: str | None = None
    lp_row_kwh: float | None = None


@dataclass(frozen=True)
class QuarterTrace:
    """One closed quarter: planned battery AC energy versus measured DC energy.

    The measured side (``measured_battery_kwh``) is DC energy at the battery
    terminals; ``executed_basis`` names that basis.
    """

    slot_start: datetime
    planned_battery_kwh: float
    measured_battery_kwh: float | None
    samples: int
    #: Charge positive; only when the live selector published an LP step.
    commanded_battery_kw: float | None = None
    measured_battery_kw: float | None = None
    #: Grid import positive, export negative.
    measured_grid_kw: float | None = None
    first_response_s: float | None = None
    #: Mean absolute battery power from the flow meter (charge plus discharge
    #: energy over the quarter); None when unmeasured.
    mean_abs_battery_kw: float | None = None
    #: The plan row's action for the quarter, when the runner supplied it.
    planned_action: str | None = None
    #: Import price in EUR/kWh used for the quarter.
    price: float | None = None
    #: First and last SoC (percent) sampled in the quarter.
    soc_start_pct: float | None = None
    soc_end_pct: float | None = None
    #: True when a battery command with a power was published for the quarter.
    command_written: bool | None = None
    #: Action of the first solve of the quarter and the number of solves.
    first_planned_action: str | None = None
    plan_solve_count: int | None = None
    #: The last LP solve's row for the quarter; None on rows stored before.
    lp_row_action: str | None = None
    lp_row_kwh: float | None = None
    #: Where the measured battery values come from (``integrated``: the flow
    #: meter's quarter); None when they are not measured.
    measured_source: str | None = None
    #: Why the measured battery values are None: ``pending`` (not resolved
    #: yet), ``no_meter``, ``no_samples`` or ``low_coverage``; None when measured.
    measured_reason: str | None = None
    #: Coverage (0..1) of the meter quarter the values come from, when held.
    measured_coverage: float | None = None
    #: Number of instant grid samples behind ``measured_grid_kw``.
    grid_samples: int | None = None
    #: Why a configured counter delta was not used (``counter_reset`` or
    #: ``counter_missing``); None otherwise.
    counter_reason: str | None = None
    #: Entity id of the sensor that fed the flow meter, and the last value (W)
    #: and time the meter received from it when the quarter resolved; None when
    #: unknown. Reported in the quarter record only when ``measured_reason`` is set.
    source_entity_id: str | None = None
    last_value: float | None = None
    last_value_at: datetime | None = None
    #: Who steered the battery in the quarter (``lp``, ``own_mode`` or
    #: ``recovery_gate``); None when unknown.
    steering: str | None = None
    #: True when the managed reserve's fresh read-back was at or above floor(SoC);
    #: None when unknown.
    battery_held: bool | None = None
    #: Hold value in EUR/kWh of the plan step of the quarter; None when unknown.
    hold_value_eur_kwh: float | None = None
    #: Write floor (percent) of the plan during the quarter; None when unknown.
    reserve_pct: float | None = None
    #: True when any sample in the quarter saw a raised backup reserve; None
    #: when never known.
    hold_active: bool | None = None
    #: Over-limit evidence from the unfloored raw flow meter (evidence only, a
    #: different basis than ``measured_battery_kwh`` when its source is the
    #: counter). ``None`` with ``over_limit_reason`` when unknown, never 0.
    over_limit_samples: int | None = None
    over_limit_discharge_kwh: float | None = None
    over_limit_charge_kwh: float | None = None
    peak_w: float | None = None
    over_limit_reason: str | None = None
    #: Mean healthy EV charger power (kW) and its energy (kW * 0.25 h) over the
    #: quarter; None with ``ev_charger_reason`` when no healthy sample arrived
    #: (never 0 for unknown). Evidence only.
    ev_charger_kw: float | None = None
    ev_charger_kwh: float | None = None
    ev_charger_reason: str | None = None
    #: The executable row's meter export target and battery energy (kWh) of the
    #: quarter, and the ``DISPATCH_LIMIT_*`` reason that last bounded the
    #: setpoint with the value before that clamp (kW). Diagnostics only; None
    #: when unknown, ``dispatch_limit_reason`` None when no clamp applied.
    grid_export_target_kwh: float | None = None
    row_battery_kwh: float | None = None
    dispatch_limit_reason: str | None = None
    dispatch_pre_clamp_kw: float | None = None
    #: Which dispatch path ran last in the quarter (``quarter`` or ``fallback``),
    #: why the run-level fallback was taken, and whether its direction gate
    #: zeroed a planned export. Diagnostics only; None when unknown.
    dispatch_path: str | None = None
    dispatch_fallback_reason: str | None = None
    direction_gate_on_planned_export: bool | None = None

    @property
    def executed_basis(self) -> str | None:
        """``dc`` when the quarter is measured, else ``None``.

        A documented property of the measurement source (the flow meter's
        battery-terminal counters), not derived at runtime and not configured.
        """
        return EXECUTED_BASIS_DC if self.measured_battery_kwh is not None else None


@dataclass(frozen=True)
class UnplannedQuarter:
    """A closed quarter that had flow samples but no plan (wear exposure only)."""

    slot_start: datetime
    #: Mean net battery power from the flow meter, charge positive; None while
    #: pending or when unmeasured (see ``measured_reason``).
    measured_battery_kw: float | None
    samples: int
    measured_reason: str | None = None
    steering: str | None = None
    battery_held: bool | None = None


#: ``adjustment`` codes of a hold quarter's leak evidence.
ADJUSTMENT_APPLIED = "applied"
ADJUSTMENT_COUNTER_BASIS = "counter_basis"
ADJUSTMENT_NO_OVER_LIMIT_DATA = "no_over_limit_data"


def hold_adjustment(
    action: str, trace: QuarterTrace, *, commanded: bool = False
) -> tuple[float, float, str] | None:
    """Adjusted loss of a hold quarter before the threshold test.

    Returns ``(kwh_lost, kwh_excluded, adjustment)``, or None when a gate of
    ``hold_leak_evidence`` (other than the loss threshold) fails.

    Evidence and settlement only, never control. A leak needs a hold plan, no
    written command, no active hold, known reserve, SoC and measured battery
    energy, an (adjusted) loss strictly above HOLD_LEAK_KWH_THRESHOLD and an end
    SoC more than HOLD_LEAK_RESERVE_MARGIN_PCT above the reserve.

    With ``commanded=True`` the command gate flips: the quarter needs a written
    command (``command_written is True``); every other gate is unchanged. That
    is the evidence behind ``hold_discharge_commanded``.

    Only when ``measured_source`` is ``integrated`` and the over-limit
    discharge energy is known is that energy (raw meter, same basis) taken off
    the loss: ``kwh_lost = max(0, loss - over_limit)``; ``kwh_excluded`` is the
    over-limit energy as measured (it may exceed the loss). Otherwise nothing
    is excluded and ``adjustment`` is ``counter_basis`` or
    ``no_over_limit_data``.
    """
    end = trace.soc_end_pct
    kwh = trace.measured_battery_kwh
    if (
        action != ACTION_HOLD
        or trace.command_written is not commanded
        or trace.hold_active is not False
        or trace.reserve_pct is None
        or trace.soc_start_pct is None
        or end is None
        or kwh is None
        or kwh >= 0
        or end - trace.reserve_pct <= HOLD_LEAK_RESERVE_MARGIN_PCT
    ):
        return None
    over = trace.over_limit_discharge_kwh
    if trace.measured_source != "integrated":
        lost, excluded, adjustment = -kwh, 0.0, ADJUSTMENT_COUNTER_BASIS
    elif over is None:
        lost, excluded, adjustment = -kwh, 0.0, ADJUSTMENT_NO_OVER_LIMIT_DATA
    else:
        lost = max(0.0, -kwh - over)
        excluded, adjustment = over, ADJUSTMENT_APPLIED
    return lost, excluded, adjustment


def hold_leak_evidence(
    action: str, trace: QuarterTrace
) -> tuple[float, float, str] | None:
    """Leak of a planned hold quarter as ``(kwh_lost, kwh_excluded, adjustment)``.

    Evidence and settlement only, never control. A leak needs a hold plan, no
    written command, no active hold, known reserve, SoC and measured battery
    energy, an adjusted loss strictly above HOLD_LEAK_KWH_THRESHOLD and an end
    SoC more than HOLD_LEAK_RESERVE_MARGIN_PCT above the reserve.
    """
    found = hold_adjustment(action, trace)
    if found is None or found[0] <= HOLD_LEAK_KWH_THRESHOLD:
        return None
    return found


def hold_leak_kwh(action: str, trace: QuarterTrace) -> float | None:
    """Energy (positive kWh) a planned hold quarter lost, or None if no leak.

    Over-limit energy is already excluded; see ``hold_leak_evidence``.
    """
    found = hold_leak_evidence(action, trace)
    return None if found is None else found[0]


def planned_vs_ceiling(
    traces: Iterable[QuarterTrace],
    ceiling_kw: Callable[[QuarterTrace, str], float | None],
    day: date,
    tz: tzinfo,
    published: Iterable[QuarterTrace] = (),
    spec: BatterySpec | None = None,
) -> dict[str, Any]:
    """Planned battery energy against the power ceiling, per quarter of ``day``.

    ``published`` are the rows of the currently published plan (as traces without
    a measurement, ``soc_start_pct`` the expected start SoC); a row whose slot is
    not a closed trace of ``day`` counts like one (``quarters_above_ceiling`` is
    the rows of the closed quarters and of the published plan above the band).

    ``ceiling_kw(trace, direction)`` gives the ceiling in kW for the quarter
    (direction ``charge`` or ``discharge``) or None when unknown. A quarter is
    listed when its planned energy exceeds ceiling x 0.25 h. Hold leak energy
    comes from ``hold_leak_kwh``. Pure and read only.

    ``planned_kwh_above_ceiling`` is the window total of those quarters capped
    from the SoC path (``window_energy``; ``spec`` is the battery); the plain
    sum stays in ``planned_kwh_above_ceiling_raw``. Without ``spec`` the capped
    value equals the raw sum.
    """
    rows: list[dict[str, Any]] = []
    above: list[QuarterEnergy] = []
    quarters = 0
    planned_total = ceiling_total = excess_total = measured_total = 0.0
    leak_total = excluded_total = 0.0
    closed = [t for t in traces if t.slot_start.astimezone(tz).date() == day]
    seen = {t.slot_start for t in closed}
    ahead = [
        t
        for t in published
        if t.slot_start not in seen and t.slot_start.astimezone(tz).date() == day
    ]
    published_checked = len(ahead)
    for trace in [*closed, *ahead]:
        quarters += trace.slot_start in seen
        planned = trace.planned_battery_kwh
        measured = trace.measured_battery_kwh
        direction = "charge" if planned > 0 else "discharge"
        ceiling = ceiling_kw(trace, direction) if planned else None
        found = hold_leak_evidence(trace.planned_action or "", trace)
        leak_total += found[0] if found else 0.0
        excluded_total += found[1] if found else 0.0
        if measured is not None:
            measured_total += abs(measured)
        if ceiling is None or not planned:
            continue
        ceiling_kwh = ceiling * 0.25
        excess = max(abs(planned) - ceiling_kwh, 0.0)
        if excess <= 0:
            continue
        planned_total += abs(planned)
        above.append(
            QuarterEnergy(
                trace.slot_start,
                planned,
                measured,
                trace.soc_start_pct,
                trace.soc_end_pct,
            )
        )
        ceiling_total += ceiling_kwh
        excess_total += excess
        rows.append(
            {
                "slot_start": trace.slot_start.astimezone(tz).isoformat(),
                "direction": direction,
                "planned_kwh": round(abs(planned), 3),
                "ceiling_kwh": round(ceiling_kwh, 3),
                "excess_kwh": round(excess, 3),
                "measured_kwh": None if measured is None else round(abs(measured), 3),
            }
        )
    capped_total = planned_total
    if spec is not None and above:
        above.sort(key=lambda e: e.slot_start)
        result = window_energy(above, spec)
        capped_total = sum(
            result[k]["planned_capped_kwh"] for k in ("charge", "discharge")
        )
    return {
        "quarters_observed": quarters,
        "quarters_above_ceiling": len(rows),
        "published_rows_checked": published_checked,
        "planned_kwh_above_ceiling": round(capped_total, 3),
        "planned_kwh_above_ceiling_raw": round(planned_total, 3),
        "ceiling_kwh_of_those": round(ceiling_total, 3),
        "excess_kwh": round(excess_total, 3),
        "measured_kwh": round(measured_total, 3),
        "hold_leak_kwh": round(leak_total, 3),
        "hold_leak_kwh_excluded": round(excluded_total, 3),
        "quarters": rows,
    }


def daily_not_executed(
    traces: Iterable[QuarterTrace],
    day: date,
    tz: tzinfo,
    spec: BatterySpec | None = None,
) -> dict[str, Any]:
    """Planned-but-not-executed quarters of one local day, per direction.

    A quarter with ``measured_battery_kwh`` None is ``no_data``, never not
    executed; a quarter planned below ``NOT_EXECUTED_MIN_PLANNED_KWH`` counts
    nowhere. ``gap_kwh`` is the planned total of the not-executed quarters,
    capped from the SoC path (``window_energy``), minus their measured energy in
    the planned direction (DC as is), floored at 0. Without a known cap (no
    ``spec`` or no SoC) it is None with ``gap_reason`` ``cap_unknown`` and never
    falls back to the raw sum; ``gap_raw_kwh`` keeps the raw difference.
    """
    out: dict[str, Any] = {
        "day": day.isoformat(),
        "charge": _blank_gap(),
        "discharge": _blank_gap(),
        "no_data_quarters": 0,
        "min_planned_kwh": NOT_EXECUTED_MIN_PLANNED_KWH,
        "fraction": NOT_EXECUTED_FRACTION,
    }
    missed: dict[bool, list[QuarterEnergy]] = {True: [], False: []}
    done_sum = {True: 0.0, False: 0.0}
    for trace in traces:
        if trace.slot_start.astimezone(tz).date() != day:
            continue
        planned = abs(trace.planned_battery_kwh)
        if planned < NOT_EXECUTED_MIN_PLANNED_KWH:
            continue
        if trace.measured_battery_kwh is None:
            out["no_data_quarters"] += 1
            continue
        sign = 1.0 if trace.planned_battery_kwh > 0 else -1.0
        done = max(0.0, sign * trace.measured_battery_kwh)
        bucket = out["charge" if sign > 0 else "discharge"]
        bucket["planned_quarters"] += 1
        if done < NOT_EXECUTED_FRACTION * planned:
            bucket["not_executed_quarters"] += 1
            bucket["gap_raw_kwh"] = round(bucket["gap_raw_kwh"] + planned - done, 4)
            missed[sign > 0].append(
                QuarterEnergy(
                    trace.slot_start,
                    trace.planned_battery_kwh,
                    trace.measured_battery_kwh,
                    trace.soc_start_pct,
                    trace.soc_end_pct,
                )
            )
            done_sum[sign > 0] += done
    for charge, name in ((True, "charge"), (False, "discharge")):
        bucket = out[name]
        quarters = sorted(missed[charge], key=lambda e: e.slot_start)
        if not quarters:
            continue
        info = window_energy(quarters, spec)[name] if spec is not None else None
        if info is None or info["cap_unknown"]:
            bucket["gap_kwh"] = None
            bucket["gap_reason"] = REASON_CAP_UNKNOWN
            continue
        bucket["gap_kwh"] = round(
            max(info["planned_capped_kwh"] - done_sum[charge], 0.0), 4
        )
    return out


def _blank_gap() -> dict[str, Any]:
    return {
        "planned_quarters": 0,
        "not_executed_quarters": 0,
        "gap_kwh": 0.0,
        "gap_raw_kwh": 0.0,
        "gap_reason": None,
    }


@dataclass
class PlanExecutionTrace:
    """Collects plans and flow samples and keeps a bounded ring of traces."""

    traces: deque[QuarterTrace] = field(default_factory=lambda: deque(maxlen=RING_SIZE))
    _planned: dict[datetime, _PlanRecord] = field(default_factory=dict)
    _slot: datetime | None = None
    _samples: int = 0
    _commands: dict[datetime, tuple[datetime, float]] = field(default_factory=dict)
    _grid_w_sum: float = 0.0
    _grid_n: int = 0
    _response_s: float | None = None
    _soc_first: float | None = None
    _soc_last: float | None = None
    _reserve_pct: float | None = None
    _hold_active: bool | None = None
    #: Local day and zone of the latest plan call (for ``daily_not_executed``).
    _last_day: date | None = None
    _tz: tzinfo = UTC
    #: Battery of the latest quarter (set by the runner); caps window totals.
    battery_spec: BatterySpec | None = None
    #: Per quarter: (sum, count) of healthy EV charger power readings in kW.
    _ev_power: dict[datetime, tuple[float, int]] = field(default_factory=dict)
    #: Per local day: flagged hold-leak quarters (in memory only).
    _hold_leaks: dict[date, list[dict[str, Any]]] = field(default_factory=dict)
    #: Called after a leak quarter was added (the coordinator schedules a save).
    on_leak_added: Callable[[], None] | None = field(
        default=None, repr=False, compare=False
    )
    _hold_commanded: dict[date, list[dict[str, Any]]] = field(default_factory=dict)
    #: Per local day: counters of quarters without a battery command.
    _hold_days: dict[date, dict[str, int]] = field(default_factory=dict)
    #: Per quarter slot: (last clamp reason, pre-clamp kW); see ``note_dispatch``.
    _dispatch: dict[datetime, tuple[str, float | None]] = field(default_factory=dict)
    #: Per quarter slot: (dispatch path, fallback reason, direction-gate-on-
    #: planned-export flag); see ``note_dispatch``.
    _dispatch_path: dict[datetime, tuple[str, str | None, bool | None]] = field(
        default_factory=dict
    )
    #: Plan records of closed no-command quarters awaiting ``resolve``.
    _hold_pending: dict[datetime, _PlanRecord] = field(default_factory=dict)
    #: The last quarter closed without a plan; see ``take_unplanned``.
    last_unplanned: UnplannedQuarter | None = None
    #: Per quarter slot: (steering, battery_held), latest call wins. Kept after
    #: ``close`` so a quarter without a trace still reports it.
    _steering: dict[datetime, tuple[str | None, bool | None]] = field(
        default_factory=dict
    )

    def note_steering(
        self, now: datetime, steering: str | None, battery_held: bool | None
    ) -> None:
        """Record who steers and whether the reserve holds, for the quarter of now."""
        self._steering[_floor(now)] = (
            steering,
            None if battery_held is None else bool(battery_held),
        )
        for old in sorted(self._steering)[:-RING_SIZE]:
            del self._steering[old]

    def steering_of(self, slot_start: datetime) -> tuple[str | None, bool | None]:
        """The noted (steering, battery_held) of a quarter; Nones when none."""
        return self._steering.get(_floor(slot_start), (None, None))

    def take_unplanned(self) -> UnplannedQuarter | None:
        """Return the last unplanned closed quarter once, then ``None``."""
        unplanned, self.last_unplanned = self.last_unplanned, None
        return unplanned

    def note_dispatch(
        self,
        now: datetime,
        limited_by: str | None,
        pre_clamp_kw: float | None,
        *,
        path: str | None = None,
        fallback_reason: str | None = None,
    ) -> None:
        """Remember the clamp that last bounded the setpoint in the quarter of now.

        A tick without a clamp (``none``) leaves an earlier clamp of the quarter
        in place. The reason is truncated and the value kept finite so a row stays
        small. Diagnostics only: nothing here reaches a setpoint or a write.

        ``path`` / ``fallback_reason`` (latest tick wins) and the direction-gate
        flag (sticky true within the quarter) are recorded before the early
        return, so an unclamped quarter carries them too.
        """
        slot = _floor(now)
        if path is not None:
            known = self._dispatch_path.get(slot)
            flag = known[2] if known is not None else None
            record = self._planned.get(slot)
            if record is not None and flag is not True:
                target = record.grid_export_target_kwh
                flag = bool(
                    limited_by == _DIRECTION_GATE and target is not None and target > 0
                )
            self._dispatch_path[slot] = (
                str(path)[:32],
                None if fallback_reason is None else str(fallback_reason)[:32],
                flag,
            )
            for old in sorted(self._dispatch_path)[:-_PLAN_KEEP]:
                del self._dispatch_path[old]
        if not limited_by or limited_by == "none":
            return
        value = None
        if isinstance(pre_clamp_kw, (int, float)) and math.isfinite(pre_clamp_kw):
            value = round(float(pre_clamp_kw), 3)
        self._dispatch[_floor(now)] = (str(limited_by)[:64], value)
        for old in sorted(self._dispatch)[:-_PLAN_KEEP]:
            del self._dispatch[old]

    def command(self, now: datetime, battery_kw: float | None) -> None:
        """Record the battery power (kW, charge positive) published for now."""
        if battery_kw is None:
            return
        slot = _floor(now)
        known = self._commands.get(slot)
        if known is not None and known[1] == battery_kw:
            return
        self._commands[slot] = (now, float(battery_kw))
        if slot == self._slot:
            self._response_s = None
        for old in sorted(self._commands)[:-_PLAN_KEEP]:
            del self._commands[old]

    def plan(
        self,
        slot_start: datetime,
        kwh: float,
        *,
        no_command: bool = False,
        import_kwh: float = 0.0,
        day: date | None = None,
        action: str | None = None,
        price: float | None = None,
        hold_value_eur_kwh: float | None = None,
        tz: tzinfo | None = None,
        grid_export_target_kwh: float | None = None,
        row_battery_kwh: float | None = None,
        lp_row_action: str | None = None,
        lp_row_kwh: float | None = None,
    ) -> None:
        """Record (or replace) the plan of a quarter.

        ``kwh`` is the planned net battery AC energy. ``no_command`` says the
        plan carried no battery command; ``import_kwh`` is the planned grid
        import and ``day`` the local date of the quarter start (UTC date when
        not given). ``action`` is the planned action and ``price`` the import
        price (EUR/kWh) of the quarter; both are optional, as is
        ``hold_value_eur_kwh`` (the plan step's hold value per kWh).
        """
        slot = _floor(slot_start)
        if tz is not None:
            self._tz = tz
        self._last_day = day if day is not None else slot.date()
        previous = self._planned.get(slot)
        self._planned[slot] = _PlanRecord(
            float(kwh),
            bool(no_command),
            float(import_kwh),
            day if day is not None else slot.date(),
            action,
            None if price is None else float(price),
            None if hold_value_eur_kwh is None else float(hold_value_eur_kwh),
            None if grid_export_target_kwh is None else float(grid_export_target_kwh),
            None if row_battery_kwh is None else float(row_battery_kwh),
            (lp_row_action if lp_row_action is not None else action)
            if previous is None
            else previous.first_action,
            1 if previous is None else previous.solve_count + 1,
            lp_row_action,
            None if lp_row_kwh is None else float(lp_row_kwh),
        )
        for old in sorted(self._planned)[:-_PLAN_KEEP]:
            if old != self._slot:
                del self._planned[old]

    def sample(
        self,
        now: datetime,
        charge_w: float | None,
        discharge_w: float | None,
        grid_import_w: float | None = None,
        grid_export_w: float | None = None,
        soc_pct: float | None = None,
        reserve_pct: float | None = None,
        hold_active: bool | None = None,
    ) -> QuarterTrace | None:
        """Add one flow sample; a sample in a new quarter closes the old one.

        Returns the closed (pending) ``QuarterTrace`` when a quarter closed,
        else ``None``; see ``close`` and ``resolve``.
        """
        if charge_w is None and discharge_w is None:
            return None
        closed = self.close(now, soc_end_pct=soc_pct)
        slot = _floor(now)
        net_w = (charge_w or 0.0) - (discharge_w or 0.0)
        if self._slot is None:
            self._slot = slot
        self._samples += 1
        if soc_pct is not None:
            if self._soc_first is None:
                self._soc_first = float(soc_pct)
            self._soc_last = float(soc_pct)
        if reserve_pct is not None:
            self._reserve_pct = float(reserve_pct)
        if hold_active is not None:
            self._hold_active = bool(self._hold_active) or bool(hold_active)
        if grid_import_w is not None or grid_export_w is not None:
            self._grid_w_sum += (grid_import_w or 0.0) - (grid_export_w or 0.0)
            self._grid_n += 1
        command = self._commands.get(slot)
        if command is not None and self._response_s is None and now >= command[0]:
            target = command[1]
            band = max(abs(target) * _RESPONSE_TOLERANCE, _RESPONSE_FLOOR_KW)
            if abs(net_w / 1000.0 - target) <= band:
                self._response_s = (now - max(command[0], slot)).total_seconds()
        return closed

    def ev_sample(self, now: datetime, power_kw: float | None) -> None:
        """Add one healthy EV charger power reading (kW) to its quarter.

        Keyed by the quarter of ``now`` so a reading that arrives before the
        flow sample that closes the previous quarter lands in the right one.
        Unhealthy or unknown readings (None) are never added.
        """
        if power_kw is None or not math.isfinite(power_kw):
            return
        total, count = self._ev_power.get(_floor(now), (0.0, 0))
        self._ev_power[_floor(now)] = (total + float(power_kw), count + 1)
        for old in sorted(self._ev_power)[:-_PLAN_KEEP]:
            del self._ev_power[old]

    def close(
        self, now: datetime, soc_end_pct: float | None = None
    ) -> QuarterTrace | None:
        """Emit the open quarter when ``now`` lies in a later one.

        The emitted trace (and ``last_unplanned``) carries no battery power or
        energy: ``measured_reason`` is ``pending`` until the runner calls
        ``resolve`` with the flow meter's quarter. The instant samples never
        give a battery value and nothing is held forward to the quarter end.
        The hold counters of a no-command quarter wait for ``resolve``.

        ``soc_end_pct`` is the SoC at the quarter boundary (the sample that
        opens the next quarter); without it the last SoC inside the quarter
        is the end point.
        """
        if self._slot is None or _floor(now) <= self._slot:
            return None
        slot = self._slot
        ev_total, ev_count = self._ev_power.pop(slot, (0.0, 0))
        record = self._planned.pop(slot, None)
        planned = None if record is None else record.battery_kwh
        trace = None
        self.last_unplanned = None
        steering, battery_held = self.steering_of(slot)
        clamp = self._dispatch.pop(slot, None)
        path_note = self._dispatch_path.pop(slot, None)
        if planned is None and self._samples >= 1:
            self.last_unplanned = UnplannedQuarter(
                slot, None, self._samples, REASON_PENDING, steering, battery_held
            )
        if planned is not None:
            ev_kw = ev_total / ev_count if ev_count else None
            command = self._commands.get(slot)
            trace = QuarterTrace(
                slot,
                planned,
                None,
                self._samples,
                commanded_battery_kw=command[1] if command else None,
                measured_grid_kw=(
                    self._grid_w_sum / self._grid_n / 1000.0 if self._grid_n else None
                ),
                grid_samples=self._grid_n,
                first_response_s=self._response_s if command else None,
                planned_action=None if record is None else record.action,
                price=None if record is None else record.price,
                soc_start_pct=self._soc_first,
                soc_end_pct=(
                    self._soc_last if soc_end_pct is None else float(soc_end_pct)
                ),
                command_written=command is not None,
                first_planned_action=None if record is None else record.first_action,
                plan_solve_count=None if record is None else record.solve_count,
                lp_row_action=None if record is None else record.lp_row_action,
                lp_row_kwh=None if record is None else record.lp_row_kwh,
                measured_reason=REASON_PENDING,
                steering=steering,
                battery_held=battery_held,
                hold_value_eur_kwh=(
                    None if record is None else record.hold_value_eur_kwh
                ),
                reserve_pct=self._reserve_pct,
                hold_active=self._hold_active,
                ev_charger_kw=ev_kw,
                ev_charger_kwh=None if ev_kw is None else ev_kw * 0.25,
                ev_charger_reason=None if ev_kw is not None else "no_samples",
                grid_export_target_kwh=(
                    None if record is None else record.grid_export_target_kwh
                ),
                row_battery_kwh=None if record is None else record.row_battery_kwh,
                dispatch_limit_reason=None if clamp is None else clamp[0],
                dispatch_pre_clamp_kw=None if clamp is None else clamp[1],
                dispatch_path=None if path_note is None else path_note[0],
                dispatch_fallback_reason=(None if path_note is None else path_note[1]),
                direction_gate_on_planned_export=(
                    None if path_note is None else path_note[2]
                ),
            )
            self.traces.append(trace)
            if (
                record is not None
                and record.no_command
                and record.action != ACTION_NATIVE
            ):
                self._hold_pending[slot] = record
                for old in sorted(self._hold_pending)[:-_PLAN_KEEP]:
                    del self._hold_pending[old]
        self._commands.pop(slot, None)
        self._grid_w_sum = 0.0
        self._grid_n = 0
        self._response_s = None
        self._soc_first = None
        self._soc_last = None
        self._reserve_pct = None
        self._hold_active = None
        self._slot = None
        self._samples = 0
        return trace

    def resolve(
        self,
        slot_start: datetime,
        kw: float | None,
        kwh: float | None,
        source: str | None,
        reason: str | None,
        coverage: float | None,
        abs_kw: float | None = None,
        counter_reason: str | None = None,
        source_info: tuple[str | None, float | None, datetime | None] | None = None,
        over_limit: tuple[
            int | None, float | None, float | None, float | None, str | None
        ]
        | None = None,
    ) -> QuarterTrace | None:
        """Fill in the resolved battery values of a closed quarter.

        Replaces the ring entry of ``slot_start`` and then counts a pending
        no-command quarter, so the hold counters and ``summary`` read the
        resolved value. ``abs_kw`` is the mean absolute battery power (charge
        plus discharge over the quarter). Returns the corrected trace, or
        ``None`` when the ring no longer holds the quarter. ``source_info`` is
        the flow meter's ``(entity_id, last_value, last_value_at)``.
        ``over_limit`` is ``(samples, discharge_kwh, charge_kwh, peak_w,
        reason)`` of the raw meter (evidence only).
        """
        samples, over_dis, over_chg, peak, over_reason = over_limit or (
            None,
            None,
            None,
            None,
            None,
        )
        slot = _floor(slot_start)
        entity_id, last_value, last_value_at = source_info or (None, None, None)
        corrected = None
        for i, trace in enumerate(self.traces):
            if trace.slot_start == slot:
                corrected = replace(
                    trace,
                    measured_battery_kw=kw,
                    measured_battery_kwh=kwh,
                    mean_abs_battery_kw=abs_kw,
                    measured_source=source,
                    measured_reason=reason,
                    measured_coverage=coverage,
                    counter_reason=counter_reason,
                    source_entity_id=entity_id,
                    last_value=last_value,
                    last_value_at=last_value_at,
                    over_limit_samples=samples,
                    over_limit_discharge_kwh=over_dis,
                    over_limit_charge_kwh=over_chg,
                    peak_w=peak,
                    over_limit_reason=over_reason,
                )
                self.traces[i] = corrected
                break
        record = self._hold_pending.pop(slot, None)
        if corrected is not None and record is not None:
            self._count_hold(record, corrected)
        if corrected is not None:
            self._count_hold_commanded(corrected)
        return corrected

    def _count_hold_commanded(self, trace: QuarterTrace) -> None:
        """Record a hold quarter that discharged although a command was written.

        Evidence only; separate from ``hold_leak`` (no command) and never
        pending: it works from the closed trace and its ``planned_action``.
        """
        found = hold_adjustment(trace.planned_action or "", trace, commanded=True)
        if found is None or found[0] <= HOLD_LEAK_KWH_THRESHOLD:
            return
        lost, excluded, adjustment = found
        try:
            day = trace.slot_start.astimezone(self._tz).date()
        except (AttributeError, TypeError, ValueError):
            day = trace.slot_start.date()
        quarters = self._hold_commanded.setdefault(day, [])
        quarters.append(
            {
                "quarter_start": trace.slot_start.isoformat(),
                "kwh_lost": round(lost, 4),
                "kwh_excluded": round(excluded, 4),
                "adjustment": adjustment,
                "price_eur_kwh": trace.price,
                "soc_start_pct": trace.soc_start_pct,
                "soc_end_pct": trace.soc_end_pct,
            }
        )
        del quarters[:-96]
        for old in sorted(self._hold_commanded)[:-HOLD_DAYS_KEEP]:
            del self._hold_commanded[old]

    def _count_hold(self, record: _PlanRecord, trace: QuarterTrace) -> None:
        """Count one closed no-command quarter on its local day."""
        day = record.day if record.day is not None else trace.slot_start.date()
        counts = self._hold_days.setdefault(
            day,
            {
                "quarters": 0,
                "battery_divergent_quarters": 0,
                "import_divergent_quarters": 0,
                "unmeasured_quarters": 0,
            },
        )
        counts["quarters"] += 1
        if trace.measured_battery_kwh is None or trace.measured_grid_kw is None:
            # A counter that cannot be evaluated is never divergent.
            counts["unmeasured_quarters"] += 1
        if trace.measured_battery_kwh is not None:
            gap = abs(trace.measured_battery_kwh - trace.planned_battery_kwh)
            sustained = (
                record.action != _ACTION_SELF_CONSUME
                and trace.mean_abs_battery_kw is not None
                and trace.mean_abs_battery_kw > HOLD_BATTERY_POWER_THRESHOLD_KW
            )
            if gap > HOLD_BATTERY_THRESHOLD_KWH or sustained:
                counts["battery_divergent_quarters"] += 1
        if trace.measured_grid_kw is not None:
            measured_import = (
                max(0.0, trace.measured_grid_kw) * QUARTER.total_seconds() / 3600.0
            )
            if abs(measured_import - record.import_kwh) > HOLD_IMPORT_THRESHOLD_KWH:
                counts["import_divergent_quarters"] += 1
        for old in sorted(self._hold_days)[:-HOLD_DAYS_KEEP]:
            del self._hold_days[old]
        self._count_hold_leak(day, record, trace)

    def _count_hold_leak(
        self, day: date, record: _PlanRecord, trace: QuarterTrace
    ) -> None:
        """Flag a hold quarter that lost battery energy with no command or raise."""
        found = hold_leak_evidence(record.action, trace)
        if found is None:
            return
        lost, excluded, adjustment = found
        start, end = trace.soc_start_pct, trace.soc_end_pct
        quarters = self._hold_leaks.setdefault(day, [])
        quarters.append(
            {
                "quarter_start": trace.slot_start.isoformat(),
                "kwh_lost": round(lost, 4),
                "kwh_excluded": round(excluded, 4),
                "adjustment": adjustment,
                "price_eur_kwh": trace.price,
                "soc_start_pct": start,
                "soc_end_pct": end,
            }
        )
        del quarters[:-96]
        for old in sorted(self._hold_leaks)[:-HOLD_DAYS_KEEP]:
            del self._hold_leaks[old]
        if self.on_leak_added is not None:
            # Record-only: a failed save must never touch the trace.
            with contextlib.suppress(Exception):
                self.on_leak_added()

    def export_leaks(self) -> dict[str, Any]:
        """JSON-safe payload of the flagged leak quarters (ISO date keys)."""
        return {
            "version": HOLD_LEAK_STORE_VERSION,
            "leaks": {
                d.isoformat(): [dict(q) for q in qs]
                for d, qs in sorted(self._hold_leaks.items())
            },
        }

    def restore_leaks(self, data: Any) -> None:
        """Load a payload of ``export_leaks``; malformed parts are dropped."""
        if not isinstance(data, dict) or data.get("version") != HOLD_LEAK_STORE_VERSION:
            return
        leaks = data.get("leaks")
        if not isinstance(leaks, dict):
            return
        restored: dict[date, list[dict[str, Any]]] = {}
        for key, quarters in leaks.items():
            try:
                day = date.fromisoformat(key)
            except (TypeError, ValueError):
                continue
            if not isinstance(quarters, list):
                continue
            good = [
                dict(q)
                for q in quarters
                if isinstance(q, dict)
                and isinstance(q.get("quarter_start"), str)
                and all(
                    isinstance(q.get(f), (int, float)) and q.get(f) is not True
                    for f in ("kwh_lost", "kwh_excluded")
                )
                and "adjustment" in q
            ]
            if good:
                restored[day] = good[-96:]
        for old in sorted(restored)[:-HOLD_DAYS_KEEP]:
            del restored[old]
        self._hold_leaks = restored

    def hold_leak(self) -> dict[str, Any]:
        """Per-day flagged hold-leak quarters; see QUARTER_WATCH_FIELDS."""
        return {
            "days": {
                d.isoformat(): {
                    "quarters": [dict(q) for q in qs],
                    "count": len(qs),
                    "kwh_lost_total": round(sum(q["kwh_lost"] for q in qs), 4),
                    "kwh_excluded_total": round(sum(q["kwh_excluded"] for q in qs), 4),
                    "quarters_adjusted": sum(
                        1 for q in qs if q["adjustment"] == ADJUSTMENT_APPLIED
                    ),
                }
                for d, qs in sorted(self._hold_leaks.items())
            },
            "kwh_threshold": HOLD_LEAK_KWH_THRESHOLD,
            "reserve_margin_pct": HOLD_LEAK_RESERVE_MARGIN_PCT,
        }

    def window_leak(self, start_iso: str, end_iso: str) -> WindowLeak:
        """Measured hold leak of the quarters in [``start_iso``, ``end_iso``).

        Flattens the leaks of all days, so a window over midnight works. The
        result is complete only when every quarter of the window has a trace with
        a measured battery value; a measured quarter without a flagged leak counts
        as 0. Otherwise ``reason`` is ``window_unresolved`` (a quarter has no
        trace yet or is still pending) or ``window_unmeasured``. Never raises.
        """
        slots, reason = self._window_slots(start_iso, end_iso)
        if reason is not None:
            return WindowLeak((), 0.0, False, reason)
        wanted = set(slots)
        leaks: list[tuple[str, float]] = []
        excluded = 0.0
        for quarters in self._hold_leaks.values():
            for q in quarters:
                try:
                    when = _parse(q["quarter_start"])
                except (KeyError, TypeError, ValueError):
                    continue
                if when in wanted:
                    leaks.append(
                        (when.astimezone(UTC).isoformat(), float(q["kwh_lost"]))
                    )
                    excluded += float(q["kwh_excluded"])
        leaks.sort()
        return WindowLeak(tuple(leaks), round(excluded, 4), True, None)

    def _window_slots(
        self, start_iso: str, end_iso: str
    ) -> tuple[list[datetime], str | None]:
        """Quarters of [start, end) and why the window is not complete (or None)."""
        try:
            start, end = _floor(_parse(start_iso)), _floor(_parse(end_iso))
        except (TypeError, ValueError):
            return [], REASON_WINDOW_UNRESOLVED
        slots = []
        slot = start
        while slot < end and len(slots) <= RING_SIZE:
            slots.append(slot)
            slot += QUARTER
        if not slots:
            return [], REASON_WINDOW_UNRESOLVED
        by_slot = {t.slot_start: t for t in self.traces}
        reason = None
        for slot in slots:
            trace = by_slot.get(slot)
            if trace is None or trace.measured_reason == REASON_PENDING:
                return slots, REASON_WINDOW_UNRESOLVED
            if trace.measured_battery_kwh is None:
                reason = REASON_WINDOW_UNMEASURED
        return slots, reason

    def hold_discharge_commanded(self) -> dict[str, Any]:
        """Per-day hold-planned quarters that discharged despite a written command."""
        return {
            "days": {
                d.isoformat(): {
                    "quarters": [dict(q) for q in qs],
                    "count": len(qs),
                    "kwh_lost_total": round(sum(q["kwh_lost"] for q in qs), 4),
                    "kwh_excluded_total": round(sum(q["kwh_excluded"] for q in qs), 4),
                }
                for d, qs in sorted(self._hold_commanded.items())
            },
            "kwh_threshold": HOLD_LEAK_KWH_THRESHOLD,
            "reserve_margin_pct": HOLD_LEAK_RESERVE_MARGIN_PCT,
        }

    def window_commanded(self, start_iso: str, end_iso: str) -> WindowCommanded:
        """Commanded-discharge quarters in [``start_iso``, ``end_iso``).

        Same completeness rule as ``window_leak``: complete only when every
        quarter has a measured trace; a measured quarter without a record counts
        as 0. Never raises.
        """
        slots, reason = self._window_slots(start_iso, end_iso)
        if reason is not None:
            return WindowCommanded((), False, reason)
        wanted = set(slots)
        found: list[tuple[str, float, float | None]] = []
        for quarters in self._hold_commanded.values():
            for q in quarters:
                try:
                    when = _parse(q["quarter_start"])
                except (KeyError, TypeError, ValueError):
                    continue
                if when in wanted:
                    price = q.get("price_eur_kwh")
                    found.append(
                        (
                            when.astimezone(UTC).isoformat(),
                            float(q["kwh_lost"]),
                            None if price is None else float(price),
                        )
                    )
        found.sort(key=lambda x: x[0])
        return WindowCommanded(tuple(found), True, None)

    def hold_divergence(self) -> dict[str, Any]:
        """Per-day counters of no-command quarters; see QUARTER_WATCH_FIELDS."""
        return {
            "days": {
                d.isoformat(): dict(c) for d, c in sorted(self._hold_days.items())
            },
            "battery_threshold_kwh": HOLD_BATTERY_THRESHOLD_KWH,
            "import_threshold_kwh": HOLD_IMPORT_THRESHOLD_KWH,
            "battery_power_threshold_kw": HOLD_BATTERY_POWER_THRESHOLD_KW,
        }

    def daily_not_executed(self) -> dict[str, Any] | None:
        """``daily_not_executed`` of the day of the latest plan; None before any."""
        if self._last_day is None:
            return None
        return daily_not_executed(
            self.traces, self._last_day, self._tz, self.battery_spec
        )

    def summary(self) -> dict[str, Any]:
        """Aggregates over the ring; numbers only."""
        measured = [
            t.measured_battery_kwh - t.planned_battery_kwh
            for t in self.traces
            if t.measured_battery_kwh is not None
        ]
        n = len(measured)
        errors = [
            abs(t.measured_battery_kw - t.commanded_battery_kw)
            for t in self.traces
            if t.measured_battery_kw is not None and t.commanded_battery_kw is not None
        ]
        grid = [
            t.measured_grid_kw for t in self.traces if t.measured_grid_kw is not None
        ]
        responses = [
            t.first_response_s for t in self.traces if t.first_response_s is not None
        ]
        return {
            "quarters": len(self.traces),
            # Per-quarter means: never multiply them into a window total.
            "mean_basis": "per_quarter",
            "mean_abs_deviation_kwh": sum(abs(d) for d in measured) / n if n else 0.0,
            "mean_signed_bias_kwh": sum(measured) / n if n else 0.0,
            "unmeasured_quarters": len(self.traces) - n,
            "mean_abs_power_error_kw": sum(errors) / len(errors) if errors else None,
            "mean_grid_kw": sum(grid) / len(grid) if grid else None,
            "median_first_response_s": median(responses) if responses else None,
            "executed_basis": EXECUTED_BASIS_DC if n else None,
            "hold_divergence": self.hold_divergence(),
            "hold_leak": self.hold_leak(),
            "hold_discharge_commanded": self.hold_discharge_commanded(),
            "daily_not_executed": self.daily_not_executed(),
        }
