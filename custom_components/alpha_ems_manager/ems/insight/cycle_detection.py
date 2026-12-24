"""Detection of battery charge cycles from the measured flow (pure).

A cycle is a charge followed by a discharge of the stored energy. It starts
with the first charging sample (or the first discharging sample when the
charge happened before the detector had data: then ``charged_kwh`` is
``None``, never 0) and ends when the discharge is over: charging resumes after
a discharge of at least ``MIN_DISCHARGE_KWH``, or the battery stays idle for
``IDLE_CLOSE_SECONDS`` after discharging. Charging again before any real
discharge belongs to the same cycle.

The detector is a small immutable state that the caller feeds one sample at a
time (``feed``); it integrates energy itself (held value, a gap beyond
``MAX_SAMPLE_GAP_SECONDS`` invents no energy). The state survives a day
boundary unchanged: a cycle still open at midnight is carried over and closes
later, and the caller books it on the day of its ``end``. ``carry_to_dict`` and
``carry_from_dict`` give the plain form that is stored with the day row.

No I/O, no Home Assistant, never raises on bad samples (they are skipped).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Final

from .battery_inventory_buckets import BucketState
from .cycle_settlement import settle_cycle

#: Power magnitude (W) below which the battery counts as idle.
IDLE_POWER_W: Final = 20.0
#: A discharge below this energy is noise, not the end of a cycle's charge.
MIN_DISCHARGE_KWH: Final = 0.05
#: A cycle with less charged and discharged energy than this is dropped.
MIN_CYCLE_KWH: Final = 0.05
#: Idle time after a discharge that closes the cycle.
IDLE_CLOSE_SECONDS: Final = 1800.0
#: Longest gap between two samples that is integrated.
MAX_SAMPLE_GAP_SECONDS: Final = 900.0

PHASE_CHARGE: Final = "charge"
PHASE_DISCHARGE: Final = "discharge"

_J_PER_KWH_S: Final = 3_600_000.0


@dataclass(frozen=True)
class CycleState:
    """The open cycle (or nothing) and the previous sample."""

    phase: str | None = None
    start: str | None = None
    charged_kwh: float | None = None
    discharged_kwh: float = 0.0
    #: ISO time of the last discharging sample of the open cycle.
    last_discharge: str | None = None
    #: Idle seconds seen since that discharge.
    idle_seconds: float = 0.0
    #: Seconds spent between the end of charging and the start of discharging.
    hold_seconds: float = 0.0
    last_ts: str | None = None
    last_power_w: float | None = None


@dataclass(frozen=True)
class Cycle:
    """One closed cycle."""

    start: str
    end: str
    charged_kwh: float | None
    discharged_kwh: float
    hold_hours: float


def _num(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    out = float(value)
    return out if math.isfinite(out) else None


def _parse(value: str | None) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _close(state: CycleState) -> Cycle | None:
    end = state.last_discharge
    if state.start is None or end is None:
        return None
    charged = state.charged_kwh or 0.0
    if state.discharged_kwh < MIN_CYCLE_KWH and charged < MIN_CYCLE_KWH:
        return None
    return Cycle(
        start=state.start,
        end=end,
        charged_kwh=state.charged_kwh,
        discharged_kwh=state.discharged_kwh,
        hold_hours=state.hold_seconds / 3600.0,
    )


def _fresh(ts: str, power_w: float | None) -> CycleState:
    return CycleState(last_ts=ts, last_power_w=power_w)


def feed(
    state: CycleState, moment: datetime, power_w: float | None
) -> tuple[CycleState, list[Cycle]]:
    """Feed one sample (``power_w`` positive while charging).

    Returns the new state and the cycles this sample closed (usually none). The
    energy since the previous sample is booked at the previous sample's power.
    """
    ts = moment.isoformat()
    power = _num(power_w)
    if power is None:
        # No reading: keep the cycle, forget the sample so no gap is integrated.
        return replace(state, last_ts=None, last_power_w=None), []
    done: list[Cycle] = []
    prev_ts = _parse(state.last_ts)
    prev_power = state.last_power_w
    dt = 0.0
    if prev_ts is not None and prev_power is not None:
        try:
            dt = (moment - prev_ts).total_seconds()
        except TypeError:
            dt = 0.0
        if dt < 0 or dt > MAX_SAMPLE_GAP_SECONDS:
            dt = 0.0
    kwh = abs(prev_power or 0.0) * dt / _J_PER_KWH_S
    prev_kind = _kind(prev_power)
    cur = state

    # Book the interval that just ended (it ran at the previous power).
    if dt > 0 and prev_kind == PHASE_CHARGE:
        cur = _book_charge(cur, state.last_ts or ts, kwh)
    elif dt > 0 and prev_kind == PHASE_DISCHARGE:
        cur = _book_discharge(cur, ts, kwh)
    elif dt > 0 and cur.phase is not None:
        if cur.phase == PHASE_DISCHARGE:
            cur = replace(cur, idle_seconds=cur.idle_seconds + dt)
        else:
            cur = replace(cur, hold_seconds=cur.hold_seconds + dt)

    # Close on a long idle after a discharge.
    if cur.phase == PHASE_DISCHARGE and cur.idle_seconds >= IDLE_CLOSE_SECONDS:
        closed = _close(cur)
        if closed is not None:
            done.append(closed)
        cur = CycleState()

    kind = _kind(power)
    if kind == PHASE_CHARGE:
        if cur.phase == PHASE_DISCHARGE and cur.discharged_kwh >= MIN_DISCHARGE_KWH:
            closed = _close(cur)
            if closed is not None:
                done.append(closed)
            cur = CycleState()
        if cur.phase is None:
            cur = CycleState(phase=PHASE_CHARGE, start=ts, charged_kwh=0.0)
        elif cur.phase == PHASE_DISCHARGE:
            # A tiny discharge: back to charging inside the same cycle.
            cur = replace(cur, phase=PHASE_CHARGE, idle_seconds=0.0)
    elif kind == PHASE_DISCHARGE:
        if cur.phase is None:
            # The charge happened before we saw it: charged energy is unknown.
            cur = CycleState(phase=PHASE_DISCHARGE, start=ts, charged_kwh=None)
        elif cur.phase == PHASE_CHARGE:
            cur = replace(cur, phase=PHASE_DISCHARGE, idle_seconds=0.0)
        cur = replace(cur, last_discharge=ts, idle_seconds=0.0)
    return replace(cur, last_ts=ts, last_power_w=power), done


def _kind(power: float | None) -> str | None:
    if power is None or abs(power) <= IDLE_POWER_W:
        return None
    return PHASE_CHARGE if power > 0 else PHASE_DISCHARGE


def _book_charge(state: CycleState, _ts: str, kwh: float) -> CycleState:
    if state.phase is None:
        return state
    return replace(state, charged_kwh=(state.charged_kwh or 0.0) + kwh)


def _book_discharge(state: CycleState, ts: str, kwh: float) -> CycleState:
    if state.phase is None:
        return state
    return replace(state, discharged_kwh=state.discharged_kwh + kwh, last_discharge=ts)


def carry_to_dict(state: CycleState) -> dict[str, Any] | None:
    """The open cycle as a plain dict (``None`` when no cycle is open)."""
    if state.phase is None:
        return None
    return {
        "phase": state.phase,
        "start": state.start,
        "charged_kwh": state.charged_kwh,
        "discharged_kwh": state.discharged_kwh,
        "last_discharge": state.last_discharge,
        "idle_seconds": state.idle_seconds,
        "hold_seconds": state.hold_seconds,
    }


def carry_from_dict(raw: Any) -> CycleState:
    """Rebuild the open cycle from ``carry_to_dict``; anything else is empty."""
    if not isinstance(raw, Mapping):
        return CycleState()
    phase = raw.get("phase")
    start = raw.get("start")
    if phase not in (PHASE_CHARGE, PHASE_DISCHARGE) or _parse(start) is None:
        return CycleState()
    last = raw.get("last_discharge")
    return CycleState(
        phase=phase,
        start=start,
        charged_kwh=_num(raw.get("charged_kwh")),
        discharged_kwh=_num(raw.get("discharged_kwh")) or 0.0,
        last_discharge=last if _parse(last) is not None else None,
        idle_seconds=_num(raw.get("idle_seconds")) or 0.0,
        hold_seconds=_num(raw.get("hold_seconds")) or 0.0,
    )


def cycle_to_dict(cycle: Cycle, net_yield_eur: float | None, reason: str | None):
    """One closed cycle with its settled net yield, as stored in the day row."""
    return {
        "start": cycle.start,
        "end": cycle.end,
        "charged_kwh": cycle.charged_kwh,
        "discharged_kwh": cycle.discharged_kwh,
        "hold_hours": cycle.hold_hours,
        "net_yield_eur": net_yield_eur,
        "net_yield_reason": reason,
    }


#: Reason of a cycle whose bucket inventory was not captured at discharge start.
REASON_INVENTORY_NOT_TRACKED: Final = "inventory_not_tracked"


def settle_detected_cycle(
    cycle: Cycle,
    buckets: BucketState | None,
    discharge_price_eur_kwh: float | None,
    round_trip_efficiency_percent: float | None,
    standby_kw: float | None,
    wear_eur_per_dc_kwh: float | None,
) -> tuple[float | None, str | None]:
    """Net yield (EUR) of a closed cycle and its reason when unknown.

    ``buckets`` is the inventory as it stood when the discharge began (the
    caller captures it then; ``settle_cycle`` draws from it without changing
    it). ``None`` means it was not captured: the yield is ``None`` with a
    reason, never 0. Every other missing input is handled by ``settle_cycle``.
    """
    state = buckets or BucketState(unknown_reason=REASON_INVENTORY_NOT_TRACKED)
    result = settle_cycle(
        state,
        cycle.discharged_kwh,
        discharge_price_eur_kwh,
        round_trip_efficiency_percent,
        standby_kw,
        cycle.hold_hours,
        wear_eur_per_dc_kwh,
    )
    return result.net_yield_eur, result.net_yield_reason
