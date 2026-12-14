"""Classify climate, heat pump, boiler and temperature entities.

Pure and brand-free: only domain, device_class, unit, entity_category,
translation_key, registry device grouping, name tokens and state attributes
(``hvac_modes``, ``current_temperature``) are used; entity ids are never read
for meaning (only as references).

* Heat pump versus air-conditioning is ``likely`` only when the hvac modes (or
  name tokens) and a power sensor on the same device agree, else ``uncertain``.
* A climate entity of a vehicle is no air conditioner. It is excluded by
  evidence, not by its name: its device (or a sibling entity on the same device
  or config entry) carries plug, range, mileage or tyre evidence
  of a vehicle; a vehicle name token is only an extra signal.
* Indoor versus outdoor comes from the climate entity's ``current_temperature``
  source or a translation key; otherwise the role is ``other`` (``uncertain``).
* Weather-platform temperatures can look like outdoor sensors: ``likely`` at
  most. Diagnostic and config category sensors are never temperatures.
* ``°F`` sensors are flagged with ``needs_normalisation``.
"""

from __future__ import annotations

from typing import Any

from ..confidence import Confidence, Discovered, Source, discovered
from ..profile import BoilerInfo, ClimateInfo, TemperatureInfo
from ..snapshot import EntitySnap, RegistrySnapshot
from ..vocab import VEHICLE_EVIDENCE as _VEHICLE_EVIDENCE
from .grid_pv import _POWER_UNITS, _dev_class, _entity_tokens, _tokens, _unit

SOURCE_KIND = "classifier.thermal"

_HEAT_PUMP = frozenset({"heatpump", "heat_pump", "hp"})
_AIR_CON = frozenset({"ac", "aircon", "airconditioner", "conditioner", "split"})
_VEHICLE = frozenset({"car", "vehicle", "ev"})
_BOILER = frozenset({"boiler", "dhw", "cylinder"})
_OUTDOOR = frozenset({"outdoor", "outside", "exterior", "ambient"})
_INDOOR = frozenset({"indoor", "inside", "room", "living", "bedroom"})
_TEMP_UNITS = {"°c": "°C", "°f": "°F"}
_SKIP_CATEGORIES = frozenset({"diagnostic", "config"})


def _found(value: Any, conf: Confidence, ref: str) -> Discovered[Any]:
    return discovered(value, conf, Source(SOURCE_KIND, ref))


def _bag(*items: Any) -> frozenset[str]:
    out: set[str] = set()
    for item in items:
        out |= item
    return frozenset(out)


def _name_tokens(e: EntitySnap) -> frozenset[str]:
    tokens = set(_entity_tokens(e))
    # "heat pump" written as two words matches the joined token too.
    if {"heat", "pump"} <= tokens:
        tokens.add("heatpump")
    if {"air", "conditioner"} <= tokens or {"air", "conditioning"} <= tokens:
        tokens.add("aircon")
    return frozenset(tokens)


def _device_tokens(snapshot: RegistrySnapshot, dev_id: str | None) -> frozenset[str]:
    for d in snapshot.devices:
        if d.device_id == dev_id:
            toks = set(_tokens(d.name, d.model))
            if {"heat", "pump"} <= toks:
                toks.add("heatpump")
            return frozenset(toks)
    return frozenset()


def _attrs(state_attrs: dict[str, dict[str, Any]], entity_id: str) -> dict[str, Any]:
    return state_attrs.get(entity_id, {})


def _modes(attrs: dict[str, Any]) -> frozenset[str]:
    raw = attrs.get("hvac_modes")
    if not isinstance(raw, (list, tuple)):
        return frozenset()
    return frozenset(str(m).lower() for m in raw)


