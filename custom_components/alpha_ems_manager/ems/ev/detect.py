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
from .const import CONF_EV_ENERGY_ADDED_ENTITY, CONF_EV_SOC_ENTITY, CONF_EV_STATE_ENTITY

# Option keys that live in the integration ``const.py`` (not redefined here).
_KEY_CHARGER = "ev_charger_entity"
_KEY_POWER = "ev_power_entity"

#: A candidate must look like it belongs to a car or charger at all; otherwise a
#: house battery or house load sensor would match on its device class alone.
_EV_TOKENS = ("ev", "car", "vehicle", "charger", "wallbox", "charging", "charge")
_SOC_TOKENS = ("soc", "state_of_charge", "battery_level", "battery")
_PLUG_TOKENS = ("plug", "cable", "connected")
# A lifetime counter survives a session; a per-session counter resets.
_LIFETIME_TOKENS = ("total", "lifetime")
_SESSION_TOKENS = ("session", "added", "charged")
_STATE_TOKENS = ("status", "state", "charging")


def _tokens(entity_id: str, name: str) -> list[str]:
    text = f"{entity_id.split('.', 1)[-1]} {name}".lower()
    for ch in "-.":
        text = text.replace(ch, "_")
    return [t for t in text.replace(" ", "_").split("_") if t]


def _has(tokens: list[str], wanted: tuple[str, ...]) -> bool:
    joined = "_".join(tokens)
    return any(w in tokens or (len(w) > 4 and w in joined) for w in wanted)


def _score(domain: str, attrs: dict[str, Any], tokens: list[str]) -> dict[str, int]:
    dc = str(attrs.get("device_class") or "").lower()
    unit = str(attrs.get("unit_of_measurement") or "")
    scores: dict[str, int] = {}
    if domain == "binary_sensor":
        s = (3 if dc in ("plug", "connectivity") else 0) + (
            2 if _has(tokens, _PLUG_TOKENS) else 0
        )
        if s:
            scores[_KEY_CHARGER] = s
    elif domain == "sensor":
        if unit == "%" or dc == "battery":
            s = (2 if dc == "battery" else 0) + (2 if unit == "%" else 0)
            if _has(tokens, _SOC_TOKENS):
                scores[CONF_EV_SOC_ENTITY] = s + 2
        if unit in ("W", "kW") or dc == "power":
            scores[_KEY_POWER] = (2 if dc == "power" else 0) + 2
        if unit in ("kWh", "Wh") or dc == "energy":
            bonus = 0
            if attrs.get("state_class") == "total_increasing" or _has(
                tokens, _LIFETIME_TOKENS
            ):
                bonus += 2
            if _has(tokens, _SESSION_TOKENS):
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
        if not _has(tokens, _EV_TOKENS):
            continue
        for key, score in _score(entity_id.split(".", 1)[0], attrs, tokens).items():
            # Ties keep the first (lowest entity id after sorting) for stability.
            cur = best.get(key)
            if (
                cur is None
                or score > cur[0]
                or (score == cur[0] and entity_id < cur[1])
            ):
                best[key] = (score, entity_id)
    return {key: eid for key, (_, eid) in best.items()}
