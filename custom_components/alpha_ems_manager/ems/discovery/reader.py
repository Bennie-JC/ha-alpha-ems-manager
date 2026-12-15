"""Read-only Home Assistant registry reader for discovery.

This is the only module of the discovery package that imports Home
Assistant. It is deliberately NOT exported from ``ems/discovery/__init__.py``
(that would make the whole package import Home Assistant); callers import it
explicitly as ``ems.discovery.reader``.

Strictly read-only: it never updates a registry, calls a service or saves a
store. Missing values map to ``None``; attribute access is defensive
(``getattr`` with defaults) because registry APIs drift between HA versions.
"""

from __future__ import annotations

import json
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from ...const import DOMAIN
from . import own
from .snapshot import (
    AreaSnap,
    ConfigEntrySnap,
    DeviceSnap,
    EntitySnap,
    RegistrySnapshot,
    StateSnap,
)


def _enum_value(value: Any) -> str | None:
    if value is None:
        return None
    return str(getattr(value, "value", value))


def _json_safe(value: Any) -> Any:
    try:
        json.dumps(value)
    except (TypeError, ValueError):
        return str(value)
    return json.loads(json.dumps(value))


def _pairs(mapping: Any) -> tuple[tuple[str, object], ...]:
    if not mapping:
        return ()
    return tuple(
        (str(key), _json_safe(mapping[key])) for key in sorted(mapping, key=str)
    )


def _opt_str(value: Any) -> str | None:
    return None if value is None else str(value)


def _config_entries(hass: HomeAssistant) -> tuple[ConfigEntrySnap, ...]:
    return tuple(
        ConfigEntrySnap(
            entry_id=str(entry.entry_id),
            domain=str(entry.domain),
            title=str(getattr(entry, "title", "") or ""),
        )
        for entry in hass.config_entries.async_entries()
    )


def _areas(hass: HomeAssistant) -> tuple[AreaSnap, ...]:
    registry = ar.async_get(hass)
    out = [
        AreaSnap(
            area_id=str(area.id),
            name=str(getattr(area, "name", "") or ""),
        )
        for area in registry.areas.values()
    ]
    return tuple(sorted(out, key=lambda a: a.area_id))


def _device_config_entry_ids(dev: Any) -> tuple[str, ...]:
    """Config entry ids of a device without the deprecated multi-entry access.

    Newer HA gives a device one ``config_entry_id`` and logs a deprecation
    warning on ``config_entries`` (except for composite devices). HA 2025.1.0
    has no ``config_entry_id``, so fall back to ``config_entries`` there.
    """
    if not getattr(dev, "is_composite_device", False):
        entry_id = getattr(dev, "config_entry_id", None)
        if isinstance(entry_id, str) and entry_id:
            return (entry_id,)
    return tuple(sorted(getattr(dev, "config_entries", ())))


def _registry_devices(registry: Any) -> list[Any]:
    """Device entries without the deprecated mapping access.

    Newer HA makes ``devices`` a compatibility view whose iteration yields
    entries and whose ``.values()`` logs a deprecation warning. HA 2025.1.0
    has a plain dict, whose iteration yields ids.
    """
    devices = registry.devices
    entries = list(devices)
    if entries and isinstance(entries[0], str):
        return list(devices.values())
    return entries


def _devices(hass: HomeAssistant) -> tuple[DeviceSnap, ...]:
    registry = dr.async_get(hass)
    out = []
    for dev in _registry_devices(registry):
        name = getattr(dev, "name_by_user", None) or getattr(dev, "name", None)
        out.append(
            DeviceSnap(
                device_id=str(dev.id),
                name=str(name or ""),
                manufacturer=getattr(dev, "manufacturer", None),
                model=getattr(dev, "model", None),
                config_entry_ids=_device_config_entry_ids(dev),
                sw_version=getattr(dev, "sw_version", None),
                via_device_id=getattr(dev, "via_device_id", None),
                area_id=_opt_str(getattr(dev, "area_id", None)),
                hw_version=getattr(dev, "hw_version", None),
                entry_type=_enum_value(getattr(dev, "entry_type", None)),
                name_by_user=getattr(dev, "name_by_user", None),
            )
        )
    return tuple(sorted(out, key=lambda d: d.device_id))


