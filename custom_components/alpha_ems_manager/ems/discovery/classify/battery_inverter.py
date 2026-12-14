"""Classify home batteries and inverters.

Pure and brand-free: only device_class, unit, domain, registry capabilities,
device grouping (including the ``via_device`` chain) and name tokens are used.
Entity ids are never read.

Battery capacity and the maximum charge and discharge power are
safety-critical, so they are never ``certain`` without a verified spec row
(``specs.py``): a ``kWh`` sensor or a number entity's ``max`` capability gives
``likely`` at best, an unverified spec row ``uncertain``.
"""

from __future__ import annotations

import math
from typing import Any

from ..capacity import SOURCE_MODEL_TABLE, SOURCE_REGISTER
from ..confidence import Confidence, Discovered, Source, discovered
from ..grouping import add_pseudo_devices, is_pseudo_id
from ..profile import BatteryInfo, InverterInfo
from ..snapshot import DeviceSnap, EntitySnap, RegistrySnapshot
from ..specs import ModelSpec, lookup_spec
from ..vocab import (
    BATTERY_EXPORT as _EXPORT,
)
from ..vocab import (
    BATTERY_IMPORT as _IMPORT,
)
from ..vocab import (
    CHARGE as _CHARGE,
)
from ..vocab import (
    CONTROL_DOMAINS as _CONTROL_DOMAINS,
)
from ..vocab import (
    DEVICE_BATTERY as _DEVICE_BATTERY,
)
from ..vocab import (
    DISCHARGE as _DISCHARGE,
)
from ..vocab import (
    EFFICIENCY as _EFFICIENCY,
)
from ..vocab import (
    GROSS as _GROSS,
)
from ..vocab import (
    HEALTH as _HEALTH,
)
from ..vocab import (
    INVERTER as _INVERTER,
)
from ..vocab import (
    MAX as _MAX,
)
from ..vocab import (
    MIN as _MIN,
)
from ..vocab import (
    MODE as _MODE,
)
from ..vocab import (
    NET as _NET,
)
from ..vocab import (
    NOT_HOME_BATTERY as _NOT_HOME_BATTERY,
)
from ..vocab import (
    ROUND_TRIP as _ROUND_TRIP,
)
from ..vocab import (
    VEHICLE_EVIDENCE as _VEHICLE_EVIDENCE,
)
from .grid_pv import (
    _dev_class,
    _entity_tokens,
    _is_counter,
    _is_power,
    _tokens,
    _unit,
)

SOURCE_KIND = "classifier.battery_inverter"

_POWER_TO_KW = {"w": 0.001, "kw": 1.0, "mw": 1000.0}
_ENERGY_TO_KWH = {"wh": 0.001, "kwh": 1.0, "mwh": 1000.0}


def _src(ref: str) -> Source:
    return Source(SOURCE_KIND, ref)


def _number(state: str | None) -> float | None:
    try:
        value = float(state)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _kw(value: object, unit: str) -> float | None:
    num = _number(value) if not isinstance(value, (int, float)) else float(value)
    factor = _POWER_TO_KW.get(unit)
    if num is None or factor is None or num <= 0:
        return None
    return round(num * factor, 6)


class _View:
    def __init__(self, snapshot: RegistrySnapshot) -> None:
        self.devices = {d.device_id: d for d in snapshot.devices}
        self.states = {s.entity_id: s.state for s in snapshot.states}
        self.entities = sorted(
            (e for e in snapshot.entities if not e.disabled and not e.hidden),
            key=lambda e: (e.original_name or "", e.entity_id),
        )
        self.by_device: dict[str, list[EntitySnap]] = {}
        for e in self.entities:
            if e.device_id:
                self.by_device.setdefault(e.device_id, []).append(e)
        self.pseudo_devices = add_pseudo_devices(self.by_device, self.entities)

    def chain(self, device_id: str | None) -> list[str]:
        """The device followed by its ``via_device`` ancestors (cycle safe)."""
        out: list[str] = []
        while device_id and device_id in self.devices and device_id not in out:
            out.append(device_id)
            device_id = self.devices[device_id].via_device_id
        return out

    def device_tokens(self, device_id: str | None) -> frozenset[str]:
        d: DeviceSnap | None = self.devices.get(device_id or "")
        return _tokens(d.name, d.model) if d else frozenset()

    def tokens(self, e: EntitySnap) -> frozenset[str]:
        return _entity_tokens(e) | self.device_tokens(e.device_id)

    def sensors(self, device_id: str) -> list[EntitySnap]:
        return [
            e
            for e in self.by_device.get(device_id, [])
            if e.domain in ("sensor", "") and e.entity_category is None
        ]

    def controls(self, device_ids: set[str]) -> list[EntitySnap]:
        return [
            e
            for d in sorted(device_ids)
            for e in self.by_device.get(d, [])
            if e.domain in _CONTROL_DOMAINS
        ]

    def children(self, device_id: str) -> set[str]:
        return {
            d for d in self.devices if d != device_id and device_id in self.chain(d)
        }


