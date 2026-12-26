"""Suggest EV entities from a list of Home Assistant states.

Deprecated: discovery (``option_suggestions.suggest_ev_read_options``) is the
primary source. This name matcher is only a last-resort fallback for keys that
discovery left empty (``option_suggestions.suggest_ev_fallback_options``).

Pure and brand-free: it matches device class, unit and name tokens only. The
result is used as form defaults, never applied silently.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from ..discovery import own as _own
from .const import (
    CONF_EV_CHARGE_LIMIT_ENTITY,
    CONF_EV_ENERGY_ADDED_ENTITY,
    CONF_EV_SOC_ENTITY,
    CONF_EV_STATE_ENTITY,
)

# Option keys that live in the integration ``const.py`` (not redefined here).
_KEY_CHARGER = "ev_charger_entity"
_KEY_POWER = "ev_power_entity"
_KEY_PLUG = "ev_plug_entity"
_KEY_SOC_AGE = "ev_soc_age_entity"

#: A candidate must look like it belongs to a car or charger at all; otherwise a
#: house battery or house load sensor would match on its device class alone.
_EV_TOKENS = ("ev", "car", "vehicle", "charger", "wallbox", "charging", "charge")
_SOC_TOKENS = ("soc", "state_of_charge", "battery_level", "battery")
_PLUG_TOKENS = ("plug", "cable", "connected")
# A lifetime counter survives a session; a per-session counter resets.
_LIFETIME_TOKENS = ("total", "lifetime")
_SESSION_TOKENS = ("session", "sessie", "added", "charged")
_STATE_TOKENS = ("status", "state", "charging")
# The car's own charge limit (a number or sensor in %).
_LIMIT_TOKENS = ("charge_target", "charge_limit", "target_state_of_charge")
_PLUG_STATE_TOKENS = ("plug_state",)
_SOC_AGE_TOKENS = ("vehicle_data_age", "soc_age")
_SESSION_ENERGY_TOKENS = ("sessie_energie", "session_energy", "energy_session")
#: Phrases specific enough to pass the car/charger gate without an EV token
#: (a car integration names its entities after the car, not "ev").
_STRONG_TOKENS = (
    *_LIMIT_TOKENS,
    *_PLUG_STATE_TOKENS,
    *_SOC_AGE_TOKENS,
    *_SESSION_ENERGY_TOKENS,
)


def _tokens(entity_id: str, name: str) -> list[str]:
    text = f"{entity_id.split('.', 1)[-1]} {name}".lower()
    for ch in "-.":
        text = text.replace(ch, "_")
    return [t for t in text.replace(" ", "_").split("_") if t]


def _has(tokens: list[str], wanted: tuple[str, ...]) -> bool:
    joined = "_".join(tokens)
    return any(w in tokens or (len(w) > 4 and w in joined) for w in wanted)


_CAR_SIDE_TOKENS = ("ev", "car", "vehicle", "wallbox", "charger")


def is_home_battery_counter(
    entity_id: str, friendly_name: str | None, attrs: dict[str, Any] | None = None
) -> bool:
    """Return True when the name marks a home-battery counter, not the car's.

    The tokens must contain "battery" and neither a car/charger token (other
    than the generic "charge"/"charging") nor a session-energy phrase. Pure:
    name based, no Home Assistant access.
    """
    name = friendly_name or str((attrs or {}).get("friendly_name") or "")
    tokens = _tokens(str(entity_id or ""), name)
    if "battery" not in tokens:
        return False
    return not (_has(tokens, _CAR_SIDE_TOKENS) or _has(tokens, _SESSION_ENERGY_TOKENS))


#: Registry platforms of home-battery inverter integrations (never a car).
BATTERY_INVERTER_PLATFORMS = ("alphaess",)
#: Entities known to be a home-battery counter that no name rule catches.
KNOWN_BATTERY_COUNTERS = ("sensor.alphaess_today_s_energy_charge_battery",)


def home_battery_counter_reason(
    entity_id: str,
    platform: str | None = None,
    friendly_name: str | None = None,
) -> str | None:
    """Return why an EV energy entity is a home-battery counter, else None.

    Pure: plain inputs only. Reasons: ``known_entity``, ``battery_name`` (the
    name predicate) or ``battery_platform`` (the registry platform is a
    battery inverter integration and no car-side or session token is in the
    name). ``device_class``/``state_class`` are not decisive.
    """
    eid = str(entity_id or "")
    if eid in KNOWN_BATTERY_COUNTERS:
        return "known_entity"
    if is_home_battery_counter(eid, friendly_name):
        return "battery_name"
    if str(platform or "").lower() in BATTERY_INVERTER_PLATFORMS:
        tokens = _tokens(eid, friendly_name or "")
        if not (_has(tokens, _CAR_SIDE_TOKENS) or _has(tokens, _SESSION_ENERGY_TOKENS)):
            return "battery_platform"
    return None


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


def _score(
    domain: str, entity_id: str, attrs: dict[str, Any], tokens: list[str]
) -> dict[str, int]:
    dc = str(attrs.get("device_class") or "").lower()
    unit = str(attrs.get("unit_of_measurement") or "")
    scores: dict[str, int] = {}
    limit = _has(tokens, _LIMIT_TOKENS)
    if limit and domain in ("number", "sensor"):
        scores[CONF_EV_CHARGE_LIMIT_ENTITY] = 4 + (2 if unit == "%" else 0)
        return scores
    if domain == "binary_sensor":
        s = (3 if dc in ("plug", "connectivity") else 0) + (
            2 if _has(tokens, _PLUG_TOKENS) else 0
        )
        if s:
            scores[_KEY_CHARGER] = s
        if _has(tokens, _PLUG_STATE_TOKENS):
            scores[_KEY_PLUG] = 4 + (2 if dc == "plug" else 0)
    elif domain == "sensor":
        if _has(tokens, _SOC_AGE_TOKENS):
            scores[_KEY_SOC_AGE] = 4
            return scores
        if _has(tokens, _PLUG_STATE_TOKENS):
            scores[_KEY_PLUG] = 4
        if unit == "%" or dc == "battery":
            s = (2 if dc == "battery" else 0) + (2 if unit == "%" else 0)
            if _has(tokens, _SOC_TOKENS):
                scores[CONF_EV_SOC_ENTITY] = s + 2
        if unit in ("W", "kW") or dc == "power":
            scores[_KEY_POWER] = (2 if dc == "power" else 0) + 2
        if (unit in ("kWh", "Wh") or dc == "energy") and not is_home_battery_counter(
            entity_id, str(attrs.get("friendly_name") or ""), attrs
        ):
            bonus = 0
            if attrs.get("state_class") == "total_increasing" or _has(
                tokens, _LIFETIME_TOKENS
            ):
                bonus += 2
            if _has(tokens, _SESSION_ENERGY_TOKENS):
                bonus += 2
            elif _has(tokens, _SESSION_TOKENS):
                bonus -= 2
            scores[CONF_EV_ENERGY_ADDED_ENTITY] = (
                (2 if dc == "energy" else 0) + 2 + bonus
            )
        if dc in ("", "enum") and unit == "" and _has(tokens, _STATE_TOKENS):
            scores[CONF_EV_STATE_ENTITY] = 2
    return scores


def suggest_ev_entities(
    states: Iterable[Any], own: _own.OwnContext | None = None
) -> dict[str, str]:
    """Return the best matching entity id per option key.

    ``states`` are objects with ``entity_id`` and ``attributes`` (HA states).
    Unrelated entities, and states without usable data, yield nothing. With
    ``own`` set, this integration's own entities are never suggested.
    """
    best: dict[str, tuple[int, str]] = {}
    for state in states or ():
        entity_id = getattr(state, "entity_id", None)
        if not isinstance(entity_id, str) or "." not in entity_id:
            continue
        if own is not None and _own.is_own_entity(state, own):
            continue
        attrs = getattr(state, "attributes", None) or {}
        name = str(attrs.get("friendly_name") or "")
        tokens = _tokens(entity_id, name)
        if not (_has(tokens, _EV_TOKENS) or _has(tokens, _STRONG_TOKENS)):
            continue
        domain = entity_id.split(".", 1)[0]
        for key, score in _score(domain, entity_id, attrs, tokens).items():
            # Ties keep the first (lowest entity id after sorting) for stability.
            cur = best.get(key)
            if (
                cur is None
                or score > cur[0]
                or (score == cur[0] and entity_id < cur[1])
            ):
                best[key] = (score, entity_id)
    return {key: eid for key, (_, eid) in best.items()}
