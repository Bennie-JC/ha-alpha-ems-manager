"""Outage actuation gate: the single point every outage actuation passes.

Pure code: no Home Assistant imports. The gate refuses protected devices,
unselected devices, devices the user holds, and everything while auto-control
is off or no outage is confirmed. It is the only module that builds an
``ApprovedAction``; executors accept nothing else.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .actuators import _GATE_TOKEN, ApprovedAction
from .protected import DeviceRef, is_protected

REASON_PROTECTED = "protected"
REASON_NOT_SELECTED = "not_selected"
REASON_USER_HELD = "user_held"
REASON_AUTO_OFF = "auto_off"
REASON_NO_OUTAGE = "no_outage"
REASON_APPROVED = "approved"


@dataclass(frozen=True)
class CandidateAction:
    """An unapproved action: what a planner or actuator wants to do."""

    target_id: str
    action: str
    value: Any
    reason: str
    device_ref: DeviceRef = field(default_factory=DeviceRef)


@dataclass(frozen=True)
class GateState:
    """Everything the gate needs to decide, supplied by the caller."""

    auto_control: bool
    outage_confirmed: bool
    selected_devices: frozenset[str] = frozenset()
    user_held_devices: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        object.__setattr__(self, "selected_devices", frozenset(self.selected_devices))
        object.__setattr__(self, "user_held_devices", frozenset(self.user_held_devices))


@dataclass(frozen=True)
class Decision:
    """Gate verdict; ``approved`` is set only when ``allowed`` is true."""

    allowed: bool
    reason: str
    approved: ApprovedAction | None = None


class ActuationGate:
    """Decides whether a candidate action may be executed."""

    def __init__(self, extra_protected_categories: tuple[str, ...] = ()) -> None:
        self._extra_protected = tuple(extra_protected_categories)

    def authorize(self, action: CandidateAction, state: GateState) -> Decision:
        """Return the decision for one candidate action."""
        if is_protected(action.device_ref, self._extra_protected):
            return Decision(False, REASON_PROTECTED)
        if not state.auto_control:
            return Decision(False, REASON_AUTO_OFF)
        if not state.outage_confirmed:
            return Decision(False, REASON_NO_OUTAGE)
        if action.target_id not in state.selected_devices:
            return Decision(False, REASON_NOT_SELECTED)
        if action.target_id in state.user_held_devices:
            return Decision(False, REASON_USER_HELD)
        approved = ApprovedAction(
            target_id=action.target_id,
            action=action.action,
            value=action.value,
            reason=action.reason,
            token=_GATE_TOKEN,
        )
        return Decision(True, REASON_APPROVED, approved)