def _is_soc(e: EntitySnap, view: _View) -> bool:
    toks = view.tokens(e)
    own = _entity_tokens(e)
    # A state-of-health value is not a state of charge.
    if own & _HEALTH and not own & ({"soc", "charge", "level"}):
        return False
    return (
        e.domain in ("sensor", "")
        and e.entity_category is None
        and _dev_class(e) == "battery"
        and _unit(e) == "%"
        and not (toks & _NOT_HOME_BATTERY)
    )


def _group_of(view: _View, e: EntitySnap) -> str:
    """The real device, else the pseudo-device, else the entity itself."""
    if e.device_id:
        return e.device_id
    for pid, ents in view.by_device.items():
        if is_pseudo_id(pid) and any(x.entity_id == e.entity_id for x in ents):
            return pid
    return e.entity_id


def _group_entities(view: _View, ref: str) -> list[EntitySnap]:
    if ref in view.by_device:
        return view.by_device[ref]
    # A device-less sensor that is in no pseudo-device is its own group.
    return [e for e in view.entities if e.entity_id == ref]


def _is_vehicle(view: _View, ref: str) -> bool:
    return any(
        _entity_tokens(e) & _VEHICLE_EVIDENCE for e in _group_entities(view, ref)
    )


def _has_storage_evidence(view: _View, ref: str) -> bool:
    """A power sensor, charge/discharge counters or storage controls."""
    for e in _group_entities(view, ref):
        toks = _entity_tokens(e)
        if e.domain in ("sensor", "") and e.entity_category is None:
            if _is_power(e) and not toks & {"forecast", "estimate"}:
                return True
            if _is_counter(e) and toks & (_CHARGE | _DISCHARGE):
                return True
        elif e.domain in _CONTROL_DOMAINS and _capability(e, toks) is not None:
            return True
    return False


def _is_gadget(view: _View, ref: str) -> bool:
    """Name evidence that a battery without storage evidence is a gadget."""
    names = view.device_tokens(ref) | frozenset().union(
        *(_entity_tokens(e) for e in _group_entities(view, ref))
    )
    return bool(names & _DEVICE_BATTERY)


def _inverter_devices(view: _View) -> set[str]:
    found = {d for d in view.devices if view.device_tokens(d) & _INVERTER}
    for d, ents in view.by_device.items():
        if is_pseudo_id(d):
            continue  # weak grouping is not consumed yet
        if any(_entity_tokens(e) & _INVERTER for e in ents):
            found.add(d)
    return found


# --- control capabilities -------------------------------------------------


def _capability(e: EntitySnap, toks: frozenset[str]) -> str | None:
    unit = _unit(e)
    if e.domain == "number":
        if unit in _POWER_TO_KW:
            if toks & _DISCHARGE and not toks & _CHARGE:
                return "set_discharge_power_limit"
            if toks & _CHARGE and not toks & _DISCHARGE:
                return "set_charge_power_limit"
            if toks & _EXPORT:
                return "set_export_limit"
            if toks & _IMPORT:
                return "set_import_limit"
        if unit == "%" and "soc" in toks:
            if toks & _MIN:
                return "set_min_soc"
            if toks & _MAX:
                return "set_max_soc"
    elif e.domain == "select":
        if toks & _MODE:
            return "select_operating_mode"
    elif e.domain == "switch":
        if toks & _CHARGE and "grid" in toks:
            return "toggle_grid_charging"
        if toks & _EXPORT:
            return "toggle_export"
    return None


def _capabilities(view: _View, devices: set[str]) -> tuple[str, ...]:
    names = {
        name
        for e in view.controls(devices)
        if (name := _capability(e, _entity_tokens(e))) is not None
    }
    return tuple(sorted(names))


