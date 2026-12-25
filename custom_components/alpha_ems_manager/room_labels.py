"""Readable room labels for entities and the options flow."""

from __future__ import annotations

from homeassistant.core import HomeAssistant

from .ems.execution.rooms import Room


def room_label(hass: HomeAssistant | None, room: Room) -> str:
    """Return a readable name for a room.

    A configured name wins. A room without one carries its airco entity id as
    name; that is never shown: the airco's friendly name is used, else the room
    id.
    """
    if room.name and room.name != room.airco_entity:
        return room.name
    state = hass.states.get(room.airco_entity) if hass is not None else None
    friendly = state.attributes.get("friendly_name") if state is not None else None
    if isinstance(friendly, str) and friendly.strip():
        return friendly.strip()
    return room.id
