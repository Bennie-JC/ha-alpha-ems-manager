"""Classify the grid meter, house load, PV production and PV forecast.

Pure and brand-free: only device_class, unit, state_class, device grouping,
translation keys and name tokens (a weak hint) are used. Entity ids are never
read, so a renamed entity id with identical metadata gives the same result.
A grid connection limit is never inferred.
"""

from __future__ import annotations

import re
from typing import Any

from ..confidence import Confidence, Discovered, Source, combine, discovered
from ..grouping import add_pseudo_devices, is_pseudo_id
from ..profile import (
    GridMeterInfo,
    HouseLoadInfo,
    PvBalanceReady,
    PvForecastInfo,
    PvInfo,
)
from ..scoring import Candidate, Evidence, best_candidate
from ..snapshot import DeviceSnap, EntitySnap, RegistrySnapshot
from ..vocab import (
    DAILY as _DAILY,
)
from ..vocab import (
    ENERGY_UNITS as _ENERGY_UNITS,
)
from ..vocab import (
    EXPORT as _EXPORT,
)
from ..vocab import (
    FORECAST as _FORECAST,
)
from ..vocab import (
    FORECAST_ATTRS as _FORECAST_ATTRS,
)
from ..vocab import (
    GRID as _GRID,
)
from ..vocab import (
    IMPORT as _IMPORT,
)
from ..vocab import (
    INVERTER as _INVERTER,
)
from ..vocab import (
    LOAD as _LOAD,
)
from ..vocab import (
    METER as _METER,
)
from ..vocab import (
    OTHER_ASSET as _OTHER_ASSET,
)
from ..vocab import (
    PHASE as _PHASE,
)
from ..vocab import (
    POWER_UNITS as _POWER_UNITS,
)
from ..vocab import (
    PV as _PV,
)
from ..vocab import (
    tokenize,
)

SOURCE_KIND = "classifier.grid_pv"

# PV string tokens of hybrid inverters, e.g. "pv1" or "mppt2".
_PV_STRING = re.compile(r"^(pv|mppt)\d+$")
# Per-phase sensors: "l1", "phase 2", "fase 3".
_PHASE_TOKEN = re.compile(r"^(l|ph|phase|fase)[123]$")
_DEVICELESS = "deviceless"
_DIRECTIONS = ("signed", "import", "export")


def _tokens(*texts: str | None) -> frozenset[str]:
    return tokenize(*texts)


def _is_pv_token_set(toks: frozenset[str]) -> bool:
    return bool(toks & _PV) or any(_PV_STRING.match(t) for t in toks)


def _entity_tokens(e: EntitySnap) -> frozenset[str]:
    return _tokens(e.translation_key, e.original_name)


def _dev_class(e: EntitySnap) -> str | None:
    return e.device_class or e.original_device_class


def _unit(e: EntitySnap) -> str:
    return (e.unit or "").strip().lower()


def _is_power(e: EntitySnap) -> bool:
    return _dev_class(e) == "power" and _unit(e) in _POWER_UNITS


def _is_energy(e: EntitySnap) -> bool:
    return _dev_class(e) == "energy" and _unit(e) in _ENERGY_UNITS


def _is_counter(e: EntitySnap) -> bool:
    return _is_energy(e) and e.state_class == "total_increasing"


def _usable(e: EntitySnap) -> bool:
    return (
        e.domain in ("sensor", "")
        and not e.disabled
        and not e.hidden
        and e.entity_category is None
    )


def _src(e: EntitySnap) -> Source:
    # Reference the device (stable) rather than an entity id.
    return Source(SOURCE_KIND, e.device_id or e.entity_id)


def _key(e: EntitySnap) -> tuple[str, str]:
    return (e.original_name or "", e.entity_id)


class _View:
    def __init__(self, snapshot: RegistrySnapshot) -> None:
        self.devices = {d.device_id: d for d in snapshot.devices}
        self.entities = sorted((e for e in snapshot.entities if _usable(e)), key=_key)
        self.attrs = {s.entity_id: dict(s.attributes) for s in snapshot.states}
        self.by_device: dict[str, list[EntitySnap]] = {}
        for e in self.entities:
            if e.device_id:
                self.by_device.setdefault(e.device_id, []).append(e)
        self.pseudo_devices = add_pseudo_devices(self.by_device, self.entities)
        self.pseudo_members = {
            i for g in self.pseudo_devices.values() for i in g.entity_ids
        }

    def device_tokens(self, device_id: str | None) -> frozenset[str]:
        d: DeviceSnap | None = self.devices.get(device_id or "")
        return _tokens(d.name, d.model) if d else frozenset()

    def is_forecast(self, e: EntitySnap) -> bool:
        if _entity_tokens(e) & _FORECAST:
            return True
        return bool(
            _FORECAST_ATTRS & {k.lower() for k in self.attrs.get(e.entity_id, {})}
        )


