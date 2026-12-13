"""Detect a conflict between the car's own schedule and our plan (pure)."""

from __future__ import annotations

from datetime import datetime

from .const import (
    CONFLICT_EXTERNAL_OVERRIDE,
    CONFLICT_NONE,
    CONFLICT_UNPLANNED_CHARGING,
    DEFAULT_MIN_OFF_S,
    DEFAULT_MIN_ON_S,
)

_EPS_KW = 0.05


def detect_conflict(
    planned_kw: float | None,
    observed_charging: bool | None,
    observed_power_kw: float | None,
    own_last_write: tuple[bool, datetime] | None,
    now: datetime,
    *,
    min_on_s: float = DEFAULT_MIN_ON_S,
    min_off_s: float = DEFAULT_MIN_OFF_S,
) -> str:
    """Return ``none``, ``unplanned_charging`` or ``external_override``.

    ``own_last_write`` is (we_commanded_charging, when). Within the hysteresis
    window after our own write (``min_on_s`` after a start, ``min_off_s`` after
    a stop) the observed state may lag, so no conflict is reported. Unknown
    observations (None) never report a conflict.
    """
    plan = planned_kw if planned_kw is not None and planned_kw > 0 else 0.0
    planned = plan > _EPS_KW
    if observed_charging is None and observed_power_kw is None:
        return CONFLICT_NONE
    charging = bool(observed_charging) or (
        observed_power_kw is not None and observed_power_kw > _EPS_KW
    )
    if observed_charging is False and (
        observed_power_kw is None or observed_power_kw <= _EPS_KW
    ):
        charging = False
    if own_last_write is not None:
        commanded, when = own_last_write
        age = (now - when).total_seconds()
        if age < (min_on_s if commanded else min_off_s):
            return CONFLICT_NONE
        if commanded != charging:
            return CONFLICT_EXTERNAL_OVERRIDE
    if charging and not planned:
        return CONFLICT_UNPLANNED_CHARGING
    return CONFLICT_NONE
