"""Per-device blocker (pure): why one device is not being written right now.

No Home Assistant imports. The permission part is ``decide_permission``: mode,
permit, owner and safety, in that order. After it, the last write outcome and the
plan state name the remaining cause. A device that is permitted, in mode
``active`` and has not been written always gets exactly one code other than
:data:`NO_BLOCKER`.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..execution.permission import (
    MODE_TRIAL,
    OWNER_AUTOMATIC,
    OWNER_EXTERNAL,
    PermissionSafety,
    decide_permission,
)
from .steering_blockers import (
    BLOCKER_CAPABILITY_NOT_AVAILABLE,
    BLOCKER_CAPABILITY_UNKNOWN,
    BLOCKER_CONFLICT,
    BLOCKER_COOLDOWN,
    BLOCKER_FOREIGN_DISPATCH,
    BLOCKER_MODE_OFF,
    BLOCKER_MODE_TRIAL,
    BLOCKER_NOT_PERMITTED,
    BLOCKER_NOT_PLANNED,
    BLOCKER_NOT_WRITTEN,
    BLOCKER_OWNER_NOT_AUTOMATIC,
    BLOCKER_RECOVERING,
    BLOCKER_RECOVERY_TIMED_OUT,
    BLOCKER_SHADOW,
    BLOCKER_TARIFFS_UNCONFIRMED,
    BLOCKER_VERIFY_FAILED,
    COMPONENT_AIRCO,
    COMPONENT_BATTERY,
    COMPONENT_BOILER,
    COMPONENT_EV,
    COMPONENT_PV,
    Blocker,
    _b,
    timed_out_blocker,
)

#: Shown in ``blocker_code`` when nothing blocks the device.
NO_BLOCKER = "none"

_COMMON = (
    BLOCKER_MODE_OFF,
    BLOCKER_MODE_TRIAL,
    BLOCKER_NOT_PERMITTED,
    BLOCKER_RECOVERY_TIMED_OUT,
    BLOCKER_RECOVERING,
    BLOCKER_NOT_PLANNED,
    BLOCKER_NOT_WRITTEN,
    BLOCKER_VERIFY_FAILED,
)

#: Every code a device of that kind can show; one translation set per entry.
DEVICE_CODES: dict[str, tuple[str, ...]] = {
    COMPONENT_BATTERY: (
        *_COMMON,
        BLOCKER_TARIFFS_UNCONFIRMED,
        BLOCKER_OWNER_NOT_AUTOMATIC,
        BLOCKER_FOREIGN_DISPATCH,
    ),
    COMPONENT_EV: (
        *_COMMON,
        BLOCKER_OWNER_NOT_AUTOMATIC,
        BLOCKER_FOREIGN_DISPATCH,
        BLOCKER_CONFLICT,
        BLOCKER_COOLDOWN,
        BLOCKER_SHADOW,
    ),
    COMPONENT_BOILER: (*_COMMON, BLOCKER_FOREIGN_DISPATCH),
    COMPONENT_AIRCO: (
        *_COMMON,
        BLOCKER_FOREIGN_DISPATCH,
        BLOCKER_CAPABILITY_NOT_AVAILABLE,
    ),
    COMPONENT_PV: (
        *_COMMON,
        BLOCKER_OWNER_NOT_AUTOMATIC,
        BLOCKER_CAPABILITY_UNKNOWN,
        BLOCKER_CAPABILITY_NOT_AVAILABLE,
    ),
}


def device_codes() -> tuple[str, ...]:
    """Return every ``<component>.<code>`` a device can show, in a fixed order."""
    return tuple(f"{c}.{n}" for c, names in DEVICE_CODES.items() for n in names)


@dataclass(frozen=True)
class DeviceFacts:
    """Plain facts about one device."""

    component: str
    mode: str = "off"
    permit: bool = False
    #: ``automatic``, ``external`` or anything else (not automatic).
    owner: str = OWNER_AUTOMATIC
    lp_plan_exists: bool = False
    lp_recovering: bool = False
    lp_recovery_timed_out: bool = False
    #: See ``SteeringFacts.recovery_cause``.
    recovery_cause: tuple[tuple[str, int | str], ...] = ()
    tariffs_confirmed: bool = True
    #: ``verify_failed``, ``conflict``, ``cooldown``, ``foreign_dispatch`` or a
    #: capability code, taken from the last write outcome; None when it was fine.
    last_code: str | None = None
    written: bool = False
    #: EV only: the shadow gate is closed, so nothing is ever written.
    shadow_gate: bool = False


def _permission_code(f: DeviceFacts) -> str | None:
    last = f.last_code
    if last == BLOCKER_CAPABILITY_UNKNOWN:
        capability: bool | None = None
    else:
        capability = last != BLOCKER_CAPABILITY_NOT_AVAILABLE
    safety = PermissionSafety(
        conflict=last == BLOCKER_CONFLICT,
        cooldown=last == BLOCKER_COOLDOWN,
        tariffs_confirmed=f.tariffs_confirmed,
        capability_available=capability,
    )
    owner = f.owner
    if last == BLOCKER_FOREIGN_DISPATCH and owner == OWNER_AUTOMATIC:
        owner = OWNER_EXTERNAL
    # ``shadow`` is the trial mode of the permission model.
    mode = MODE_TRIAL if f.mode == "shadow" else f.mode
    return decide_permission(mode, f.permit, safety, owner).blocker_code


def device_blocker(f: DeviceFacts) -> Blocker | None:
    """Return the one blocker of the device, or None when nothing blocks it."""
    name = _permission_code(f)
    if name is None:
        if f.shadow_gate:
            name = BLOCKER_SHADOW
        elif f.last_code == BLOCKER_VERIFY_FAILED:
            name = BLOCKER_VERIFY_FAILED
        elif f.lp_recovery_timed_out:
            if BLOCKER_RECOVERY_TIMED_OUT in DEVICE_CODES.get(f.component, ()):
                return timed_out_blocker(f.component, f.recovery_cause)
            name = BLOCKER_RECOVERY_TIMED_OUT
        elif f.lp_recovering:
            name = BLOCKER_RECOVERING
        elif not f.lp_plan_exists:
            name = BLOCKER_NOT_PLANNED
        elif not f.written:
            name = BLOCKER_NOT_WRITTEN
    if name is None:
        return None
    if name not in DEVICE_CODES.get(f.component, ()):
        # A code this kind cannot show (e.g. a safety rule it does not have)
        # still names the cause: the permission one is the nearest.
        name = BLOCKER_NOT_PERMITTED
    return _b(f.component, name)
