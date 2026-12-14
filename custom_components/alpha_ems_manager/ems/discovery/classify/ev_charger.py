"""Classify electric vehicles and EV chargers.

Pure and brand-free: only device_class, unit, domain, registry capabilities,
device grouping and name tokens are used; entity ids are never read.

It overlaps with ``ems/ev/detect.py`` (token and device-class matching for form
defaults). That module is deliberately left unchanged; this one works on the
registry snapshot and fills the profile.

Vehicles (battery ``%`` sensor, plug state, range, mileage, capacity) and
chargers (power sensor, switch, current ``number`` in ``A``) are separate
devices. A vehicle is recognised by its own evidence (a vehicle name token, or
plug, range, mileage and similar sibling entities next to the battery
sensor), so an integration without an ``ev`` name token still counts. A vehicle
without a plug state and without a link to a charger could be a PHEV or e-bike
battery, so its state of charge is ``uncertain``.

A charger is linked to a vehicle by a ``via_device`` relation, else by a shared
config entry; with several candidates the link stays empty. When a charger
device has no power sensor of its own, the power sensor comes from the one
linked, non-vehicle device that carries a charger-looking power sensor (a hub
device); several candidates stay unresolved. Own entities are removed from the
snapshot by the reader (``is_own_entity``) before any classifier runs.
"""

from __future__ import annotations

from typing import Any

from ..confidence import Confidence, Discovered, Source, discovered
from ..profile import ChargerInfo, EvInfo
from ..snapshot import DeviceSnap, EntitySnap, RegistrySnapshot
from ..vocab import (
    CAPACITY as _CAPACITY,
)
from ..vocab import CHARGE as _CHARGE
from ..vocab import (
    CHARGER as _CHARGER,
)
from ..vocab import (
    NOT_CAR as _NOT_CAR,
)
from ..vocab import (
    PLUG as _PLUG,
)
from ..vocab import (
    VEHICLE as _VEHICLE,
)
from ..vocab import (
    VEHICLE_EVIDENCE as _VEHICLE_EVIDENCE,
)
from .battery_inverter import _ENERGY_TO_KWH, _number
from .grid_pv import _POWER_UNITS, _dev_class, _entity_tokens, _tokens, _unit

SOURCE_KIND = "classifier.ev_charger"


def _src(device_id: str) -> Source:
    return Source(SOURCE_KIND, device_id)


def _found(value: Any, conf: Confidence, device_id: str) -> Discovered[Any]:
    return discovered(value, conf, _src(device_id))


class _View:
    def __init__(self, snapshot: RegistrySnapshot) -> None:
        self.devices: dict[str, DeviceSnap] = {d.device_id: d for d in snapshot.devices}
        self.states = {s.entity_id: s.state for s in snapshot.states}
        self.by_device: dict[str, list[EntitySnap]] = {}
        for e in sorted(snapshot.entities, key=lambda e: e.entity_id):
            if e.device_id and not e.disabled and not e.hidden:
                self.by_device.setdefault(e.device_id, []).append(e)

    def tokens(self, dev_id: str) -> frozenset[str]:
        d = self.devices.get(dev_id)
        out = _tokens(d.name, d.model) if d else frozenset()
        for e in self.by_device.get(dev_id, ()):
            out |= _entity_tokens(e)
        return out

    def chain(self, dev_id: str) -> set[str]:
        seen: set[str] = set()
        cur: str | None = dev_id
        while cur and cur not in seen and cur in self.devices:
            seen.add(cur)
            cur = self.devices[cur].via_device_id
        return seen

    def linked(self, a: str, b: str) -> bool:
        if a in self.chain(b) or b in self.chain(a):
            return True
        da, db = self.devices.get(a), self.devices.get(b)
        return bool(da and db and set(da.config_entry_ids) & set(db.config_entry_ids))


def _is_soc(e: EntitySnap) -> bool:
    return e.domain in ("sensor", "") and _dev_class(e) == "battery" and _unit(e) == "%"


def _plug(e: EntitySnap) -> bool:
    toks = _entity_tokens(e)
    if e.domain == "binary_sensor":
        return _dev_class(e) == "plug" or bool(toks & _PLUG)
    return e.domain == "sensor" and not _unit(e) and bool(toks & _PLUG)


def _is_vehicle(view: _View, dev_id: str) -> bool:
    """A battery sensor plus vehicle evidence, and nothing that says "not a car"."""
    ents = view.by_device.get(dev_id, ())
    if not any(_is_soc(e) for e in ents):
        return False
    toks = view.tokens(dev_id)
    if toks & _NOT_CAR:
        return False
    return bool(toks & _VEHICLE or toks & _VEHICLE_EVIDENCE)