def _found(value: str, conf: Confidence, src: Source, *, confirm: bool = False):
    return discovered(value, conf, src, needs_confirmation=confirm)


def _counters(
    view: _View, device_id: str | None, own: frozenset[str], other: frozenset[str]
) -> list[EntitySnap]:
    """Counters of ``device_id`` whose name has ``own`` but not ``other`` tokens."""
    if not device_id:
        return []
    return [
        e
        for e in view.by_device.get(device_id, [])
        if _is_counter(e)
        and not _is_phase(_entity_tokens(e))
        and _entity_tokens(e) & own
        and not _entity_tokens(e) & other
    ]


def _export_counter(
    view: _View, device_id: str | None, conf: Confidence
) -> Discovered[str] | None:
    """The one export counter on the grid device, else None (never guessed)."""
    cands = _counters(view, device_id, _EXPORT, _IMPORT)
    if len(cands) != 1:
        return None
    e = cands[0]
    # Name tokens are a weak hint: never better than the grid power match.
    return _found(e.entity_id, combine(conf, Confidence.LIKELY), _src(e))


def _daily_energy(
    view: _View, house: EntitySnap, conf: Confidence
) -> Discovered[str] | None:
    """The one daily-reset energy total on the house-load device, else None.

    Needs ``state_class: total`` plus a daily-reset signal (``last_reset``
    attribute or a daily/today name token); a ``total_increasing`` lifetime
    counter is never selected.
    """
    if not house.device_id:
        return None
    cands = []
    for e in view.by_device.get(house.device_id, []):
        if not _is_energy(e) or e.state_class != "total" or view.is_forecast(e):
            continue
        toks = _entity_tokens(e)
        if toks & (_OTHER_ASSET | _PV | _GRID | _IMPORT | _EXPORT):
            continue
        attrs = {k.lower() for k in view.attrs.get(e.entity_id, {})}
        if "last_reset" in attrs or toks & _DAILY:
            cands.append(e)
    if len(cands) != 1:
        return None
    e = cands[0]
    return _found(e.entity_id, combine(conf, Confidence.LIKELY), _src(e))


# Evidence weights of the grid meter candidates (PROVISIONAL, see scoring.py).
_W_NAME = 0.55  # a grid / meter word in the entity or device name
_W_PAIRED = 0.55  # an import and an export energy counter side by side
_W_SPLIT = 0.55  # separate import and export power sensors
_W_METER_DEVICE = 0.20  # the device itself is a (non-inverter) meter
# A pseudo-device is circumstantial grouping only: it adds no weight and caps
# the result at ``uncertain`` (see ``_grid``).


def _is_phase(toks: frozenset[str]) -> bool:
    return bool(toks & _PHASE) or any(_PHASE_TOKEN.match(t) for t in toks)


def _direction(e: EntitySnap) -> str:
    toks = _entity_tokens(e)
    imp, exp = bool(toks & _IMPORT), bool(toks & _EXPORT)
    if imp and not exp:
        return "import"
    if exp and not imp:
        return "export"
    return "signed"


def _grid_candidate(view: _View, device_id: str, ents: list[EntitySnap]):
    """Evidence and the chosen sensors of one device or pseudo-device, or None."""
    dev_toks = view.device_tokens(device_id)
    inverter = bool(dev_toks & _INVERTER)
    weak = is_pseudo_id(device_id)
    power: list[EntitySnap] = []
    for e in ents:
        if not _is_power(e) or view.is_forecast(e):
            continue
        toks = _entity_tokens(e) | (frozenset() if inverter else dev_toks)
        if _is_pv_token_set(toks) or toks & (_OTHER_ASSET - {"net", "netto"}):
            continue
        power.append(e)
    phases = [e for e in power if _is_phase(_entity_tokens(e))]
    totals = [e for e in power if e not in phases]
    # Entities that carry a grid or meter word come first.
    totals.sort(key=lambda e: not _entity_tokens(e) & (_GRID | _METER))
    by_dir = {k: [e for e in totals if _direction(e) == k] for k in _DIRECTIONS}
    imp_c = _counters(view, device_id, _IMPORT, _EXPORT)
    exp_c = _counters(view, device_id, _EXPORT, _IMPORT)
    split = bool(by_dir["import"] and by_dir["export"])
    paired = bool(imp_c and exp_c)
    named = any(
        (_entity_tokens(e) | dev_toks) & _GRID or _entity_tokens(e) & _METER
        for e in power
    )
    if not (named or paired or split):
        return None
    evidence = []
    if named:
        evidence.append(Evidence("grid_name", _W_NAME))
    if paired:
        evidence.append(Evidence("paired_counters", _W_PAIRED))
    if split:
        evidence.append(Evidence("split_power", _W_SPLIT))
    if dev_toks & _METER and not inverter:
        evidence.append(Evidence("meter_device", _W_METER_DEVICE))
    if weak:
        evidence.append(Evidence("pseudo_device", 0.0, "weak grouping"))
    return (
        Candidate(device_id, tuple(evidence)),
        {
            "signed": by_dir["signed"],
            "import": by_dir["import"],
            "export": by_dir["export"],
            "phases": phases,
            "imp_c": imp_c,
            "exp_c": exp_c,
        },
    )


