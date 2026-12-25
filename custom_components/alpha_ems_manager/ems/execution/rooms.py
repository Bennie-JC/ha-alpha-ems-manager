"""Climate rooms (pure): the room model and its reader.

No Home Assistant imports, brand-agnostic, entity ids only. Read-only: the
options mapping is never written. With no ``rooms`` option the old airco
units become one synthetic shadow room each.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, time, tzinfo
from typing import Any

from ...const import (
    CONF_AIRCO_INDOOR_TEMPERATURE_ENTITY,
    CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY,
    CONF_ROOMS,
    DEFAULT_ROOM_AWAY_C,
    DEFAULT_ROOM_COMFORT_C,
    DEFAULT_ROOM_MODE,
    DEFAULT_ROOM_STAGE,
    ROOM_MODES,
    ROOM_STAGES,
)
from .airco import BASE_SETPOINT_MAX_C, BASE_SETPOINT_MIN_C
from .airco_devices import read_airco_devices


@dataclass(frozen=True)
class Room:
    """One climate room and the entity ids that describe it."""

    id: str
    name: str
    airco_entity: str
    temperature_sensor: str | None = None  # external, primary
    internal_sensor: str | None = None  # airco's own, supplementary fallback
    presence_sensor: str | None = None
    outdoor_sensor: str | None = None  # house-wide outdoor (fallback rooms)
    energy_meter: str | None = None  # own or shared
    comfort_temperature_c: float = DEFAULT_ROOM_COMFORT_C
    away_temperature_c: float = DEFAULT_ROOM_AWAY_C
    day_profile: str | None = None
    night_profile: str | None = None
    mode: str = DEFAULT_ROOM_MODE
    stage: str = DEFAULT_ROOM_STAGE


def _text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _temp(value: Any, default: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    if value != value:  # NaN
        return default
    return max(BASE_SETPOINT_MIN_C, min(BASE_SETPOINT_MAX_C, float(value)))


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_") or "room"


def _unique(base: str, used: set[str]) -> str:
    candidate, n = base, 2
    while candidate in used:
        candidate = f"{base}_{n}"
        n += 1
    used.add(candidate)
    return candidate


def validate_room(raw: Any, used_ids: set[str] | None = None) -> Room | None:
    """Return a normalised ``Room`` or ``None`` when the entry is unusable."""
    if not isinstance(raw, Mapping):
        return None
    airco = _text(raw.get("airco_entity"))
    if airco is None:
        return None
    name = _text(raw.get("name")) or airco
    used = used_ids if used_ids is not None else set()
    room_id = _unique(_slug(_text(raw.get("id")) or name), used)
    stage = raw.get("stage")
    mode = raw.get("mode")
    return Room(
        id=room_id,
        name=name,
        airco_entity=airco,
        temperature_sensor=_text(raw.get("temperature_sensor")),
        internal_sensor=_text(raw.get("internal_sensor")),
        presence_sensor=_text(raw.get("presence_sensor")),
        outdoor_sensor=_text(raw.get("outdoor_sensor")),
        energy_meter=_text(raw.get("energy_meter")),
        comfort_temperature_c=_temp(
            raw.get("comfort_temperature_c"), DEFAULT_ROOM_COMFORT_C
        ),
        away_temperature_c=_temp(raw.get("away_temperature_c"), DEFAULT_ROOM_AWAY_C),
        day_profile=_text(raw.get("day_profile")),
        night_profile=_text(raw.get("night_profile")),
        mode=mode if mode in ROOM_MODES else DEFAULT_ROOM_MODE,
        stage=stage if stage in ROOM_STAGES else DEFAULT_ROOM_STAGE,
    )


def read_rooms(options: Mapping[str, Any]) -> list[Room]:
    """Return the configured rooms, in order.

    Invalid entries are skipped, never raised. With no usable ``rooms`` list
    the airco units from ``read_airco_devices`` become shadow rooms that carry
    the old house-wide indoor and outdoor sensors.
    """
    raw = options.get(CONF_ROOMS)
    rooms: list[Room] = []
    if isinstance(raw, (list, tuple)):
        used: set[str] = set()
        for entry in raw:
            room = validate_room(entry, used)
            if room is not None:
                rooms.append(room)
        if rooms:
            return rooms
    indoor = _text(options.get(CONF_AIRCO_INDOOR_TEMPERATURE_ENTITY))
    outdoor = _text(options.get(CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY))
    used = set()
    for device in read_airco_devices(options):
        rooms.append(
            Room(
                id=_unique(_slug(device), used),
                name=device,
                airco_entity=device,
                temperature_sensor=indoor,
                outdoor_sensor=outdoor,
                stage=DEFAULT_ROOM_STAGE,
            )
        )
    return rooms


# Comfort band around the target temperature, and the night setback.
ROOM_BAND_HALF_WIDTH_C = 2.0
ROOM_NIGHT_SETBACK_C = 2.0
_DEFAULT_DAY_START = time(7, 0)
_DEFAULT_NIGHT_START = time(22, 0)
_WINDOW_RE = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*$")


def _parse_window(profile: str | None) -> tuple[time, time] | None:
    """Read ``HH:MM-HH:MM`` from a profile name, else ``None`` (tolerant)."""
    match = _WINDOW_RE.match(profile) if isinstance(profile, str) else None
    if match is None:
        return None
    h1, m1, h2, m2 = (int(g) for g in match.groups())
    if h1 > 23 or h2 > 23 or m1 > 59 or m2 > 59:
        return None
    return time(h1, m1), time(h2, m2)


def _is_day(room: Room, local: time) -> bool:
    """Day when inside the day window (profile ``HH:MM-HH:MM``) else default."""
    window = _parse_window(room.day_profile)
    if window is None:
        night = _parse_window(room.night_profile)
        # A night window is the complement of the day window.
        window = (
            (night[1], night[0])
            if night
            else (_DEFAULT_DAY_START, _DEFAULT_NIGHT_START)
        )
    start, end = window
    if start == end:
        return True
    if start < end:
        return start <= local < end
    return local >= start or local < end


def _clamp_band(low: float, high: float) -> tuple[float, float]:
    low = max(BASE_SETPOINT_MIN_C, min(BASE_SETPOINT_MAX_C, low))
    high = max(BASE_SETPOINT_MIN_C, min(BASE_SETPOINT_MAX_C, high))
    return (low, high) if low <= high else (high, low)


def room_band(
    room: Room,
    step_times: Sequence[datetime],
    presence: Any = None,
    tz: tzinfo | None = None,
) -> list[tuple[float, float]]:
    """Return ``(t_min, t_max)`` per step.

    Day or night follows the room profile by the local time of the step
    (aware datetimes are converted with ``tz`` when given). Presence ``False``
    or ``"off"``/``"not_home"``/``"away"`` is clearly away and uses the away
    temperature; anything else (home, unknown, unavailable, None) uses
    comfort. At night the band is lowered by the night setback. Limits are
    clamped to the base setpoint range and ``t_min <= t_max`` always holds.
    """
    away = presence is False or (
        isinstance(presence, str)
        and presence.strip().lower() in ("off", "not_home", "away", "false")
    )
    band: list[tuple[float, float]] = []
    for step in step_times:
        moment = step.astimezone(tz) if tz is not None and step.tzinfo else step
        if away:
            centre = room.away_temperature_c
        else:
            centre = room.comfort_temperature_c
            if not _is_day(room, moment.time()):
                centre -= ROOM_NIGHT_SETBACK_C
        band.append(
            _clamp_band(
                centre - ROOM_BAND_HALF_WIDTH_C, centre + ROOM_BAND_HALF_WIDTH_C
            )
        )
    return band