def build_own_context(hass: HomeAssistant) -> own.OwnContext:
    """Own-entity context for this integration (entry ids plus const values)."""
    return own.build_own_context(
        entry.entry_id for entry in hass.config_entries.async_entries(DOMAIN)
    )


def _entities(
    hass: HomeAssistant, own_context: own.OwnContext
) -> tuple[EntitySnap, ...]:
    registry = er.async_get(hass)
    out = []
    for ent in registry.entities.values():
        if getattr(ent, "disabled_by", None) is not None:
            continue
        if own.is_own_entity(ent, own_context):
            # Never offer this integration's own entities as candidates.
            continue
        original_dc = _enum_value(getattr(ent, "original_device_class", None))
        device_class = _enum_value(getattr(ent, "device_class", None)) or original_dc
        unit = getattr(ent, "unit_of_measurement", None) or getattr(
            ent, "original_unit_of_measurement", None
        )
        out.append(
            EntitySnap(
                entity_id=ent.entity_id,
                platform=str(getattr(ent, "platform", "") or ""),
                device_id=getattr(ent, "device_id", None),
                device_class=device_class,
                unit=unit,
                original_name=getattr(ent, "original_name", None),
                disabled=False,
                domain=ent.entity_id.split(".", 1)[0],
                original_device_class=original_dc,
                entity_category=_enum_value(getattr(ent, "entity_category", None)),
                translation_key=getattr(ent, "translation_key", None),
                hidden=getattr(ent, "hidden_by", None) is not None,
                capabilities=_pairs(getattr(ent, "capabilities", None)),
                area_id=_opt_str(getattr(ent, "area_id", None)),
                unique_id=_opt_str(getattr(ent, "unique_id", None)),
                config_entry_id=_opt_str(getattr(ent, "config_entry_id", None)),
                has_entity_name=getattr(ent, "has_entity_name", None),
                name=getattr(ent, "name", None),
            )
        )
    return tuple(sorted(out, key=lambda e: e.entity_id))


def _states(hass: HomeAssistant, entity_ids: set[str]) -> tuple[StateSnap, ...]:
    out = []
    for state in hass.states.async_all():
        if state.entity_id not in entity_ids:
            continue
        out.append(
            StateSnap(
                entity_id=state.entity_id,
                state=str(state.state),
                attributes=_pairs(dict(state.attributes)),
            )
        )
    return tuple(sorted(out, key=lambda s: s.entity_id))


def read_snapshot(hass: HomeAssistant) -> RegistrySnapshot:
    """Build an immutable snapshot of the registries and current states.

    States are kept only for entities that survive the disabled filter, plus
    entities that have a state but no registry entry (YAML entities).
    """
    own_context = build_own_context(hass)
    entities = _entities(hass, own_context)
    registry = er.async_get(hass)
    disabled = {
        eid
        for eid, ent in registry.entities.items()
        if getattr(ent, "disabled_by", None) is not None
        or own.is_own_entity(ent, own_context)
    }
    wanted = {
        s.entity_id
        for s in hass.states.async_all()
        if not own.is_own_entity(s, own_context)
    } - disabled
    return RegistrySnapshot(
        config_entries=_config_entries(hass),
        devices=_devices(hass),
        entities=entities,
        states=_states(hass, wanted),
        areas=_areas(hass),
    )


async def async_read_snapshot(hass: HomeAssistant) -> RegistrySnapshot:
    """Build the snapshot; see :func:`read_snapshot` (it has no awaits)."""
    return read_snapshot(hass)
