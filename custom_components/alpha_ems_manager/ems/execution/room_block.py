"""Manual room control blocks: pure rules and (de)serialisation.

No Home Assistant imports. A room is blocked for automatic climate control by
(highest precedence first): the central switch being off, a permanent off, a
temporary override that has not reached its end time, or the room being
excluded from auto. The EMS never lifts a block: an override ends only at its
own end time and a permanent block only through ``clear`` (an owner action).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any

REASON_CENTRAL_OFF = "central_off"
REASON_PERMANENT_OFF = "permanent_off"
REASON_OVERRIDE = "override"
REASON_EXCLUDED = "excluded"


@dataclass(frozen=True)
class RoomBlock:
    """Block state of one room."""

    auto_included: bool = True
    permanent_off: bool = False
    override_until: datetime | None = None


@dataclass(frozen=True)
class RoomBlockState:
    """Block state of all rooms plus the central switch."""

    central_on: bool = True
    rooms: dict[str, RoomBlock] = field(default_factory=dict)


def block_reason(state: RoomBlockState, room_id: str, now: datetime) -> str | None:
    """Return why ``room_id`` is blocked, or ``None`` when auto may control it."""
    if not state.central_on:
        return REASON_CENTRAL_OFF
    room = state.rooms.get(room_id)
    if room is None:
        return None
    if room.permanent_off:
        return REASON_PERMANENT_OFF
    if room.override_until is not None and now < room.override_until:
        return REASON_OVERRIDE
    if not room.auto_included:
        return REASON_EXCLUDED
    return None


def is_blocked(state: RoomBlockState, room_id: str, now: datetime) -> bool:
    """True when automatic control of ``room_id`` must not act at ``now``."""
    return block_reason(state, room_id, now) is not None


def _with_room(state: RoomBlockState, room_id: str, room: RoomBlock) -> RoomBlockState:
    rooms = dict(state.rooms)
    rooms[room_id] = room
    return replace(state, rooms=rooms)


def set_override(
    state: RoomBlockState, room_id: str, now: datetime, duration: timedelta
) -> RoomBlockState:
    """Block ``room_id`` from ``now`` until ``now + duration``."""
    room = state.rooms.get(room_id, RoomBlock())
    return _with_room(state, room_id, replace(room, override_until=now + duration))


def set_permanent_off(state: RoomBlockState, room_id: str) -> RoomBlockState:
    """Block ``room_id`` until it is cleared again."""
    room = state.rooms.get(room_id, RoomBlock())
    return _with_room(state, room_id, replace(room, permanent_off=True))


def set_auto_included(
    state: RoomBlockState, room_id: str, included: bool
) -> RoomBlockState:
    """Include or exclude ``room_id`` from automatic control."""
    room = state.rooms.get(room_id, RoomBlock())
    return _with_room(state, room_id, replace(room, auto_included=included))


def set_central(state: RoomBlockState, on: bool) -> RoomBlockState:
    """Set the central switch for all automatic climate control."""
    return replace(state, central_on=on)


def excluded_room_ids(state: RoomBlockState, room_ids: Iterable[str]) -> list[str]:
    """Ids in ``room_ids`` that are not included in automatic control."""
    return [
        rid
        for rid in room_ids
        if (room := state.rooms.get(rid)) is not None and not room.auto_included
    ]


def apply_climate_options(
    state: RoomBlockState, options: Mapping[str, Any], room_ids: Iterable[str]
) -> RoomBlockState:
    """Overlay the climate options on ``state`` for the rooms in ``room_ids``.

    An absent key leaves the stored value. Other rooms and the manual blocks
    (permanent off, override) are not touched.
    """
    if "climate_central_on" in options:
        state = set_central(state, bool(options["climate_central_on"]))
    if "climate_excluded_rooms" in options:
        raw = options["climate_excluded_rooms"]
        excluded = set(raw) if isinstance(raw, (list, tuple, set)) else set()
        for rid in room_ids:
            state = set_auto_included(state, rid, rid not in excluded)
    return state


def clear(state: RoomBlockState, room_id: str) -> RoomBlockState:
    """Lift the permanent off and the override of ``room_id`` (owner action)."""
    room = state.rooms.get(room_id)
    if room is None:
        return state
    return _with_room(
        state, room_id, replace(room, permanent_off=False, override_until=None)
    )


def _parse_time(raw: Any) -> datetime | None:
    if not isinstance(raw, str):
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def to_payload(state: RoomBlockState) -> dict[str, Any]:
    """JSON-safe form of ``state``."""
    return {
        "central_on": state.central_on,
        "rooms": {
            room_id: {
                "auto_included": room.auto_included,
                "permanent_off": room.permanent_off,
                "override_until": (
                    room.override_until.isoformat() if room.override_until else None
                ),
            }
            for room_id, room in state.rooms.items()
        },
    }


def from_payload(raw: Any) -> RoomBlockState:
    """Rebuild a state from ``to_payload`` output; garbage gives defaults."""
    if not isinstance(raw, dict):
        return RoomBlockState()
    central = raw.get("central_on")
    rooms: dict[str, RoomBlock] = {}
    raw_rooms = raw.get("rooms")
    if isinstance(raw_rooms, dict):
        for room_id, entry in raw_rooms.items():
            if not isinstance(room_id, str) or not isinstance(entry, dict):
                continue
            included = entry.get("auto_included")
            permanent = entry.get("permanent_off")
            rooms[room_id] = RoomBlock(
                auto_included=included if isinstance(included, bool) else True,
                permanent_off=permanent if isinstance(permanent, bool) else False,
                override_until=_parse_time(entry.get("override_until")),
            )
    return RoomBlockState(
        central_on=central if isinstance(central, bool) else True, rooms=rooms
    )
