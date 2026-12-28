"""Read-only Easee charger status (no service call, never raises).

The charger status sensor is found through the entity registry: the entries of
the configured charger device (``ev_charger_device``) with platform ``easee``,
domain ``sensor`` and translation key ``status``. Zero or several matches, or an
``unknown``/``unavailable`` state, give ``None`` (status unavailable).
"""

from __future__ import annotations

from typing import Any

from homeassistant.helpers import entity_registry as er

from .const import CONF_EV_CHARGER_DEVICE

#: The Easee integration's status sensor (``translation_key`` of its entity
#: description). An external contract: a wrong key gives ``status_unavailable``.
EASEE_PLATFORM = "easee"
STATUS_TRANSLATION_KEY = "status"

#: Status values where a resume command is needed to start charging.
STATUS_RESUMABLE = frozenset({"paused", "awaiting_start"})
STATUS_CHARGING = "charging"
#: No car plugged in: a held limit (0 A) needs no keep-alive renewal.
STATUS_DISCONNECTED = "disconnected"
#: The Easee word for a charger that waits for authorization (RFID / app). Same
#: literal as the EV status sensor state in ``ems/ev/plan_view.py`` by design.
EASEE_STATUS_AWAITING_AUTHORIZATION = "awaiting_authorization"
#: Status values where a ``start`` release is sent (once per off->on write
#: cycle). Deliberately not part of ``STATUS_RESUMABLE``.
STATUS_RELEASABLE = frozenset({EASEE_STATUS_AWAITING_AUTHORIZATION})
_NO_STATE = frozenset({"unknown", "unavailable", "", "none"})


def read_easee_status(hass: Any, options: Any) -> str | None:
    """The charger status word (lower case), or ``None`` when unavailable."""
    try:
        device_id = (options or {}).get(CONF_EV_CHARGER_DEVICE)
        if not isinstance(device_id, str) or not device_id.strip():
            return None
        entries = er.async_entries_for_device(er.async_get(hass), device_id.strip())
        matches = [
            e
            for e in entries
            if getattr(e, "platform", None) == EASEE_PLATFORM
            and getattr(e, "domain", None) == "sensor"
            and getattr(e, "translation_key", None) == STATUS_TRANSLATION_KEY
        ]
        if len(matches) != 1:
            return None
        state = hass.states.get(matches[0].entity_id)
        word = getattr(state, "state", None)
        if not isinstance(word, str):
            return None
        word = word.strip().lower()
        return None if word in _NO_STATE else word
    except Exception:
        return None