def _grid(view: _View) -> tuple[GridMeterInfo | None, str | None]:
    found: dict[str, dict[str, list[EntitySnap]]] = {}
    cands: list[Candidate] = []
    for device_id, ents in sorted(view.by_device.items()):
        res = _grid_candidate(view, device_id, ents)
        if res is not None:
            cands.append(res[0])
            found[device_id] = res[1]
    top = best_candidate(cands)
    if top is None:
        return None, None
    cand, conf = top
    # Name tokens never prove the direction: at best ``likely``.
    conf = combine(conf, Confidence.LIKELY)
    sel = found[cand.key]
    device_id = cand.key
    ambiguous = (
        len(sel["signed"]) > 1 or len(sel["import"]) > 1 or len(sel["export"]) > 1
    )
    if ambiguous or is_pseudo_id(device_id):
        conf = Confidence.UNCERTAIN
    main = sel["signed"][0] if sel["signed"] else None
    imp_e = sel["import"][0] if sel["import"] else None
    exp_e = sel["export"][0] if sel["export"] else None
    composed = main is None and imp_e is not None and exp_e is not None
    if composed and _unit(imp_e) != _unit(exp_e):
        conf = Confidence.UNCERTAIN  # W against kW: never summed blind
    confirm = conf is Confidence.UNCERTAIN
    anchor = main or imp_e or exp_e or (sel["phases"] or [None])[0]
    if anchor is None:
        anchor = view.by_device[device_id][0]
    src = _src(anchor)
    sign = discovered(
        "import_positive",
        Confidence.UNCERTAIN,
        src,
        safety_critical=True,
        needs_confirmation=True,
    )
    limit: Discovered[float] | None = None  # never inferred

    def one(e: EntitySnap | None, use: bool = True) -> Discovered[str] | None:
        if e is None or not use:
            return None
        return _found(e.entity_id, conf, _src(e), confirm=confirm)

    def many(items: list[EntitySnap]) -> tuple[Discovered[str], ...]:
        return tuple(
            _found(e.entity_id, combine(conf, Confidence.LIKELY), _src(e))
            for e in items
        )

    real = not is_pseudo_id(device_id)
    info = GridMeterInfo(
        ref=device_id if real else anchor.entity_id,
        power_entity=one(main),
        connection_limit_kw=limit,
        sign_convention=sign,
        export_energy_entity=None
        if confirm
        else _export_counter(view, device_id, conf),
        import_power_entity=one(imp_e, composed or main is None),
        export_power_entity=one(exp_e, composed or main is None),
        phase_power_entities=many(sel["phases"]),
        import_energy_entities=many(sel["imp_c"]),
        export_energy_entities=many(sel["exp_c"]),
    )
    return info, device_id


def _is_string(toks: frozenset[str]) -> bool:
    """A per-string sensor: ``pv1``/``mppt2``, or a PV word with a number."""
    if any(_PV_STRING.match(t) for t in toks) or toks & {"mppt", "string"}:
        return True
    return bool(toks & _PV) and any(t.isdigit() for t in toks)


def _pv_power(view: _View, device_id: str, ents: list[EntitySnap]):
    """Power sensors of one device split into (totals, strings).

    Forecast entities never count. On a device-less group a sensor needs its
    own PV or inverter evidence; on a device the PV word is enough.
    """
    deviceless = device_id == _DEVICELESS or is_pseudo_id(device_id)
    totals: list[EntitySnap] = []
    strings: list[EntitySnap] = []
    for e in ents:
        if not _is_power(e) or view.is_forecast(e):
            continue
        toks = _entity_tokens(e)
        if not _is_pv_token_set(toks):
            if not (deviceless and toks & _INVERTER):
                continue
            if toks & (_GRID | _IMPORT | _EXPORT | _LOAD):
                continue
        (strings if _is_string(toks) else totals).append(e)
    return totals, strings