def _inverters(
    view: _View, inverter_ids: set[str], hybrid: set[str]
) -> tuple[InverterInfo, ...]:
    out = []
    for dev_id in sorted(inverter_ids):
        dev = view.devices.get(dev_id)
        if dev is None:
            continue
        src = _src(dev_id)

        def known(value: str | None, src: Source = src) -> Discovered[str] | None:
            return discovered(value, Confidence.CERTAIN, src) if value else None

        caps = _capabilities(view, {dev_id} | view.children(dev_id))
        out.append(
            InverterInfo(
                ref=dev_id,
                is_hybrid=(
                    discovered(True, Confidence.LIKELY, src)
                    if dev_id in hybrid
                    else None
                ),
                model=known(dev.model),
                sw_version=known(dev.sw_version),
                control_capabilities=(
                    discovered(caps, Confidence.LIKELY, src) if caps else None
                ),
            )
        )
    return tuple(out)


# --- batteries -------------------------------------------------------------


def _limit_from_numbers(
    view: _View,
    numbers: list[EntitySnap],
    toks_wanted: frozenset[str],
    other: frozenset[str],
) -> tuple[float, Confidence] | None:
    """A charge/discharge limit from number entities with a power unit."""
    best: list[tuple[float, Confidence]] = []
    for e in numbers:
        toks = _entity_tokens(e)
        unit = _unit(e)
        if e.domain != "number" or unit not in _POWER_TO_KW:
            continue
        if not toks & toks_wanted or toks & other:
            continue
        caps = dict(e.capabilities)
        top = _kw(caps.get("max"), unit)
        if top is not None:
            best.append((top, Confidence.LIKELY))
            continue
        # No max capability: the current setting is no real limit.
        current = _kw(view.states.get(e.entity_id), unit)
        if current is not None:
            best.append((current, Confidence.UNCERTAIN))
    if not best:
        return None
    values = {v for v, _ in best}
    conf = min((c for _, c in best), key=lambda c: c.rank)
    if len(values) > 1:
        conf = Confidence.UNCERTAIN
    return max(values), conf


def _capacity_from_sensors(
    view: _View, dev_ids: list[str]
) -> tuple[float, bool, Confidence] | None:
    """Capacity in kWh from an energy sensor: (value, net_reported, confidence)."""
    found: list[tuple[float, bool, Confidence]] = []
    for dev_id in dev_ids:
        for e in view.sensors(dev_id):
            toks = _entity_tokens(e)
            factor = _ENERGY_TO_KWH.get(_unit(e))
            if factor is None or "capacity" not in toks:
                continue
            if _dev_class(e) not in ("energy_storage", "energy"):
                continue
            if e.state_class == "total_increasing":
                continue
            num = _number(view.states.get(e.entity_id))
            if num is None or num <= 0:
                continue
            net = bool(toks & _NET)
            gross = bool(toks & _GROSS) and not net
            found.append(
                (
                    round(num * factor, 6),
                    net,
                    Confidence.UNCERTAIN if gross else Confidence.LIKELY,
                )
            )
    if not found:
        return None
    values = {v for v, _, _ in found}
    conf = min((c for _, _, c in found), key=lambda c: c.rank)
    if len(values) > 1:
        conf = Confidence.UNCERTAIN
    return found[0][0], all(n for _, n, _ in found), conf


def _efficiency_hint(view: _View, dev_ids: list[str]) -> float | None:
    for dev_id in dev_ids:
        for e in view.sensors(dev_id):
            toks = _entity_tokens(e)
            if not (toks & _EFFICIENCY and toks & _ROUND_TRIP):
                continue
            num = _number(view.states.get(e.entity_id))
            if num is None or num <= 0:
                continue
            frac = num / 100 if (_unit(e) == "%" or num > 1) else num
            if 0 < frac <= 1:
                return round(frac, 4)
    return None


