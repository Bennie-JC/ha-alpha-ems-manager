"""Write permission (pure): may a device be written right now?

No Home Assistant imports. A write is allowed only when the mode is ``active``,
the device permit is on, ownership holds and every safety rule passes. ``trial``
and ``off`` never allow a write. Every denial carries exactly one blocker code;
precedence is mode, permit, owner, safety.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..status.steering_blockers import (
    BLOCKER_CAPABILITY_NOT_AVAILABLE,
    BLOCKER_CAPABILITY_UNKNOWN,
    BLOCKER_CONFLICT,
    BLOCKER_CONTROL_DISABLED,
    BLOCKER_COOLDOWN,
    BLOCKER_EXECUTION_NOT_ENABLED,
    BLOCKER_FOREIGN_DISPATCH,
    BLOCKER_MODE_NOT_ACTIVE,
    BLOCKER_MODE_OFF,
    BLOCKER_MODE_TRIAL,
    BLOCKER_NOT_PERMITTED,
    BLOCKER_OWNER_NOT_AUTOMATIC,
    BLOCKER_SAFETY_PREFIX,
    BLOCKER_TARIFFS_UNCONFIRMED,
)

MODE_OFF = "off"
MODE_TRIAL = "trial"
MODE_ACTIVE = "active"

OWNER_AUTOMATIC = "automatic"
OWNER_EXTERNAL = "external"

SAFETY_RESERVE = BLOCKER_SAFETY_PREFIX + "reserve"


@dataclass(frozen=True)
class Permission:
    """Outcome: ``blocker_code`` and ``step_key`` are None when allowed."""

    allowed: bool
    blocker_code: str | None = None
    step_key: str | None = None


@dataclass(frozen=True)
class PermissionSafety:
    """Plain safety facts. ``reserve_floor_kwh`` is already the effective floor
    (the higher one when ``reserve_raised``)."""

    reserve_floor_kwh: float = 0.0
    reserve_raised: bool = False
    #: None means the state of charge is unknown (the reserve cannot be proven).
    soc_kwh: float | None = 0.0
    conflict: bool = False
    cooldown: bool = False
    tariffs_confirmed: bool = True
    #: None means the capability is not known yet.
    capability_available: bool | None = True


def _deny(code: str) -> Permission:
    return Permission(False, code, code)


def reserve_ok(safety: PermissionSafety) -> bool:
    """The reserve holds when the state of charge is not below the floor."""
    if safety.soc_kwh is None:
        return False
    return safety.soc_kwh >= safety.reserve_floor_kwh


def unified_code(code: str, mode: str | None = None) -> str:
    """Map an old blocker code to its unified code (old codes stay valid).

    ``mode_not_active`` becomes ``mode_off`` or ``mode_trial`` by mode;
    ``control_disabled`` and ``execution_not_enabled`` become ``not_permitted``.
    ``execution_unavailable`` and every other code are returned unchanged.
    """
    if code == BLOCKER_MODE_NOT_ACTIVE:
        return BLOCKER_MODE_TRIAL if mode == MODE_TRIAL else BLOCKER_MODE_OFF
    if code in (BLOCKER_CONTROL_DISABLED, BLOCKER_EXECUTION_NOT_ENABLED):
        return BLOCKER_NOT_PERMITTED
    return code


def decide_permission(
    mode: str, permit: bool, safety: PermissionSafety, owner: str
) -> Permission:
    """Decide whether a write is allowed; denial carries exactly one code."""
    if mode == MODE_OFF:
        return _deny(BLOCKER_MODE_OFF)
    if mode == MODE_TRIAL:
        return _deny(BLOCKER_MODE_TRIAL)
    if mode != MODE_ACTIVE:
        return _deny(BLOCKER_MODE_OFF)
    if not permit:
        return _deny(BLOCKER_NOT_PERMITTED)
    if owner == OWNER_EXTERNAL:
        return _deny(BLOCKER_FOREIGN_DISPATCH)
    if owner != OWNER_AUTOMATIC:
        return _deny(BLOCKER_OWNER_NOT_AUTOMATIC)
    if safety.conflict:
        return _deny(BLOCKER_CONFLICT)
    if safety.cooldown:
        return _deny(BLOCKER_COOLDOWN)
    if not safety.tariffs_confirmed:
        return _deny(BLOCKER_TARIFFS_UNCONFIRMED)
    if safety.capability_available is None:
        return _deny(BLOCKER_CAPABILITY_UNKNOWN)
    if not safety.capability_available:
        return _deny(BLOCKER_CAPABILITY_NOT_AVAILABLE)
    if not reserve_ok(safety):
        return _deny(SAFETY_RESERVE)
    return Permission(True)
