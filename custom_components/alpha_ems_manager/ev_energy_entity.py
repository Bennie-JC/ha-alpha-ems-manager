"""Home Assistant side of the EV energy entity check.

``ems/ev/detect.py`` is pure (no Home Assistant import); the entity registry
lookup for the platform lives here.
"""

from __future__ import annotations

from typing import Any

from .ems.ev.detect import home_battery_counter_reason


def usable_ev_energy_entity(hass: Any, entity_id: Any) -> str | None:
    """Return the configured EV energy entity id, or None when it is unusable.

    Unset or rejected by ``home_battery_counter_reason`` (a home-battery
    counter that a not yet migrated entry may still hold) gives None, so the
    caller behaves as for an unset option. One registry lookup per call.
    """
    eid = str(entity_id or "")
    if not eid:
        return None
    platform: str | None = None
    try:
        from homeassistant.helpers import entity_registry as er

        reg = er.async_get(hass).async_get(eid)
        platform = reg.platform if reg is not None else None
    except Exception:  # registry unavailable: judge by name only
        platform = None
    if home_battery_counter_reason(eid, platform) is not None:
        return None
    return eid