def _battery(
    view: _View,
    ref: str,
    soc: list[EntitySnap],
    inverter_ids: set[str],
    specs: Any,
) -> tuple[BatteryInfo, str | None]:
    dev_id = soc[0].device_id or (ref if is_pseudo_id(ref) else None)
    chain = view.chain(dev_id)
    inverter_ref = next((d for d in chain if d in inverter_ids), None)
    own = [dev_id] if dev_id else []
    group = set(own) | ({inverter_ref} if inverter_ref else set())
    shared = inverter_ref == dev_id
    src = _src(ref)

    ambiguous = len(soc) > 1 or not _has_storage_evidence(view, ref)
    soc_found = discovered(
        soc[0].entity_id,
        Confidence.UNCERTAIN if ambiguous else Confidence.LIKELY,
        src,
        needs_confirmation=ambiguous,
    )

    power = [
        e
        for d in own
        for e in view.sensors(d)
        if _is_power(e)
        and not (_entity_tokens(e) & {"forecast", "estimate"})
        and (not shared or _entity_tokens(e) & ({"battery"} | _CHARGE | _DISCHARGE))
    ]
    power_found = (
        discovered(
            power[0].entity_id,
            Confidence.UNCERTAIN if len(power) > 1 else Confidence.LIKELY,
            src,
            needs_confirmation=len(power) > 1,
        )
        if power
        else None
    )

    spec: ModelSpec | None = None
    for d in chain:
        dev = view.devices[d]
        spec = lookup_spec(dev.manufacturer, dev.model, specs)
        if spec is not None:
            break
    verified = spec is not None and spec.verified

    def pick(
        spec_value: float | None,
        sensor: tuple[float, Confidence] | None,
        kind: str | None = None,
    ) -> Discovered[float] | None:
        # ``kind`` names the provenance: a verified table row is ``model_table``,
        # a sensor is a ``register``; an unverified row stays uncertain.
        if spec_value is not None and verified:
            return discovered(
                spec_value,
                Confidence.CERTAIN,
                Source(SOURCE_MODEL_TABLE, src.ref) if kind else src,
                safety_critical=True,
            )
        if sensor is not None:
            return discovered(
                sensor[0],
                sensor[1],
                Source(SOURCE_REGISTER, src.ref) if kind else src,
                safety_critical=True,
            )
        if spec_value is not None:
            return discovered(
                spec_value,
                Confidence.UNCERTAIN,
                Source(SOURCE_MODEL_TABLE, src.ref) if kind else src,
                safety_critical=True,
            )
        return None

    numbers = view.controls(group)
    charge = _limit_from_numbers(view, numbers, _CHARGE, _DISCHARGE)
    discharge = _limit_from_numbers(view, numbers, _DISCHARGE, _CHARGE)
    cap = _capacity_from_sensors(view, own)

    net_basis: Discovered[str] | None = None
    if spec is not None and verified and spec.capacity_kwh_net is not None:
        net_basis = discovered("reported", Confidence.CERTAIN, src)
    elif cap is not None:
        net_basis = discovered(
            "reported" if cap[1] else "assumed",
            Confidence.LIKELY if cap[1] else Confidence.UNCERTAIN,
            src,
            needs_confirmation=not cap[1],
        )
    eff_value = _efficiency_hint(view, own)
    if eff_value is None and spec is not None:
        eff_value = spec.round_trip_efficiency
    eff = (
        discovered(eff_value, Confidence.UNCERTAIN, src, needs_confirmation=True)
        if eff_value is not None
        else None
    )

    info = BatteryInfo(
        ref=ref,
        capacity_kwh_net=pick(
            spec.capacity_kwh_net if spec else None,
            (cap[0], cap[2]) if cap else None,
            "capacity",
        ),
        max_charge_kw=pick(spec.max_charge_kw if spec else None, charge),
        max_discharge_kw=pick(spec.max_discharge_kw if spec else None, discharge),
        soc_entity=soc_found,
        power_entity=power_found,
        net_basis=net_basis,
        round_trip_efficiency=eff,
        inverter_ref=inverter_ref,
    )
    return info, inverter_ref


def classify_battery_inverter(
    snapshot: RegistrySnapshot, specs: Any = None
) -> dict[str, Any]:
    """Return the ``inverters`` and ``batteries`` profile fields."""
    view = _View(snapshot)
    inverter_ids = _inverter_devices(view)

    groups: dict[str, list[EntitySnap]] = {}
    for e in view.entities:
        if _is_soc(e, view):
            groups.setdefault(_group_of(view, e), []).append(e)

    batteries = []
    hybrid: set[str] = set()
    for ref in sorted(groups):
        # Vehicles and gadgets are excluded by evidence; a lone SoC without
        # storage evidence stays as an uncertain battery that needs confirming.
        if _is_vehicle(view, ref) or (
            not _has_storage_evidence(view, ref) and _is_gadget(view, ref)
        ):
            continue
        info, inv = _battery(view, ref, groups[ref], inverter_ids, specs)
        batteries.append(info)
        if inv == ref:
            hybrid.add(inv)
    return {
        "inverters": _inverters(view, inverter_ids, hybrid),
        "batteries": tuple(batteries),
    }
