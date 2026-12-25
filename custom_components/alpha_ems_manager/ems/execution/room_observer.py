"""Observer for manual climate changes (pure): HA state in, block verdict out.

No Home Assistant imports. A change the EMS did not write, seen in the unit's
``hvac_mode`` or ``temperature``, is manual. A manual switch-off is a permanent
block that only the owner lifts; any other manual change is a temporary
override. Unreadable states (unavailable, unknown, missing) never count.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from ...const import DEFAULT_ROOM_OVERRIDE_MINUTES, MAX_ROOM_OVERRIDE_MINUTES
from .room_block import RoomBlockState, set_override, set_permanent_off

VERDICT_NONE = "none"
VERDICT_OVERRIDE = "override"
VERDICT_OFF = "off"

#: Setpoint differences up to this many degrees are not a change.
TEMPERATURE_TOLERANCE_C = 0.25
_UNREADABLE = frozenset({"unavailable", "unknown", ""})


@dataclass(frozen=True)
class RoomObservation:
    """What the unit reports; ``None`` means not readable."""

    hvac_mode: str | None = None
    temperature: float | None = None


@dataclass(frozen=True)
class RoomWritten:
    """What the EMS last wrote to the unit (mode ``off`` leaves hvac_mode alone)."""

    mode: str | None = None
    temperature: float | None = None


def observation_from_state(state: Any) -> RoomObservation:
    """Read a HA climate state; anything unreadable becomes ``None``."""
    if state is None:
        return RoomObservation()
    raw_mode = getattr(state, "state", None)
    attrs = getattr(state, "attributes", None) or {}
    mode: str | None = None
    if isinstance(raw_mode, str) and raw_mode.strip().lower() not in _UNREADABLE:
        mode = raw_mode.strip().lower()
    temperature = None
    raw_temp = attrs.get("temperature") if hasattr(attrs, "get") else None
    if mode is not None and not isinstance(raw_temp, bool):
        try:
            value = float(raw_temp)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            value = float("nan")
        if value == value and abs(value) != float("inf"):
            temperature = value
    return RoomObservation(mode, temperature)


def _temp_differs(a: float | None, b: float | None) -> bool:
    return a is not None and b is not None and abs(a - b) > TEMPERATURE_TOLERANCE_C


def detect_manual_change(
    prev: RoomObservation | None,
    now: RoomObservation,
    written: RoomWritten | None,
) -> str:
    """Return ``none``, ``override`` or ``off`` for the step ``prev`` to ``now``."""
    if prev is None or now.hvac_mode is None:
        return VERDICT_NONE
    w_mode = written.mode if written and written.mode != "off" else None
    w_temp = written.temperature if written else None
    mode_changed = (
        prev.hvac_mode is not None
        and now.hvac_mode != prev.hvac_mode
        and now.hvac_mode != w_mode
    )
    if mode_changed and now.hvac_mode == "off":
        return VERDICT_OFF
    temp_changed = _temp_differs(prev.temperature, now.temperature) and not (
        w_temp is not None and not _temp_differs(w_temp, now.temperature)
    )
    if mode_changed or temp_changed:
        return VERDICT_OVERRIDE
    return VERDICT_NONE


def override_duration(minutes: Any) -> timedelta:
    """The override length from the option; unusable values give the default."""
    value = DEFAULT_ROOM_OVERRIDE_MINUTES
    if (
        isinstance(minutes, (int, float))
        and not isinstance(minutes, bool)
        and 1 <= minutes <= MAX_ROOM_OVERRIDE_MINUTES
    ):
        value = minutes
    return timedelta(minutes=value)


def apply_verdict(
    state: RoomBlockState,
    room_id: str,
    verdict: str,
    now: datetime,
    duration: timedelta,
) -> RoomBlockState:
    """The block state after ``verdict``; the same object when nothing changes."""
    if verdict == VERDICT_OFF:
        room = state.rooms.get(room_id)
        if room is not None and room.permanent_off:
            return state
        return set_permanent_off(state, room_id)
    if verdict == VERDICT_OVERRIDE:
        return set_override(state, room_id, now, duration)
    return state
