"""Device actuator contract (pure): protocol, uniform result and run_actuation.

No Home Assistant imports. Adapters implement :class:`DeviceActuator`;
:func:`run_actuation` runs the fixed order: permission (which carries the
ownership and conflict checks), clamp to the hard limits, apply, read back within
``tolerance`` (absolute, in the unit of the commanded value), one retry after
``retry_interval_s`` on a mismatch, then fallback with reason ``verify_failed``.
Timeouts and exceptions in ``apply`` or ``read_state`` never raise.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Any, Protocol

from .permission import Permission

STATUS_DENIED = "denied"
STATUS_VERIFIED = "verified"
STATUS_FALLBACK = "fallback"
STATUS_ERROR = "error"
STATUS_NOOP = "noop"

REASON_VERIFY_FAILED = "verify_failed"
REASON_APPLY_FAILED = "apply_failed"
REASON_READ_FAILED = "read_failed"
REASON_NO_COMMANDS = "no_commands"

DEFAULT_TOLERANCE = 0.5
DEFAULT_RETRY_INTERVAL_S = 5.0


@dataclass(frozen=True)
class Capabilities:
    """Hard limits of the device, in the unit of the commanded value."""

    min_value: float | None = None
    max_value: float | None = None


@dataclass(frozen=True)
class Command:
    """One value to write to one target of the device."""

    target: str
    value: float


@dataclass(frozen=True)
class WriteResult:
    """Uniform outcome of one actuation."""

    status: str
    reason: str | None = None
    wrote: bool = False
    verified: bool = False


class DeviceActuator(Protocol):
    """What a device adapter provides."""

    def capabilities(self) -> Capabilities: ...

    def read_state(self) -> Any: ...

    def plan_commands(self, intent: Any) -> Sequence[Command]: ...

    def apply(self, commands: Sequence[Command]) -> None: ...

    def verify(self, commands: Sequence[Command], state: Any) -> Sequence[float]:
        """Observed value per command (same order) taken from ``state``."""
        ...

    def fallback(self) -> None: ...


Clock = Callable[[float], Any]
"""Clock: called with the seconds to wait (``sleep``); injectable for tests."""


def clamp_commands(commands: Sequence[Command], caps: Capabilities) -> list[Command]:
    """Clamp every command value into the hard limits."""
    out: list[Command] = []
    for c in commands:
        v = c.value
        if caps.min_value is not None:
            v = max(v, caps.min_value)
        if caps.max_value is not None:
            v = min(v, caps.max_value)
        out.append(replace(c, value=v))
    return out


def _read_back_ok(
    actuator: DeviceActuator, commands: Sequence[Command], tolerance: float
) -> bool:
    observed = actuator.verify(commands, actuator.read_state())
    if len(observed) != len(commands):
        return False
    return all(
        abs(o - c.value) <= tolerance for o, c in zip(observed, commands, strict=True)
    )


def _fallback(actuator: DeviceActuator, wrote: bool, reason: str) -> WriteResult:
    with contextlib.suppress(Exception):
        actuator.fallback()
    return WriteResult(STATUS_FALLBACK, reason, wrote, False)


def run_actuation(
    actuator: DeviceActuator,
    intent: Any,
    permission: Permission,
    *,
    tolerance: float = DEFAULT_TOLERANCE,
    retry_interval_s: float = DEFAULT_RETRY_INTERVAL_S,
    clock: Clock,
) -> WriteResult:
    """Run one actuation; never raises."""
    if not permission.allowed:
        return WriteResult(STATUS_DENIED, permission.blocker_code)
    wrote = False
    try:
        commands = clamp_commands(
            actuator.plan_commands(intent), actuator.capabilities()
        )
        if not commands:
            return WriteResult(STATUS_NOOP, REASON_NO_COMMANDS)
        for attempt in range(2):
            if attempt:
                clock(retry_interval_s)
            try:
                actuator.apply(commands)
            except Exception:
                return _fallback(actuator, wrote, REASON_APPLY_FAILED)
            wrote = True
            try:
                ok = _read_back_ok(actuator, commands, tolerance)
            except Exception:
                return _fallback(actuator, wrote, REASON_READ_FAILED)
            if ok:
                return WriteResult(STATUS_VERIFIED, None, True, True)
        return _fallback(actuator, wrote, REASON_VERIFY_FAILED)
    except Exception:
        return WriteResult(STATUS_ERROR, REASON_APPLY_FAILED, wrote, False)
