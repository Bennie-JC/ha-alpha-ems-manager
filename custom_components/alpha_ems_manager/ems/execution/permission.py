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
    BLOCKER_COOLDOWN,
    BLOCKER_FOREIGN_DISPATCH,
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
    soc_kwh: float = 0.0
    conflict: bool = False
    cooldown: bool = False
    tariffs_confirmed: bool = True
    #: None means the capability is not known yet.
    capability_available: bool | None = True


def _deny(code: str) -> Permission:
    return Permission(False, code, code)


def reserve_ok(safety: PermissionSafety) -> bool:
    """The reserve holds when the state of charge is not below the floor."""
    return safety.soc_kwh >= safety.reserve_floor_kwh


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
