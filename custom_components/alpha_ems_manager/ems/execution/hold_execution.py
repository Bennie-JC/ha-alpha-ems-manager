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

from dataclasses import dataclass

from ...const import (
    FLOOR_ENFORCE_BUSY,
    FLOOR_ENFORCE_NO_FLOOR,
    FLOOR_ENFORCE_NO_READBACK,
    FLOOR_ENFORCE_NOT_LIVE,
    FLOOR_ENFORCE_NOT_OWNED,
    FLOOR_ENFORCE_WRITTEN,
)

DECISION_WRITE_HOLD = "write_hold"
DECISION_MODEL_SELF_CONSUME = "model_self_consume"
DECISION_NOT_APPLICABLE = "not_applicable"

REASON_NOT_A_HOLD = "not_a_hold"
# Plan-side reason (a value of the held plan's ``reasons`` dict) for a hold
# modelled as self-consumption because it cannot be executed now.
HOLD_NOT_EXECUTABLE = "hold_not_executable"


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
) -> HoldExecutionDecision:
    """Evaluation order: not a hold, not live, no read-back, cutoff unknown
    (or pending), foreign dispatch, run in progress, no floor."""
    if not row_is_hold:
        return HoldExecutionDecision(DECISION_NOT_APPLICABLE, REASON_NOT_A_HOLD)
    if not control_mode_active:
        return _model(FLOOR_ENFORCE_NOT_LIVE)
    if not readback_fresh:
        return _model(FLOOR_ENFORCE_NO_READBACK)
    if not inverter_cutoff_known:
        return _model(FLOOR_ENFORCE_NO_READBACK)
    if dispatch_foreign:
        return _model(FLOOR_ENFORCE_NOT_OWNED)
    if run_in_progress:
        return _model(FLOOR_ENFORCE_BUSY)
    if floor_percent is None or floor_percent <= 0:
        return _model(FLOOR_ENFORCE_NO_FLOOR)
    return HoldExecutionDecision(DECISION_WRITE_HOLD, FLOOR_ENFORCE_WRITTEN)
