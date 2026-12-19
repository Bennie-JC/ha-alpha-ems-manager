"""Decide whether a plan hold is executed for real or modelled as self_consume.

Pure: no Home Assistant import, no I/O, no clock. The caller maps live state to
plain values. An explicit ``hold`` row above the floor margin is written as
mode 2 with power 0 when the preconditions hold (the runner then keeps the
quarter at 0 kW in the plan too). This function says whether the hold can be
written safely now or the plan must be modelled as ``self_consume``; the plan
then carries ``HOLD_NOT_EXECUTABLE`` in its reasons. ``decide_lp_floor_hold``
stays the only decision for a hold at or below the floor margin.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any

from ...const import (
    FLOOR_ENFORCE_BUSY,
    FLOOR_ENFORCE_INVERTER_GUARDS,
    FLOOR_ENFORCE_NO_FLOOR,
    FLOOR_ENFORCE_NO_READBACK,
    FLOOR_ENFORCE_NOT_LIVE,
    FLOOR_ENFORCE_NOT_OWNED,
    FLOOR_ENFORCE_OUTAGE,
    FLOOR_ENFORCE_WRITTEN,
)

DECISION_WRITE_HOLD = "write_hold"
DECISION_MODEL_SELF_CONSUME = "model_self_consume"
DECISION_NOT_APPLICABLE = "not_applicable"

REASON_NOT_A_HOLD = "not_a_hold"
# Plan-side reason (a value of the held plan's ``reasons`` dict) for a hold
# modelled as self-consumption because it cannot be executed now.
HOLD_NOT_EXECUTABLE = "hold_not_executable"

# An executed hold counts as held when the mean read-back battery power stays
# within this many watts of zero: above the noise of a battery at rest, well
# below a 1 kW house deficit.
HOLD_HELD_MAX_ABS_W = 300.0
# Most executed hold quarters kept in memory for the diagnostics.
HOLD_EXECUTION_KEEP = 96
# The written hold command: dispatch mode 2 with power 0.
HOLD_WRITTEN_MODE = 2
HOLD_WRITTEN_POWER_W = 0
# The PV-storing hold: dispatch mode 1 (PV-only charge) with power 0.
HOLD_PV_STORE_MODE = 1


@dataclass(frozen=True)
class HoldExecutionDecision:
    decision: str
    reason: str

    @property
    def write(self) -> bool:
        return self.decision == DECISION_WRITE_HOLD


@dataclass(frozen=True)
class HoldExecutionRecord:
    """The decision for one plan quarter.

    ``quarter_start`` is the ISO UTC start of the plan quarter (the ``start``
    format of ``lp_series_rows``). It is the only expiry key: a consumer
    ignores a record whose ``quarter_start`` differs from the row it reads.
    """

    quarter_start: str
    decision: str
    reason: str


def _model(reason: str) -> HoldExecutionDecision:
    return HoldExecutionDecision(DECISION_MODEL_SELF_CONSUME, reason)


def decide_hold_execution(
    *,
    row_is_hold: bool,
    control_mode_active: bool,
    readback_fresh: bool,
    inverter_cutoff_known: bool,
    run_in_progress: bool,
    dispatch_foreign: bool,
    floor_percent: float | None,
    outage_active: bool = False,
    inverter_guards: bool = False,
) -> HoldExecutionDecision:
    """Evaluation order: not a hold, outage active, not live, no read-back,
    cutoff unknown (or pending), the inverter guards the reserve, foreign
    dispatch, run in progress, no floor."""
    if not row_is_hold:
        return HoldExecutionDecision(DECISION_NOT_APPLICABLE, REASON_NOT_A_HOLD)
    if outage_active:
        return _model(FLOOR_ENFORCE_OUTAGE)
    if not control_mode_active:
        return _model(FLOOR_ENFORCE_NOT_LIVE)
    if not readback_fresh:
        return _model(FLOOR_ENFORCE_NO_READBACK)
    if not inverter_cutoff_known:
        return _model(FLOOR_ENFORCE_NO_READBACK)
    if inverter_guards:
        # One guard, never both: the inverter's reserve holds, no EMS hold.
        return _model(FLOOR_ENFORCE_INVERTER_GUARDS)
    if dispatch_foreign:
        return _model(FLOOR_ENFORCE_NOT_OWNED)
    if run_in_progress:
        return _model(FLOOR_ENFORCE_BUSY)
    if floor_percent is None or floor_percent <= 0:
        return _model(FLOOR_ENFORCE_NO_FLOOR)
    return HoldExecutionDecision(DECISION_WRITE_HOLD, FLOOR_ENFORCE_WRITTEN)


def hold_is_held(
    readback_battery_power_w: float | None, mode: int = HOLD_WRITTEN_MODE
) -> bool | None:
    """Return whether the read-back shows the battery held; ``None`` if unread.

    Power is charge minus discharge (charging positive). Mode 2 pins the battery
    at rest, so any deviation beyond the noise band fails. Mode 1 (the PV-storing
    hold) charges from PV by design: only a discharge beyond the band fails.
    """
    if readback_battery_power_w is None:
        return None
    if mode == HOLD_PV_STORE_MODE:
        return readback_battery_power_w >= -HOLD_HELD_MAX_ABS_W
    return abs(readback_battery_power_w) <= HOLD_HELD_MAX_ABS_W


class HoldQuarterLog:
    """Ring buffer of executed explicit hold quarters (diagnostics only).

    ``observe`` is fed once per tick with the read-back of that tick; the entry
    of a quarter is closed when the quarter changes or the hold ends. Nothing is
    inferred: a quarter without a power read-back reports null and ``held``
    null. Not persisted.
    """

    def __init__(self, keep: int = HOLD_EXECUTION_KEEP) -> None:
        self._entries: deque[dict[str, Any]] = deque(maxlen=keep)
        self._open: dict[str, Any] | None = None

    def observe(
        self,
        quarter_start: str | None,
        *,
        written_cutoff_pct: float | None = None,
        power_w: float | None = None,
        soc_pct: float | None = None,
        mode: int | None = None,
    ) -> None:
        """Record one tick; ``quarter_start`` None means no executed hold now.

        ``mode`` is the dispatch mode actually written (default: mode 2).
        """
        if self._open is not None and self._open["quarter_start"] != quarter_start:
            # A quarter change closes the old quarter at the opening SoC of the
            # new one; when the hold ends there is no such point.
            self.close(soc_pct if quarter_start is not None else None)
        if quarter_start is None:
            return
        cur = self._open
        if cur is None:
            cur = self._open = {
                "quarter_start": quarter_start,
                "cutoff": written_cutoff_pct,
                "mode": HOLD_WRITTEN_MODE,
                "powers": [],
                "soc_start": soc_pct,
                "soc_end": soc_pct,
            }
        if written_cutoff_pct is not None:
            cur["cutoff"] = written_cutoff_pct
        if mode is not None:
            cur["mode"] = mode
        if power_w is not None:
            cur["powers"].append(power_w)
        if soc_pct is not None:
            if cur["soc_start"] is None:
                cur["soc_start"] = soc_pct
            cur["soc_end"] = soc_pct

    def close(self, soc_end_pct: float | None = None) -> None:
        """Close the open quarter into the buffer.

        ``soc_end_pct`` is the SoC at the boundary; None keeps the last sample.
        """
        cur, self._open = self._open, None
        if cur is None:
            return
        powers = cur["powers"]
        mean_w = sum(powers) / len(powers) if powers else None
        self._entries.append(
            {
                "quarter_start": cur["quarter_start"],
                "written_mode": cur["mode"],
                "written_power_w": HOLD_WRITTEN_POWER_W,
                "written_cutoff_pct": cur["cutoff"],
                "readback_battery_power_w": mean_w,
                "soc_start_pct": cur["soc_start"],
                "soc_end_pct": cur["soc_end"] if soc_end_pct is None else soc_end_pct,
                "held": hold_is_held(mean_w, cur["mode"]),
            }
        )

    def as_list(self) -> list[dict[str, Any]]:
        """Closed quarters, oldest first (a copy)."""
        return [dict(e) for e in self._entries]
