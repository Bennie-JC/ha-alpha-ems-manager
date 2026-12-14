"""Loader for the JSON register fixtures under ``tests/ems/discovery/fixtures``.

A fixture is a plain JSON object; adding one needs no code change. Schema::

    {
      "name": "hybrid_en",                    # unique, equals the file stem
      "vendors": ["Vendor Alpha"],            # invented vendor names
      "language": "en",                       # language of the entity names
      "cause": "a",                           # optional: regression cause a-f
      "pending": "<reason>",                  # optional: expectations that wait
                                              # for an unmerged classifier fix
                                              # (the test xfails, strictly)
      "devices": [{"id", "name", "manufacturer", "model", "via", "domain"}],
      "entities": [{"entity_id", "device_id", "name", "device_class", "unit",
                    "state_class", "entity_category", "translation_key",
                    "platform"}],
      "states": {"<entity_id>": "<state>" | {"state": .., "attributes": {..}}},
      "own_entities": ["<entity_id>"],        # ids that belong to this
                                              # integration; never selectable
      "history": {                            # optional generator params
        "load": "<entity_id>", "sources": ["<entity_id>"], ...
      },
      "expected": {
        "<role>": {"entity": "<id>" | null,   # null: nothing may be selected
                   "min_confidence": "uncertain|likely|certain",
                   "never_select": ["<id>", ...]}
      }
    }

Every ``expected`` entry must carry ``entity``, ``min_confidence`` and a
``never_select`` list. Roles are listed in :data:`ROLES`. Own entities listed
in ``own_entities`` are filtered by ``own.is_own_entity`` (looked up on the
module at call time, so a test can monkeypatch it) before any classifier runs,
exactly as the registry reader does.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from custom_components.alpha_ems_manager.ems.discovery import (
    Confidence,
    ConfigEntrySnap,
    DeviceSnap,
    EntitySnap,
    InstallationProfile,
    RegistrySnapshot,
    StateSnap,
    own,
)

FIXTURE_DIR = Path(__file__).resolve().parent.parent / "fixtures"
OWN_ENTRY_ID = "own_entry"
CONFIDENCES = ("uncertain", "likely", "certain")
CAUSES = ("a", "b", "c", "d", "e", "f")

_TOP_KEYS = {
    "name",
    "vendors",
    "language",
    "cause",
    "pending",
    "devices",
    "entities",
    "states",
    "own_entities",
    "history",
    "expected",
}
_ENTITY_KEYS = {
    "entity_id",
    "device_id",
    "name",
    "device_class",
    "unit",
    "state_class",
    "entity_category",
    "translation_key",
    "platform",
}
_DEVICE_KEYS = {"id", "name", "manufacturer", "model", "via", "domain"}


class FixtureError(ValueError):
    """The fixture file does not follow the schema."""


# --- selection extractors: role -> [(selected value, confidence | None)] -----


def _d(field: Any) -> tuple[Any, str | None]:
    return field.value, field.confidence.value


def _grid(attr: str) -> Callable[[InstallationProfile], list]:
    def pick(p: InstallationProfile) -> list:
        gm = p.grid_meter
        field = getattr(gm, attr, None) if gm else None
        return [_d(field)] if field else []

    return pick


def _each(group: str, attr: str) -> Callable[[InstallationProfile], list]:
    def pick(p: InstallationProfile) -> list:
        out = []
        for info in getattr(p, group):
            field = getattr(info, attr, None)
            if field is not None:
                out.append(_d(field))
        return out

    return pick


def _home_batteries(p: InstallationProfile) -> list:
    out = []
    for b in p.batteries:
        field = b.soc_entity or b.power_entity or b.capacity_kwh_net
        out.append((b.ref, field.confidence.value if field else None))
    return out


def _vehicles(p: InstallationProfile) -> list:
    return [
        (e.ref, e.soc_entity.confidence.value if e.soc_entity else None) for e in p.evs
    ]


def _price(p: InstallationProfile) -> list:
    return [
        (s.ref, s.kind.confidence.value if s.kind else None) for s in p.price_sources
    ]


def _pv(p: InstallationProfile) -> list:
    out = _each("pv", "power_entity")(p)
    for info in p.pv:
        out.extend((ref, None) for ref in info.string_refs)
    return out


ROLES: dict[str, Callable[[InstallationProfile], list]] = {
    "grid_power": _grid("power_entity"),
    "grid_import_power": _grid("import_power_entity"),
    "grid_export_power": _grid("export_power_entity"),
    "pv_power": _pv,
    "home_battery": _home_batteries,
    "battery_soc": _each("batteries", "soc_entity"),
    "battery_power": _each("batteries", "power_entity"),
    "battery_capacity_kwh": _each("batteries", "capacity_kwh_net"),
    "inverter": lambda p: [(i.ref, None) for i in p.inverters],
    "vehicle": _vehicles,
    "ev_soc": _each("evs", "soc_entity"),
    "charger_power": _each("chargers", "power_entity"),
    "price_source": _price,
}


@dataclass(frozen=True)
class Fixture:
    name: str
    path: Path
    vendors: tuple[str, ...]
    language: str
    cause: str | None
    pending: str | None
    snapshot: RegistrySnapshot
    own_ids: frozenset[str]
    history_params: dict[str, Any] | None
    expected: dict[str, dict[str, Any]]
    raw: dict[str, Any]


def _require(cond: bool, path: Path, msg: str) -> None:
    if not cond:
        raise FixtureError(f"{path.name}: {msg}")


def validate(raw: Any, path: Path) -> None:
    _require(isinstance(raw, dict), path, "top level must be an object")
    _require(not set(raw) - _TOP_KEYS, path, f"unknown keys {set(raw) - _TOP_KEYS}")
    for key in (
        "name",
        "vendors",
        "language",
        "devices",
        "entities",
        "states",
        "expected",
    ):
        _require(key in raw, path, f"missing key {key!r}")
    _require(raw["name"] == path.stem, path, "name must equal the file stem")
    _require(
        isinstance(raw["vendors"], list) and raw["vendors"],
        path,
        "vendors: non-empty list",
    )
    _require(isinstance(raw["language"], str) and raw["language"], path, "language")
    _require(raw.get("cause") in (None, *CAUSES), path, "cause must be a-f")
    _require(
        raw.get("pending") is None
        or (isinstance(raw["pending"], str) and raw["pending"]),
        path,
        "pending must be a non-empty string",
    )
    for d in raw["devices"]:
        _require(
            isinstance(d, dict) and {"id", "name"} <= set(d) <= _DEVICE_KEYS,
            path,
            f"bad device {d!r}",
        )
    ids = []
    for e in raw["entities"]:
        _require(
            isinstance(e, dict) and {"entity_id"} <= set(e) <= _ENTITY_KEYS,
            path,
            f"bad entity {e!r}",
        )
        ids.append(e["entity_id"])
    _require(len(ids) == len(set(ids)), path, "duplicate entity ids")
    _require(set(raw["states"]) == set(ids), path, "states must cover entities exactly")
    own_ids = raw.get("own_entities", [])
    _require(set(own_ids) <= set(ids), path, "own_entities must be entities")
    _require(isinstance(raw["expected"], dict) and raw["expected"], path, "expected")
    for role, spec in raw["expected"].items():
        _require(role in ROLES, path, f"unknown role {role!r}")
        _require(
            isinstance(spec, dict)
            and set(spec) == {"entity", "min_confidence", "never_select"},
            path,
            f"{role}: needs exactly entity, min_confidence, never_select",
        )
        _require(
            spec["entity"] is None or isinstance(spec["entity"], str),
            path,
            f"{role}: entity must be a string or null",
        )
        _require(spec["min_confidence"] in CONFIDENCES, path, f"{role}: min_confidence")
        _require(
            isinstance(spec["never_select"], list)
            and all(isinstance(x, str) for x in spec["never_select"]),
            path,
            f"{role}: never_select must be a list of strings",
        )


def _snapshot(raw: dict[str, Any]) -> RegistrySnapshot:
    entries: list[ConfigEntrySnap] = []
    devices: list[DeviceSnap] = []
    for d in raw["devices"]:
        entry_id = f"entry_{d['id']}"
        entries.append(
            ConfigEntrySnap(entry_id, d.get("domain", "test_integration"), d["name"])
        )
        devices.append(
            DeviceSnap(
                d["id"],
                d["name"],
                manufacturer=d.get("manufacturer"),
                model=d.get("model"),
                config_entry_ids=(entry_id,),
                via_device_id=d.get("via"),
            )
        )
    own_ids = set(raw.get("own_entities", []))
    context = own.build_own_context([OWN_ENTRY_ID])
    entities: list[EntitySnap] = []
    states: list[StateSnap] = []
    for e in raw["entities"]:
        eid = e["entity_id"]
        is_own = eid in own_ids
        snap = EntitySnap(
            eid,
            platform=e.get(
                "platform", context.domain if is_own else "test_integration"
            ),
            device_id=e.get("device_id"),
            device_class=e.get("device_class"),
            unit=e.get("unit"),
            original_name=e.get("name", eid.split(".", 1)[1].replace("_", " ")),
            state_class=e.get("state_class"),
            entity_category=e.get("entity_category"),
            translation_key=e.get("translation_key"),
            domain=eid.split(".", 1)[0],
            config_entry_id=OWN_ENTRY_ID if is_own else None,
            unique_id=f"{OWN_ENTRY_ID}_{eid.split('.', 1)[1]}" if is_own else None,
        )
        # Same filter as the registry reader; looked up late so tests can patch it.
        if own.is_own_entity(snap, context):
            continue
        st = raw["states"][eid]
        state, attrs = (
            (st, {}) if isinstance(st, str) else (st["state"], st.get("attributes", {}))
        )
        attrs = dict(attrs)
        if snap.unit is not None:
            attrs.setdefault("unit_of_measurement", snap.unit)
        if snap.device_class is not None:
            attrs.setdefault("device_class", snap.device_class)
        entities.append(snap)
        states.append(StateSnap(eid, state, tuple(sorted(attrs.items()))))
    return RegistrySnapshot(
        tuple(entries), tuple(devices), tuple(entities), tuple(states)
    )


def load_fixture(path: Path) -> Fixture:
    raw = json.loads(path.read_text(encoding="utf-8"))
    validate(raw, path)
    return Fixture(
        name=raw["name"],
        path=path,
        vendors=tuple(raw["vendors"]),
        language=raw["language"],
        cause=raw.get("cause"),
        pending=raw.get("pending"),
        snapshot=_snapshot(raw),
        own_ids=frozenset(raw.get("own_entities", [])),
        history_params=raw.get("history"),
        expected=raw["expected"],
        raw=raw,
    )


def fixture_paths() -> list[Path]:
    return sorted(FIXTURE_DIR.glob("*.json"))


def load_all() -> dict[str, Fixture]:
    return {p.stem: load_fixture(p) for p in fixture_paths()}


# --- selection and checking ---------------------------------------------------


def selections(profile: InstallationProfile) -> dict[str, list[tuple[Any, str | None]]]:
    return {role: pick(profile) for role, pick in ROLES.items()}


def check(fx: Fixture, profile: InstallationProfile) -> list[str]:
    """Return the violations of ``fx.expected`` (empty when conformant)."""
    problems: list[str] = []
    picked = selections(profile)
    everything = {str(v) for items in picked.values() for v, _ in items}
    leaked = everything & fx.own_ids
    if leaked:
        problems.append(f"own entities selected: {sorted(leaked)}")
    for role, spec in fx.expected.items():
        items = picked[role]
        values = [v for v, _ in items]
        want = spec["entity"]
        if want is None:
            if values:
                problems.append(f"{role}: expected nothing, got {values}")
        else:
            hit = [c for v, c in items if v == want]
            if not hit:
                problems.append(f"{role}: expected {want}, got {values}")
            elif hit[0] is not None and (
                Confidence(hit[0]).rank < Confidence(spec["min_confidence"]).rank
            ):
                problems.append(
                    f"{role}: confidence {hit[0]} < {spec['min_confidence']}"
                )
        bad = set(spec["never_select"]) & {str(v) for v in values}
        if bad:
            problems.append(f"{role}: never_select violated by {sorted(bad)}")
    return problems


# --- history generator --------------------------------------------------------


def generate_history(
    params: dict[str, Any],
) -> dict[str, tuple[str | None, list[tuple[float, float]]]]:
    """Synthetic history with a known balance.

    ``params``: ``load`` (entity id), ``sources`` (entity ids), ``unit``,
    ``start``, ``step``, ``points``, ``amplitude``, ``signed`` (sources that
    swing around zero, like a grid meter) and ``decoys`` (unrelated series).
    Sources are shifted sine waves; the load series is exactly their sum, so
    the balance residual ``load - sum(sources)`` is zero at every point.
    ``candidates`` (role -> ids, decoys first) feeds the balance test.
    """
    start = float(params.get("start", 0.0))
    step = float(params.get("step", 300.0))
    points = int(params.get("points", 288))
    amp = float(params.get("amplitude", 1000.0))
    unit = params.get("unit", "W")
    sources = list(params["sources"])
    signed = set(params.get("signed", ()))
    decoys = list(params.get("decoys", ()))
    series: dict[str, list[tuple[float, float]]] = {s: [] for s in sources + decoys}
    series[params["load"]] = []
    for k in range(points):
        ts = start + k * step
        total = 0.0
        for n, sid in enumerate(sources):
            offset = 0.0 if sid in signed else 1.5
            value = round(amp * (offset + math.sin(2 * math.pi * k / points + n)), 3)
            series[sid].append((ts, value))
            total += value
        for n, did in enumerate(decoys):
            # Unrelated shapes (other frequency and phase): they never balance.
            wave = math.sin(6 * math.pi * k / points + n + 2)
            series[did].append((ts, round(amp * (1.2 + wave), 3)))
        series[params["load"]].append((ts, round(total, 3)))
    return {eid: (unit, s) for eid, s in series.items()}


def balance_residual(
    history: dict[str, tuple[str | None, list[tuple[float, float]]]],
    load: str,
    sources: list[str],
) -> float:
    """Largest absolute ``load - sum(sources)`` over the generated points."""
    worst = 0.0
    for k, (_, lv) in enumerate(history[load][1]):
        worst = max(worst, abs(lv - sum(history[s][1][k][1] for s in sources)))
    return worst
