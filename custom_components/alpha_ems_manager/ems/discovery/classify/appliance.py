"""Classify what an energy-dashboard device is (display label only).

Pure and brand-free (no Home Assistant imports). The function is one of
``FUNCTIONS``; the mapping onto stored control roles is not done here.

Every function collects weighted signals; the best score wins:

* structural (``W_STRUCTURAL``): domain, platform, hvac modes (strong);
* name tokens, NL and EN (``W_NAME``): entity, device and user-given names;
* manufacturer and model tokens (``W_MODEL``);
* power profile shape (``W_POWER``, scaled by the matched shape score);
* area name (``W_AREA``): confirmation only, it never starts a candidate.

``score = sum(weight x signal)``, normalised by ``MAX_SCORE``. ``LIKELY``
needs ``LIKELY_MIN`` and a lead of ``MARGIN`` over the runner-up; two close
candidates, or a name that contradicts the structural signals, give
``UNCERTAIN``. ``CERTAIN`` is never used: the weights are not calibrated.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from ..confidence import Confidence, Discovered, Source, discovered
from ..snapshot import DeviceSnap, EntitySnap, RegistrySnapshot
from .grid_pv import _entity_tokens, _tokens
from .power_profile import PowerProfileSignal, Shape
from .thermal import _AIR_CON, _BOILER, _HEAT_PUMP, _kind_from_modes, _modes

SOURCE_KIND = "classifier.appliance"

BOILER = "boiler"
EV_CHARGER = "ev_charger"
AIR_CONDITIONER = "air_conditioner"
HEAT_PUMP = "heat_pump"
WASHING_MACHINE = "washing_machine"
DRYER = "dryer"
DISHWASHER = "dishwasher"
OTHER = "other"

# Order is the deterministic tie-break.
FUNCTIONS: tuple[str, ...] = (
    BOILER,
    EV_CHARGER,
    AIR_CONDITIONER,
    HEAT_PUMP,
    WASHING_MACHINE,
    DRYER,
    DISHWASHER,
    OTHER,
)

# Signal weights (one contribution per signal group and function).
W_STRUCTURAL = 3.0
W_NAME = 2.0
W_MODEL = 2.0
W_POWER = 2.0
W_AREA = 1.0
# Reversible hvac units (heat and cool) fit both climate functions weakly.
W_STRUCTURAL_SHARED = 2.0
MAX_SCORE = W_STRUCTURAL + W_NAME + W_MODEL + W_POWER + W_AREA

# Thresholds on the normalised score (score / MAX_SCORE, 0..1).
LIKELY_MIN = 0.3  # best candidate needs at least this to be LIKELY
MARGIN = 0.15  # lead over the runner-up below which the answer is UNCERTAIN

_EV_PLATFORMS = frozenset({"ocpp", "openevse", "easee", "wallbox", "zaptec", "keba"})
_EV = frozenset(
    {"evse", "ev", "charger", "charging", "wallbox", "laadpaal"}
) | frozenset({"laadstation", "laden", "laadpunt"})
_BOILER_NAMES = _BOILER | {
    "waterverwarmer",
    "warmwaterboiler",
    "warmwater",
    "waterheater",
}
_HEAT_PUMP_NAMES = _HEAT_PUMP | {"warmtepomp", "wp"}
_AIR_CON_NAMES = _AIR_CON | {"airco", "airconditioning"}
_WASHER = frozenset({"washer", "washingmachine", "wasmachine", "waschmaschine"})
_DRYER = frozenset({"dryer", "droger", "wasdroger", "tumbledryer", "drogen"})
_DISHWASHER = frozenset({"dishwasher", "vaatwasser", "vaatwasmachine"})

_NAME_SETS: dict[str, frozenset[str]] = {
    BOILER: _BOILER_NAMES,
    EV_CHARGER: _EV,
    AIR_CONDITIONER: _AIR_CON_NAMES,
    HEAT_PUMP: _HEAT_PUMP_NAMES,
    WASHING_MACHINE: _WASHER,
    DRYER: _DRYER,
    DISHWASHER: _DISHWASHER,
}

_CYCLIC = (WASHING_MACHINE, DRYER, DISHWASHER)
_THERMOSTAT = (BOILER, HEAT_PUMP, AIR_CONDITIONER)
_SHAPE_FUNCTIONS: dict[Shape, tuple[str, ...]] = {
    Shape.CYCLIC_PROGRAMME: _CYCLIC,
    Shape.LONG_CONSTANT_CHARGE: (EV_CHARGER,),
    Shape.THERMOSTAT_DUTY_CYCLE: _THERMOSTAT,
    Shape.ALWAYS_ON_STANDBY: (),
}


def _expand(tokens: frozenset[str]) -> frozenset[str]:
    """Add joined tokens for two-word names ("heat pump", "dish washer")."""
    out = set(tokens)
    if {"heat", "pump"} <= out:
        out.add("heatpump")
    if {"air", "conditioner"} <= out or {"air", "conditioning"} <= out:
        out.add("aircon")
    if {"water", "heater"} <= out:
        out.add("waterheater")
    if {"washing", "machine"} <= out:
        out.add("washingmachine")
    if {"dish", "washer"} <= out:
        out.add("dishwasher")
        out.discard("washer")
    if {"tumble", "dryer"} <= out:
        out.add("tumbledryer")
    return frozenset(out)


def _matches(tokens: frozenset[str]) -> set[str]:
    return {f for f, names in _NAME_SETS.items() if tokens & names}


def _structural(entities: list[EntitySnap], attrs: dict[str, Any]) -> dict[str, float]:
    """Functions suggested by domain, platform and hvac modes."""
    found: dict[str, float] = {}
    for e in entities:
        if e.domain == "water_heater":
            found[BOILER] = W_STRUCTURAL
        if e.platform in _EV_PLATFORMS or _tokens(e.platform) & _EV_PLATFORMS:
            found[EV_CHARGER] = W_STRUCTURAL
        if e.domain == "climate":
            kind = _kind_from_modes(_modes(attrs.get(e.entity_id, {})))
            if kind is not None:
                found[kind] = W_STRUCTURAL
            else:
                for f in (HEAT_PUMP, AIR_CONDITIONER):
                    found.setdefault(f, W_STRUCTURAL_SHARED)
    return found


def classify_appliance(
    snapshot: RegistrySnapshot,
    entity_ids: Iterable[str],
    power_profile: PowerProfileSignal | None = None,
) -> Discovered[str]:
    """Classify one device from its entities (and an optional power profile)."""
    wanted = set(entity_ids)
    entities = sorted(
        (e for e in snapshot.entities if e.entity_id in wanted),
        key=lambda e: e.entity_id,
    )
    attrs = {s.entity_id: dict(s.attributes) for s in snapshot.states}
    dev_ids = {e.device_id for e in entities if e.device_id}
    devices: list[DeviceSnap] = sorted(
        (d for d in snapshot.devices if d.device_id in dev_ids),
        key=lambda d: d.device_id,
    )
    area_names = {a.area_id: a.name for a in snapshot.areas}
    area_ids = {e.area_id for e in entities if e.area_id} | {
        d.area_id for d in devices if d.area_id
    }

    name_tokens = _expand(
        frozenset().union(
            *(_entity_tokens(e) | _tokens(e.name) for e in entities),
            *(_tokens(d.name, d.name_by_user) for d in devices),
        )
    )
    model_tokens = _expand(
        frozenset().union(*(_tokens(d.manufacturer, d.model) for d in devices))
    )
    area_tokens = _expand(
        frozenset().union(*(_tokens(area_names.get(a)) for a in area_ids))
    )

    scores: dict[str, float] = dict.fromkeys(FUNCTIONS, 0.0)
    structural = _structural(entities, attrs)
    for f, w in structural.items():
        scores[f] += w
    by_name = _matches(name_tokens)
    for f in by_name:
        scores[f] += W_NAME
    for f in _matches(model_tokens):
        scores[f] += W_MODEL
    if power_profile is not None and power_profile.matched is not None:
        weight = W_POWER * max(
            0.0, min(1.0, power_profile.scores.get(power_profile.matched, 1.0))
        )
        for f in _SHAPE_FUNCTIONS[power_profile.matched]:
            scores[f] += weight
    # Area only confirms a candidate that already has other evidence.
    for f in _matches(area_tokens):
        if scores[f] > 0:
            scores[f] += W_AREA

    ref = (
        devices[0].device_id if devices else (entities[0].entity_id if entities else "")
    )
    source = Source(SOURCE_KIND, ref or None)
    ranked = sorted(
        (f for f in FUNCTIONS if f != OTHER),
        key=lambda f: (-scores[f], FUNCTIONS.index(f)),
    )
    best = ranked[0]
    if scores[best] <= 0:
        return discovered(OTHER, Confidence.UNCERTAIN, source, needs_confirmation=True)

    top = scores[best] / MAX_SCORE
    lead = (scores[best] - scores[ranked[1]]) / MAX_SCORE
    # A name that names other functions than the structural signals contradicts them.
    conflict = bool(structural) and bool(by_name) and not (by_name & set(structural))
    likely = top >= LIKELY_MIN and lead >= MARGIN and not conflict
    conf = Confidence.LIKELY if likely else Confidence.UNCERTAIN
    return discovered(best, conf, source, needs_confirmation=not likely)
