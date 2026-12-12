"""Outage ownership bridge: a user's change wins until the user hands back.

Pure code: no Home Assistant imports. It reuses ``classify`` from
``ems.execution.external_writes`` to tell a user change from an own write, and
produces the ``user_held_devices`` set that ``GateState`` takes. The gate
refuses held devices with reason ``user_held``. The caller stores the
``HeldState`` between calls.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from ..execution.external_writes import classify


@dataclass(frozen=True)
class HeldState:
    """Devices the user currently holds against outage management."""

    held: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        object.__setattr__(self, "held", frozenset(self.held))


def _holds_claim(state: HeldState, device_id: str) -> bool:
    return device_id in state.held


def record_change(
    state: HeldState,
    device_id: str,
    context_id: str | None,
    user_id: str | None,
    parent_id: str | None,
    is_own: Callable[[str], bool],
) -> HeldState:
    """Return the new state after a state change on ``device_id``.

    Only a user change takes the device. Own writes and automation changes
    leave the state as it is; a held device stays held.
    """
    if classify(context_id, user_id, parent_id, is_own) == "user":
        return HeldState(state.held | {device_id})
    return state


def release(state: HeldState, device_id: str) -> HeldState:
    """Return the new state after the user hands ``device_id`` back."""
    return HeldState(state.held - {device_id})


def user_held_devices(
    state: HeldState, controlled: Iterable[str] | None = None
) -> frozenset[str]:
    """Return the held devices, for the gate state field ``user_held_devices``.

    With ``controlled`` the result is limited to devices outage management
    also controls.
    """
    if controlled is None:
        return state.held
    return frozenset(d for d in controlled if _holds_claim(state, d))