def _num(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _kind_from_modes(modes: frozenset[str]) -> str | None:
    """``heat_pump`` / ``air_conditioner`` from the modes, None when unclear.

    Heat and cool together fit both (reversible units), so they decide nothing.
    """
    heat = bool(modes & {"heat", "heat_cool"})
    cool = bool(modes & {"cool", "heat_cool"})
    if heat and cool:
        return None
    if heat:
        return "heat_pump"
    if cool:
        return "air_conditioner"
    return None


def classify_thermal(snapshot: RegistrySnapshot) -> dict[str, Any]:
    states = {s.entity_id: s.state for s in snapshot.states}
    attrs = {s.entity_id: dict(s.attributes) for s in snapshot.states}
    live = sorted(
        (e for e in snapshot.entities if not e.disabled and not e.hidden),
        key=lambda e: e.entity_id,
    )
    by_device: dict[str, list[EntitySnap]] = {}
    for e in live:
        if e.device_id:
            by_device.setdefault(e.device_id, []).append(e)

    def power_sensor(dev_id: str | None) -> EntitySnap | None:
        for e in by_device.get(dev_id or "", ()):
            if (
                e.domain == "sensor"
                and _dev_class(e) == "power"
                and _unit(e) in _POWER_UNITS
                and e.entity_category not in _SKIP_CATEGORIES
            ):
                return e
        return None

    # Vehicle evidence: plug, range, mileage ... entities. A battery level
    # alone is not evidence: thermostats and remotes carry one too.
    vehicle_devs: set[str] = set()
    vehicle_entries: set[str] = set()
    for e in live:
        if not _entity_tokens(e) & _VEHICLE_EVIDENCE:
            continue
        if e.device_id:
            vehicle_devs.add(e.device_id)
        if e.config_entry_id:
            vehicle_entries.add(e.config_entry_id)
    for d in snapshot.devices:
        if d.device_id in vehicle_devs:
            vehicle_entries.update(d.config_entry_ids)
    device_entries = {d.device_id: set(d.config_entry_ids) for d in snapshot.devices}

    def is_vehicle_climate(e: EntitySnap) -> bool:
        entries = set(device_entries.get(e.device_id or "", ()))
        if e.config_entry_id:
            entries.add(e.config_entry_id)
        return (e.device_id or "") in vehicle_devs or bool(entries & vehicle_entries)

    boiler_refs: dict[str, list[EntitySnap]] = {}
    climates: list[EntitySnap] = []
    for e in live:
        ref = e.device_id or e.entity_id
        toks = _bag(_name_tokens(e), _device_tokens(snapshot, e.device_id))
        is_boiler = (
            e.domain == "water_heater"
            or (e.domain == "climate" and bool(toks & _BOILER))
            or (e.domain == "switch" and bool(_name_tokens(e) & _BOILER))
        )
        if is_boiler:
            boiler_refs.setdefault(ref, []).append(e)
        elif (
            e.domain == "climate" and not toks & _VEHICLE and not is_vehicle_climate(e)
        ):
            climates.append(e)
    boiler_devs = {r for r in boiler_refs if r in by_device}

    # --- climate ---------------------------------------------------------
    climate_items: list[ClimateInfo] = []
    climate_devs: set[str] = set()
    for e in climates:
        ref = e.device_id or e.entity_id
        a = _attrs(attrs, e.entity_id)
        toks = _bag(_name_tokens(e), _device_tokens(snapshot, e.device_id))
        by_token = (
            "heat_pump"
            if toks & _HEAT_PUMP
            else "air_conditioner"
            if toks & _AIR_CON
            else None
        )
        by_modes = _kind_from_modes(_modes(a))
        power = power_sensor(e.device_id)
        kind = by_token or by_modes or "air_conditioner"
        known = by_token or by_modes
        conflict = by_token is not None and by_modes not in (None, by_token)
        conf = (
            Confidence.LIKELY
            if known and power is not None and not conflict
            else Confidence.UNCERTAIN
        )
        climate_items.append(
            ClimateInfo(
                ref=ref,
                kind=_found(kind, conf, ref),
                power_entity=_found(power.entity_id, Confidence.LIKELY, ref)
                if power
                else None,
                climate_entity=_found(e.entity_id, Confidence.LIKELY, ref),
            )
        )
        if e.device_id:
            climate_devs.add(e.device_id)

    # --- boilers ---------------------------------------------------------
    boiler_items: list[BoilerInfo] = []
    for ref in sorted(boiler_refs):
        ents = boiler_refs[ref]
        main = sorted(ents, key=lambda x: (x.domain != "water_heater", x.entity_id))[0]
        power = power_sensor(main.device_id)
        cap = None
        for e in by_device.get(main.device_id or "", ()):
            if (
                e.domain in ("sensor", "number")
                and _unit(e) in ("l", "liter", "litre")
                and "capacity" in _name_tokens(e)
            ):
                value = _num(states.get(e.entity_id))
                if value is not None and value > 0:
                    cap = _found(value, Confidence.LIKELY, ref)
                break
        boiler_items.append(
            BoilerInfo(
                ref=ref,
                capacity_l=cap,
                entity=_found(main.entity_id, Confidence.LIKELY, ref),
                power_entity=_found(power.entity_id, Confidence.LIKELY, ref)
                if power
                else None,
            )
        )

    # --- temperatures ----------------------------------------------------
    climate_temp: dict[str, float] = {}
    for e in climates:
        value = _num(_attrs(attrs, e.entity_id).get("current_temperature"))
        if value is not None and e.device_id:
            climate_temp[e.device_id] = value

    temps: list[TemperatureInfo] = []
    for e in live:
        if e.domain != "sensor" or _dev_class(e) != "temperature":
            continue
        if e.entity_category in _SKIP_CATEGORIES:
            continue
        unit = _TEMP_UNITS.get(_unit(e))
        if unit is None:
            continue
        toks = _name_tokens(e)
        if toks & _OUTDOOR:
            role, conf = "outdoor", Confidence.LIKELY
        elif toks & _INDOOR:
            role, conf = "indoor", Confidence.LIKELY
        elif e.platform == "weather" or "weather" in toks:
            role, conf = "outdoor", Confidence.LIKELY
        elif e.device_id in boiler_devs:
            role, conf = "boiler", Confidence.LIKELY
        elif (
            e.device_id in climate_temp
            and _num(states.get(e.entity_id)) == climate_temp[e.device_id]
        ):
            role, conf = "indoor", Confidence.LIKELY
        else:
            role, conf = "other", Confidence.UNCERTAIN
        temps.append(
            TemperatureInfo(
                ref=e.entity_id,
                role=_found(role, conf, e.entity_id),
                unit=_found(unit, Confidence.CERTAIN, e.entity_id),
                needs_normalisation=unit == "°F",
            )
        )

    return {
        "climate": tuple(sorted(climate_items, key=lambda c: c.ref)),
        "boilers": tuple(boiler_items),
        "temperatures": tuple(temps),
    }