def _link(view: _View, dev_id: str, chargers: set[str]) -> str | None:
    """The one linked charger: by via_device first, else by config entry."""
    for related in (
        lambda c: c in view.chain(dev_id) or dev_id in view.chain(c),
        lambda c: view.linked(dev_id, c),
    ):
        found = [c for c in sorted(chargers) if related(c)]
        if found:
            return found[0] if len(found) == 1 else None
    return None


def _vehicles(view: _View, chargers: set[str]) -> list[EvInfo]:
    out: list[EvInfo] = []
    for dev_id in sorted(view.by_device):
        if dev_id in chargers or not _is_vehicle(view, dev_id):
            continue
        ents = view.by_device[dev_id]
        socs = [e for e in ents if _is_soc(e)]
        plug = next((e for e in ents if _plug(e)), None)
        link = _link(view, dev_id, chargers)
        conf = Confidence.LIKELY if plug or link else Confidence.UNCERTAIN
        out.append(
            EvInfo(
                ref=dev_id,
                soc_entity=_found(socs[0].entity_id, conf, dev_id),
                capacity_kwh=_capacity(view, ents, dev_id),
                plug_entity=_found(plug.entity_id, conf, dev_id) if plug else None,
                charger_ref=link,
            )
        )
    return out


def _capacity(view: _View, ents: list[EntitySnap], dev_id: str):
    for e in ents:
        if e.domain not in ("sensor", "") or not _entity_tokens(e) & _CAPACITY:
            continue
        value, factor = (
            _number(view.states.get(e.entity_id)),
            _ENERGY_TO_KWH.get(_unit(e)),
        )
        if value is not None and factor is not None and value > 0:
            kwh = round(value * factor, 6)
            return _found(kwh, Confidence.LIKELY, dev_id)
    return None


def _charger_devices(view: _View) -> set[str]:
    cands = {
        d
        for d in view.by_device
        if view.tokens(d) & _CHARGER
        and not view.tokens(d) & _NOT_CAR
        and not _is_vehicle(view, d)
    }

    def named(d: str) -> bool:
        dev = view.devices.get(d)
        return bool(dev and _tokens(dev.name, dev.model) & _CHARGER)

    # A device that only has a charger word on an entity, and is linked to a
    # device that is named a charger, is the hub carrying that charger's sensors.
    strong = {d for d in cands if named(d)}
    return strong | {
        d for d in cands - strong if not any(view.linked(d, s) for s in strong)
    }


def _power_sensor(ents: list[EntitySnap]) -> EntitySnap | None:
    for e in ents:
        if (
            e.domain in ("sensor", "")
            and _dev_class(e) == "power"
            and _unit(e) in _POWER_UNITS
        ):
            return e
    return None


def _hub_power(view: _View, dev_id: str, chargers: set[str]) -> EntitySnap | None:
    """A charger-looking power sensor on the one linked, non-vehicle device."""
    found: list[EntitySnap] = []
    for other in sorted(view.by_device):
        if other == dev_id or other in chargers or not view.linked(dev_id, other):
            continue
        if _is_vehicle(view, other) or view.tokens(other) & _VEHICLE_EVIDENCE:
            continue
        for e in view.by_device[other]:
            toks = _entity_tokens(e)
            if (
                _power_sensor([e])
                and toks & (_CHARGER | _CHARGE)
                and not toks & _NOT_CAR
            ):
                found.append(e)
    return found[0] if len(found) == 1 else None


def _charger(view: _View, dev_id: str, chargers: set[str]) -> ChargerInfo:
    power = _power_sensor(view.by_device[dev_id])
    if power is None:
        power = _hub_power(view, dev_id, chargers)
    switch = current = None
    for e in view.by_device[dev_id]:
        if e.domain == "switch" and switch is None:
            switch = e
        elif e.domain == "number" and _unit(e) == "a" and current is None:
            current = e
    caps = dict(current.capabilities) if current else {}
    lo, hi = _number(caps.get("min")), _number(caps.get("max"))
    # Without a max capability the setting is no real limit: not a bound.
    bounds = lo is not None and hi is not None and 0 <= lo <= hi and hi > 0

    def ent(e: EntitySnap | None):
        return _found(e.entity_id, Confidence.LIKELY, dev_id) if e else None

    return ChargerInfo(
        ref=dev_id,
        power_entity=ent(power),
        switch_entity=ent(switch),
        current_entity=ent(current),
        current_min_a=_found(lo, Confidence.LIKELY, dev_id) if bounds else None,
        current_max_a=_found(hi, Confidence.LIKELY, dev_id) if bounds else None,
        steerable=_found(current is not None, Confidence.LIKELY, dev_id),
    )


def classify_ev_charger(snapshot: RegistrySnapshot) -> dict[str, Any]:
    view = _View(snapshot)
    chargers = _charger_devices(view)
    return {
        "evs": tuple(_vehicles(view, chargers)),
        "chargers": tuple(_charger(view, d, chargers) for d in sorted(chargers)),
    }