def _pv(view: _View, skip_devices: set[str]) -> tuple[PvInfo, ...]:
    groups = dict(view.by_device)
    pooled = [
        e
        for e in view.entities
        if not e.device_id and e.entity_id not in view.pseudo_members
    ]
    if pooled:
        groups[_DEVICELESS] = pooled
    out: list[PvInfo] = []
    for device_id, ents in sorted(groups.items()):
        if device_id in skip_devices:
            continue
        totals, strings = _pv_power(view, device_id, ents)
        energy = [
            e
            for e in ents
            if _is_energy(e)
            and _is_pv_token_set(_entity_tokens(e))
            and not view.is_forecast(e)
        ]
        if not (totals or strings or energy):
            continue
        inverter = bool(view.device_tokens(device_id) & _INVERTER)
        total = totals[0] if totals else None
        string_ids = tuple(e.entity_id for e in strings)
        # Never both: the total wins; several strings alone are summed by the
        # consumer, a single string stands in as the power sensor.
        chosen = total or (strings[0] if len(strings) == 1 else None)
        field = None
        if chosen is not None:
            ambiguous = len(totals) > 1 and not inverter
            conf = Confidence.UNCERTAIN if ambiguous else Confidence.LIKELY
            field = _found(chosen.entity_id, conf, _src(chosen), confirm=ambiguous)
        marker = (
            PvBalanceReady(total.entity_id, string_ids) if total and strings else None
        )
        out.append(
            PvInfo(
                ref=device_id,
                power_entity=field,
                total_ref=total.entity_id if total else None,
                string_refs=string_ids,
                balance_ready=marker,
            )
        )
    return tuple(out)


def _house_load(
    view: _View, skip_devices: set[str], grid_entity: str | None
) -> HouseLoadInfo | None:
    cands = []
    for e in view.entities:
        if not _is_power(e) or e.entity_id == grid_entity:
            continue
        if e.device_id in skip_devices or view.is_forecast(e):
            continue
        toks = _entity_tokens(e)
        dev_toks = view.device_tokens(e.device_id)
        if (toks | dev_toks) & (_OTHER_ASSET | _PV | _GRID | _INVERTER):
            continue
        if toks & _LOAD:
            cands.append(e)
    if not cands:
        return None
    e = cands[0]
    ambiguous = len(cands) > 1
    conf = Confidence.UNCERTAIN if ambiguous else Confidence.LIKELY
    return HouseLoadInfo(
        power_entity=_found(e.entity_id, conf, _src(e), confirm=ambiguous),
        daily_energy_entity=None if ambiguous else _daily_energy(view, e, conf),
    )


def _forecast(view: _View, snapshot: RegistrySnapshot) -> tuple[PvForecastInfo, ...]:
    entry_domain = {c.entry_id: c.domain for c in snapshot.config_entries}
    out: list[PvForecastInfo] = []
    seen: set[str] = set()
    for e in view.entities:
        if _dev_class(e) != "energy" or not view.is_forecast(e):
            continue
        attrs = {k.lower() for k in view.attrs.get(e.entity_id, {})}
        shaped = bool(_FORECAST_ATTRS & attrs)
        keyed = bool(_tokens(e.translation_key) & _FORECAST)
        conf = Confidence.LIKELY if (shaped or keyed) else Confidence.UNCERTAIN
        dev = view.devices.get(e.device_id or "")
        domain = ""
        if dev:
            domains = sorted(
                {entry_domain[i] for i in dev.config_entry_ids if i in entry_domain}
            )
            domain = domains[0] if domains else ""
        provider = domain or e.platform
        ref = e.device_id or e.entity_id
        if ref in seen:
            continue
        seen.add(ref)
        out.append(
            PvForecastInfo(
                ref=ref,
                provider=_found(
                    provider, conf, _src(e), confirm=conf is not Confidence.LIKELY
                )
                if provider
                else None,
            )
        )
    return tuple(out)


def classify_grid_pv(snapshot: RegistrySnapshot) -> dict[str, Any]:
    """Return the ``grid_meter``, ``house_load``, ``pv`` and ``pv_forecast`` fields."""
    view = _View(snapshot)
    grid, grid_device = _grid(view)
    skip = {grid_device} if grid_device else set()
    # A hybrid inverter that also reports grid power still carries PV.
    pv_skip = skip - {d for d in skip if view.device_tokens(d) & _INVERTER}
    pv = _pv(view, pv_skip)
    pv_devices = {p.ref for p in pv}
    grid_entity = grid.power_entity.value if grid and grid.power_entity else None
    return {
        "grid_meter": grid,
        "house_load": _house_load(view, skip | pv_devices, grid_entity),
        "pv": pv,
        "pv_forecast": _forecast(view, snapshot),
    }
