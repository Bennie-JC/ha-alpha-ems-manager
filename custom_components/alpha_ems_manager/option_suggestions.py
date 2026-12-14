"""Suggest option values from the discovery profile.

No writes; only ``async_read_history`` touches Home Assistant (the recorder).
A suggestion is only a form prefill; the user still has to submit it.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import (
    CONF_BATTERY_CAPACITY_KWH,
    CONF_BATTERY_MAX_CHARGE_KW,
    CONF_BATTERY_MAX_DISCHARGE_KW,
    CONF_BATTERY_POWER_ENTITY,
    CONF_BATTERY_POWER_SIGN,
    CONF_BATTERY_SOC_ENTITY,
    CONF_DAILY_HOUSE_LOAD_ENTITY,
    CONF_EV_POWER_ENTITY,
    CONF_GRID_EXPORT_ENERGY_ENTITY,
    CONF_GRID_POWER_ENTITY,
    CONF_GRID_POWER_SIGN,
    CONF_HOUSE_LOAD_ENTITY,
    CONF_PV_POWER_ENTITY,
    SIGN_BATTERY_NEGATIVE_IS_CHARGE,
    SIGN_BATTERY_POSITIVE_IS_CHARGE,
    SIGN_GRID_NEGATIVE_IS_IMPORT,
    SIGN_GRID_POSITIVE_IS_IMPORT,
)
from .ems.discovery.capacity import (
    SOURCE_ATTRIBUTE,
    SOURCE_MODEL_TABLE,
    SOURCE_REGISTER,
    CapacityResolution,
    resolve_capacity,
)
from .ems.discovery.confidence import Confidence, is_auto_accepted
from .ems.discovery.own import OwnContext
from .ems.discovery.profile import InstallationProfile
from .ems.discovery.signs import (
    CHARGE_POSITIVE,
    DISCHARGE_POSITIVE,
    EXPORT_POSITIVE,
    IMPORT_POSITIVE,
    Sample,
    SignResult,
    convert_samples,
    detect_battery_sign,
    detect_grid_sign,
)
from .ems.ev.const import CONF_EV_SOC_ENTITY, CONF_EV_STATE_ENTITY
from .ems.ev.detect import suggest_ev_entities

_CAPACITY_KINDS = (SOURCE_REGISTER, SOURCE_ATTRIBUTE, SOURCE_MODEL_TABLE)
_BATTERY_FIELDS = (
    (CONF_BATTERY_CAPACITY_KWH, "capacity_kwh_net"),
    (CONF_BATTERY_MAX_CHARGE_KW, "max_charge_kw"),
    (CONF_BATTERY_MAX_DISCHARGE_KW, "max_discharge_kw"),
)


def _accepted_systems(batteries: Sequence[Any]) -> list[Any]:
    """Battery systems that are accepted: a SoC sensor that needs confirming is not."""
    return [
        b for b in batteries if b.soc_entity is None or is_auto_accepted(b.soc_entity)
    ]


def _value(battery: Any, attr: str) -> float | None:
    item = getattr(battery, attr)
    if item is None or not is_auto_accepted(item):
        return None
    value = float(item.value)
    return value if value > 0 else None


def suggest_battery_options(
    profile: InstallationProfile | None,
    options: Mapping[str, Any],
    data: Mapping[str, Any],
) -> dict[str, Any]:
    """Return suggested battery option values for keys that were never stored.

    A key present in ``options`` or ``data`` -- including an explicit ``None``
    the user left by clearing the field -- is never suggested. Unless exactly one
    battery system is accepted the result is empty (zero or several systems:
    the wizard asks); values of several systems are never summed.
    """
    if profile is None or not profile.batteries:
        return {}
    systems = _accepted_systems(profile.batteries)
    if len(systems) != 1:
        return {}
    battery = systems[0]
    suggestions: dict[str, Any] = {}
    for key, attr in _BATTERY_FIELDS:
        if key in options or key in data:
            continue
        value = _value(battery, attr)
        if value is not None:
            suggestions[key] = value
    return suggestions


def suggest_battery_capacity(
    profile: InstallationProfile | None,
    options: Mapping[str, Any],
    data: Mapping[str, Any],
    learned_kwh: float | None = None,
) -> CapacityResolution:
    """Resolve the battery capacity with source, confidence and a visible reason.

    A stored capacity wins (an explicit ``None`` counts as not stored). Else the
    sole accepted battery system's register or model table value, else a learned
    value; with none of them the result is ``unconfirmed`` and carries no value.
    """
    stored = options.get(CONF_BATTERY_CAPACITY_KWH, data.get(CONF_BATTERY_CAPACITY_KWH))
    item = None
    systems = _accepted_systems(profile.batteries) if profile is not None else []
    if len(systems) == 1:
        item = systems[0].capacity_kwh_net
    kind = getattr(getattr(item, "source", None), "kind", None)
    return resolve_capacity(
        stored if isinstance(stored, (int, float)) else None,
        float(item.value) if item is not None else None,
        kind if kind in _CAPACITY_KINDS else SOURCE_REGISTER,
        item.confidence if item is not None else None,
        learned_kwh,
    )


def suggest_sole_entry(
    key: str,
    entries: Sequence[Mapping[str, Any]],
    options: Mapping[str, Any],
    data: Mapping[str, Any],
) -> str | None:
    """Return the id of the only selectable config entry for a never-stored key.

    Zero or several entries give no suggestion. A key present in ``options`` or
    ``data`` -- including an explicit ``None`` -- is never overridden.
    """
    if key in options or key in data or len(entries) != 1:
        return None
    return str(entries[0]["value"])


def _usable_entity(item: Any) -> str | None:
    """Return the entity id of an accepted, not lowest-confidence item, else None."""
    if item is None or not is_auto_accepted(item):
        return None
    if item.confidence.rank <= Confidence.UNCERTAIN.rank or not item.value:
        return None
    return str(item.value)


def _first_entity(sections: Sequence[Any], attr: str) -> str | None:
    for section in sections:
        entity = _usable_entity(getattr(section, attr, None))
        if entity is not None:
            return entity
    return None


def detected_source_entities(
    profile: InstallationProfile | None,
) -> dict[str, str]:
    """Return the discovered battery, PV, grid and house-load sensors by option key.

    Items that need confirmation or have the lowest confidence are left out.
    """
    if profile is None:
        return {}
    grid = [profile.grid_meter] if profile.grid_meter is not None else []
    load = [profile.house_load] if profile.house_load is not None else []
    batteries = list(profile.batteries or ())
    found = {
        CONF_BATTERY_SOC_ENTITY: _first_entity(batteries, "soc_entity"),
        CONF_BATTERY_POWER_ENTITY: _first_entity(batteries, "power_entity"),
        CONF_PV_POWER_ENTITY: _first_entity(list(profile.pv or ()), "power_entity"),
        CONF_GRID_POWER_ENTITY: _first_entity(grid, "power_entity"),
        CONF_HOUSE_LOAD_ENTITY: _first_entity(load, "power_entity"),
    }
    return {key: entity for key, entity in found.items() if entity is not None}


def suggest_source_options(
    profile: InstallationProfile | None,
    options: Mapping[str, Any],
    data: Mapping[str, Any],
) -> dict[str, Any]:
    """Return discovered source sensors for keys that were never stored.

    A key present in ``options`` or ``data`` -- an explicit ``None`` included --
    is never suggested.
    """
    return {
        key: entity
        for key, entity in detected_source_entities(profile).items()
        if key not in options and key not in data
    }


def suggest_ev_read_options(
    profile: InstallationProfile | None,
    options: Mapping[str, Any],
    data: Mapping[str, Any],
) -> dict[str, str]:
    """Return read-only EV sources for keys that were never stored.

    EV SoC, the plug sensor and the charger power sensor. Nothing here selects a
    control entity. A stored key, an explicit ``None`` included, is never
    suggested; neither is an item that needs confirmation or has the lowest
    confidence.
    """
    if profile is None:
        return {}
    found = {
        CONF_EV_SOC_ENTITY: _first_entity(list(profile.evs or ()), "soc_entity"),
        CONF_EV_STATE_ENTITY: _first_entity(list(profile.evs or ()), "plug_entity"),
        CONF_EV_POWER_ENTITY: _first_entity(
            list(profile.chargers or ()), "power_entity"
        ),
    }
    return {
        key: entity
        for key, entity in found.items()
        if entity is not None and key not in options and key not in data
    }


def suggest_ev_fallback_options(
    profile: InstallationProfile | None,
    states: Iterable[Any],
    own: OwnContext | None,
    options: Mapping[str, Any],
    data: Mapping[str, Any],
    discovered: Mapping[str, Any],
) -> dict[str, str]:
    """Return last-resort EV prefills from the legacy name matcher.

    Only keys that discovery left empty and that were never stored are filled.
    Own entities and the discovered home-battery, PV, grid and house-load
    sensors are never offered. The result is a form prefill only; nothing here
    is accepted automatically.
    """
    excluded = set(detected_source_entities(profile).values())
    candidates = [
        state
        for state in states or ()
        if getattr(state, "entity_id", None) not in excluded
    ]
    return {
        key: entity_id
        for key, entity_id in suggest_ev_entities(candidates, own=own).items()
        if not discovered.get(key) and key not in options and key not in data
    }


#: Suggestion keys for sources that have no option field yet. They are read-only
#: hints for the UI, never stored option keys.
SUGGEST_PRICE_SOURCE = "price_source"
SUGGEST_BOILER_ENTITY = "boiler_entity"
SUGGEST_BOILER_POWER = "boiler_power_entity"
SUGGEST_AIRCO_ENTITY = "airco_entity"
SUGGEST_AIRCO_POWER = "airco_power_entity"


def suggest_price_source(profile: InstallationProfile | None) -> str | None:
    """Return the best generic market-price entity, whatever integration made it.

    Only a source with future prices and at least ``likely`` confidence counts;
    the integration that provides it is never looked at. An export tariff is
    never the market price, so only import or undirected sources count.
    """
    if profile is None:
        return None
    for source in profile.price_sources or ():
        if not source.has_future_prices:
            continue
        if getattr(source.direction, "value", None) == "export":
            continue
        if _usable_entity(source.kind) is not None:
            return str(source.ref)
    return None


def suggest_thermal_sources(profile: InstallationProfile | None) -> dict[str, str]:
    """Return boiler and airco entities, only where confidence is reliable.

    A heat pump is not an airco. A low-confidence item gives no suggestion.
    """
    if profile is None:
        return {}
    airco = [
        c
        for c in profile.climate or ()
        if getattr(c.kind, "value", None) != "heat_pump"
    ]
    boilers = list(profile.boilers or ())
    found = {
        SUGGEST_BOILER_ENTITY: _first_entity(boilers, "entity"),
        SUGGEST_BOILER_POWER: _first_entity(boilers, "power_entity"),
        SUGGEST_AIRCO_ENTITY: _first_entity(airco, "climate_entity"),
        SUGGEST_AIRCO_POWER: _first_entity(airco, "power_entity"),
    }
    return {key: entity for key, entity in found.items() if entity is not None}


def suggest_grid_energy_options(
    profile: InstallationProfile | None,
    options: Mapping[str, Any],
    data: Mapping[str, Any],
) -> dict[str, Any]:
    """Return suggested grid export meter and daily house-load total entities.

    Only auto-accepted discovered values, and only for keys never stored; a key
    present in ``options`` or ``data`` (an explicit ``None`` included) wins.
    """
    if profile is None:
        return {}
    candidates = (
        (CONF_GRID_EXPORT_ENERGY_ENTITY, profile.grid_meter, "export_energy_entity"),
        (CONF_DAILY_HOUSE_LOAD_ENTITY, profile.house_load, "daily_energy_entity"),
    )
    suggestions: dict[str, Any] = {}
    for key, section, attr in candidates:
        if section is None or key in options or key in data:
            continue
        item = getattr(section, attr)
        if item is None or not is_auto_accepted(item) or not item.value:
            continue
        suggestions[key] = item.value
    return suggestions


# ---------------------------------------------------------------------------
# Power sign suggestions
# ---------------------------------------------------------------------------

#: Window of recorder history read to judge a sign, and its time limit.
SIGN_HISTORY_HOURS = 24
SIGN_HISTORY_TIMEOUT_S = 20.0
#: Below this peak power (W) the series is idle and proves nothing.
MIN_PEAK_POWER_W = 100.0

#: Sign result -> option value of the options form.
_BATTERY_VALUE = {
    CHARGE_POSITIVE: SIGN_BATTERY_POSITIVE_IS_CHARGE,
    DISCHARGE_POSITIVE: SIGN_BATTERY_NEGATIVE_IS_CHARGE,
}
_GRID_VALUE = {
    IMPORT_POSITIVE: SIGN_GRID_POSITIVE_IS_IMPORT,
    EXPORT_POSITIVE: SIGN_GRID_NEGATIVE_IS_IMPORT,
}

#: ``entity_id -> (unit, samples)``.
History = dict[str, tuple[str | None, list[Sample]]]
HistoryReader = Callable[[HomeAssistant, Sequence[str]], Awaitable[History]]


@dataclass(frozen=True)
class SignSuggestion:
    """A suggested option value and where it came from (``discovery``/``history``)."""

    key: str
    value: str
    basis: str


def _read_history_sync(
    hass: HomeAssistant, entity_ids: Sequence[str], start: datetime, end: datetime
) -> History:
    """Blocking recorder read; runs in the recorder executor."""
    from homeassistant.components.recorder import history

    out: History = {}
    for entity_id in entity_ids:
        states = history.state_changes_during_period(
            hass, start, end, entity_id, include_start_time_state=True
        ).get(entity_id, [])
        samples: list[Sample] = []
        unit: str | None = None
        for state in states:
            try:
                value = float(state.state)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(value):
                continue
            unit = state.attributes.get("unit_of_measurement", unit)
            samples.append((state.last_changed.timestamp(), value))
        out[entity_id] = (unit, samples)
    return out


async def async_read_history(hass: HomeAssistant, entity_ids: Sequence[str]) -> History:
    """Read recent numeric history; ``{}`` when the recorder is not loaded.

    The single place that touches the recorder. The blocking query runs in the
    recorder's executor, never on the event loop. Errors propagate to the caller,
    which treats them as "no suggestion".
    """
    if "recorder" not in hass.config.components or not entity_ids:
        return {}
    from homeassistant.components.recorder import get_instance

    end = dt_util.utcnow()
    start = end - timedelta(hours=SIGN_HISTORY_HOURS)
    async with asyncio.timeout(SIGN_HISTORY_TIMEOUT_S):
        return await get_instance(hass).async_add_executor_job(
            _read_history_sync, hass, tuple(entity_ids), start, end
        )


def _power_w(history: History, entity_id: str | None) -> list[Sample]:
    if not entity_id or entity_id not in history:
        return []
    unit, samples = history[entity_id]
    return convert_samples(samples, unit)


def _soc(history: History, entity_id: str | None) -> list[Sample]:
    if not entity_id or entity_id not in history:
        return []
    return list(history[entity_id][1])


def _usable(result: SignResult, series: Sequence[Sample]) -> bool:
    peak = max((abs(v) for _, v in series), default=0.0)
    return (
        result.convention is not None
        and result.confidence is not Confidence.UNCERTAIN
        and peak >= MIN_PEAK_POWER_W
    )


def _stored(key: str, options: Mapping[str, Any], data: Mapping[str, Any]) -> bool:
    return key in options or key in data


def _entity(key: str, options: Mapping[str, Any], data: Mapping[str, Any]) -> Any:
    return options.get(key, data.get(key))


def sign_history_entities(
    options: Mapping[str, Any], data: Mapping[str, Any]
) -> tuple[str, ...]:
    """The entities whose history a sign suggestion could use, configured only."""
    keys = (
        CONF_BATTERY_POWER_ENTITY,
        CONF_BATTERY_SOC_ENTITY,
        CONF_GRID_POWER_ENTITY,
        CONF_PV_POWER_ENTITY,
        CONF_HOUSE_LOAD_ENTITY,
    )
    found = [_entity(k, options, data) for k in keys]
    return tuple(dict.fromkeys(e for e in found if isinstance(e, str) and e))


def suggest_signs(
    profile: InstallationProfile | None,
    options: Mapping[str, Any],
    data: Mapping[str, Any],
    history: History,
) -> list[SignSuggestion]:
    """Suggest the battery and grid sign; a stored sign is never suggested again."""
    found: list[SignSuggestion] = []

    if not _stored(CONF_GRID_POWER_SIGN, options, data):
        meter = profile.grid_meter if profile is not None else None
        item = meter.sign_convention if meter is not None else None
        value = _GRID_VALUE.get(item.value) if item is not None else None
        if value is not None and is_auto_accepted(item):
            found.append(SignSuggestion(CONF_GRID_POWER_SIGN, value, "discovery"))
        else:
            grid = _power_w(history, _entity(CONF_GRID_POWER_ENTITY, options, data))
            pv = _power_w(history, _entity(CONF_PV_POWER_ENTITY, options, data))
            load = _power_w(history, _entity(CONF_HOUSE_LOAD_ENTITY, options, data))
            if grid and pv and load:
                result = detect_grid_sign(grid, pv, load)
                value = _GRID_VALUE.get(result.convention or "")
                if value is not None and _usable(result, grid):
                    found.append(SignSuggestion(CONF_GRID_POWER_SIGN, value, "history"))

    if not _stored(CONF_BATTERY_POWER_SIGN, options, data):
        power = _power_w(history, _entity(CONF_BATTERY_POWER_ENTITY, options, data))
        soc = _soc(history, _entity(CONF_BATTERY_SOC_ENTITY, options, data))
        if power and soc:
            result = detect_battery_sign(power, soc)
            value = _BATTERY_VALUE.get(result.convention or "")
            if value is not None and _usable(result, power):
                found.append(SignSuggestion(CONF_BATTERY_POWER_SIGN, value, "history"))
    return found
