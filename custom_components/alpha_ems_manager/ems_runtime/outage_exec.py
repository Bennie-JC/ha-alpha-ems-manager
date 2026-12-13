"""Execute the outage plan through the gate and the real actuators.

Composition: plan -> safety rules (both done by the caller) -> gate ->
actuator -> recovery register. Only the gate builds an ``ApprovedAction``; this
module never does, so execution cannot bypass the safety rules. Nothing runs
unless the LP is suspended (automatic control on and a confirmed outage or a
recovery), so the LP and this executor never write together.

The first actuation failure trips the failsafe once and ends the cycle: no
further action of the plan is executed and nothing is retried.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from ..ems.outage.actuators import Actuator
from ..ems.outage.failsafe import FailsafeState
from ..ems.outage.gate import ActuationGate, CandidateAction, GateState
from ..ems.outage.lp_suspend import lp_suspended
from ..ems.outage.plan import Plan, PlannedAction
from ..ems.outage.register import OutageRegister, RegisterEntry

_LOGGER = logging.getLogger(__name__)

REASON_ACTUATOR_EXCEPTION = "actuator_exception"
REASON_REGISTER_FAILURE = "register_failure"

#: Builds the unapproved candidate for a planned action; ``None`` skips it.
CandidateBuilder = Callable[[PlannedAction], CandidateAction | None]
#: Builds the register entry (previous state) for a candidate; ``None`` when the
#: device needs no entry.
EntryBuilder = Callable[[CandidateAction], RegisterEntry | None]
#: Called once with the tripped state and the reason (persists the latch).
TripHook = Callable[[FailsafeState, str], Awaitable[Any]]


@dataclass
class ExecutionReport:
    """What one execution cycle did."""

    ran: bool = False
    applied: list[str] = field(default_factory=list)
    blocked: dict[str, str] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)
    failure: str | None = None
    failsafe: FailsafeState = field(default_factory=FailsafeState)


async def async_execute_plan(
    plan: Plan,
    *,
    gate: ActuationGate,
    gate_state: GateState,
    actuator: Actuator,
    register: OutageRegister,
    failsafe: FailsafeState,
    build_candidate: CandidateBuilder,
    build_entry: EntryBuilder,
    on_trip: TripHook | None = None,
) -> ExecutionReport:
    """Run the plan action by action; stop and trip the failsafe on a failure."""
    report = ExecutionReport(failsafe=failsafe)
    if not lp_suspended(
        auto_control_on=gate_state.auto_control,
        outage_confirmed=gate_state.outage_confirmed,
        recovering=False,  # recovery restores through its own path
    ):
        return report
    if failsafe.shadow_forced:
        return report
    report.ran = True
    for planned in plan.actions:
        candidate = build_candidate(planned)
        if candidate is None:
            report.skipped.append(planned.target_id)
            continue
        decision = gate.authorize(candidate, gate_state)
        if not decision.allowed or decision.approved is None:
            report.blocked[planned.target_id] = decision.reason
            continue
        failure = await _apply(
            decision.approved, candidate, actuator, register, build_entry
        )
        if failure is None:
            report.applied.append(planned.target_id)
            continue
        report.failure = failure
        tripped, reason = failsafe.trip(failure)
        report.failsafe = tripped
        _LOGGER.warning("Outage actuation failed (%s); failsafe tripped", failure)
        if on_trip is not None:
            await on_trip(tripped, reason)
        break
    return report


async def _apply(
    approved: Any,
    candidate: CandidateAction,
    actuator: Actuator,
    register: OutageRegister,
    build_entry: EntryBuilder,
) -> str | None:
    """Record, then apply one approved action; the failure reason or ``None``."""
    entry = build_entry(candidate)
    added = False
    try:
        if entry is not None:
            added = await register.add(entry)
    except Exception:  # nothing was written yet: do not touch the device
        _LOGGER.debug("Outage register write failed", exc_info=True)
        return REASON_REGISTER_FAILURE
    try:
        result = await _maybe_await(actuator.apply(approved))
    except Exception as err:  # reported as a failure, never raised
        error = f"{REASON_ACTUATOR_EXCEPTION}: {type(err).__name__}"
    else:
        error = None if result.ok else (result.error or "actuation_failed")
    if error is not None and added and entry is not None:
        # The device was not changed: drop the entry we just added.
        try:
            await register.remove(entry.device_id)
        except Exception:
            _LOGGER.debug("Outage register cleanup failed", exc_info=True)
    return error


async def _maybe_await(value: Any) -> Any:
    if hasattr(value, "__await__"):
        return await value
    return value
