"""Pure translation of the planned airco power into a mode and setpoint offset.

Data only: nothing here sends a command, names a service or an entity. A caller
in the execution layer decides whether and how to write the intent.

Units: power kW, offsets in degrees C, time as aware datetimes, minutes.
The kW-to-degrees mapping is a rough estimate, not calibrated.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

#: Invented estimates; a later calibration may replace them.
AIRCO_KW_PER_OFFSET_C = 1.2
AIRCO_OFFSET_STEP_C = 0.5
AIRCO_MAX_OFFSET_C = 2.0
AIRCO_MIN_ACTIVE_KW = 0.1
DEFAULT_MIN_DWELL_MINUTES = 15.0

BASE_SETPOINT_MIN_C = 10.0
BASE_SETPOINT_MAX_C = 35.0


@dataclass(frozen=True, slots=True)
class AircoIntent:
    """Airco mode and setpoint offset from ``since`` on."""

    mode: str  # "heat" | "cool" | "off"
    offset_c: float  # heat: >= 0, cool: <= 0, off: 0.0
    since: datetime


def _check_kw(name: str, kw: float) -> None:
    if isinstance(kw, bool) or not math.isfinite(kw) or kw < 0.0:
        raise ValueError(f"{name} must be a finite, non-negative number")


def _offset(kw: float) -> float:
    raw = min(kw / AIRCO_KW_PER_OFFSET_C, AIRCO_MAX_OFFSET_C)
    step = AIRCO_OFFSET_STEP_C
    return min(math.floor(raw / step + 0.5) * step, AIRCO_MAX_OFFSET_C)


def airco_intent(
    heat_kw: float,
    cool_kw: float,
    previous: AircoIntent | None,
    *,
    now: datetime,
    heat_allowed: bool,
    cool_allowed: bool,
    min_dwell_minutes: float = DEFAULT_MIN_DWELL_MINUTES,
) -> AircoIntent:
    """Return the intent for the current quarter.

    A mode counts only when its power is at least ``AIRCO_MIN_ACTIVE_KW`` and it
    is allowed. Heating and cooling together, or neither, give ``off``. A mode
    change of the previous intent is held back until ``min_dwell_minutes`` passed.
    """
    _check_kw("heat_kw", heat_kw)
    _check_kw("cool_kw", cool_kw)
    heat = heat_allowed and heat_kw >= AIRCO_MIN_ACTIVE_KW
    cool = cool_allowed and cool_kw >= AIRCO_MIN_ACTIVE_KW
    if heat == cool:
        mode, offset = "off", 0.0
    elif heat:
        mode, offset = "heat", _offset(heat_kw)
    else:
        mode, offset = "cool", -_offset(cool_kw)
    # A tiny active power can round to 0 degrees: that is off, not a mode.
    if offset == 0.0:
        mode, offset = "off", 0.0

    if previous is None:
        return AircoIntent(mode, offset, now)
    if mode == previous.mode:
        if offset == previous.offset_c:
            return previous
        return AircoIntent(mode, offset, previous.since)
    if now - previous.since < timedelta(minutes=min_dwell_minutes):
        return previous
    return AircoIntent(mode, offset, now)


def target_setpoint_c(base_c: float, intent: AircoIntent) -> float:
    """Apply the intent offset to the owner's base setpoint."""
    if (
        isinstance(base_c, bool)
        or not math.isfinite(base_c)
        or not BASE_SETPOINT_MIN_C <= base_c <= BASE_SETPOINT_MAX_C
    ):
        raise ValueError("base_c must be finite and within 10.0 to 35.0 degrees C")
    return base_c + intent.offset_c
