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
from ..profile import GridMeterInfo, HouseLoadInfo, PvForecastInfo, PvInfo
from ..snapshot import DeviceSnap, EntitySnap, RegistrySnapshot

SOURCE_KIND = "classifier.grid_pv"

_POWER_UNITS = frozenset({"w", "kw", "mw"})
_ENERGY_UNITS = frozenset({"wh", "kwh", "mwh"})
_GRID = frozenset({"grid", "mains", "utility"})
_IMPORT = frozenset({"import", "imported", "consumed", "purchase", "purchased"})
_EXPORT = frozenset(
    {"export", "exported", "feedin", "feed", "returned", "injection", "sold"}
)
_PV = frozenset({"pv", "solar", "photovoltaic", "panel", "panels"})
_FORECAST = frozenset({"forecast", "estimate", "estimated", "predicted", "prediction"})
_LOAD = frozenset({"house", "home", "household", "load", "consumption"})
_INVERTER = frozenset({"inverter"})
# Name tokens that signal a counter that resets every day.
_DAILY = frozenset({"daily", "today", "day"})
# A dedicated grid meter (P1 / smart meter) beats grid power read from an inverter.
_METER = frozenset({"meter", "p1", "dsmr", "smartmeter", "slimme", "kwhmeter"})
# PV string tokens of hybrid inverters, e.g. "pv1" or "mppt2".
_PV_STRING = re.compile(r"^(pv|mppt)\d+$")
# Tokens of power sensors that belong to some other asset or are net values.
_OTHER_ASSET = frozenset(
    {
        "battery",
        "charger",
        "laadpaal",
        "laadstation",
        "laadpunt",
        "ev",
        "boiler",
        "heater",
        "heat",
        "pump",
        "climate",
        "ac",
        "ups",
        "net",
        "netto",
    }
)
_FORECAST_ATTRS = frozenset(
    {"wh_period", "wh_hours", "forecast", "forecasts", "watts", "detailedforecast"}
)


def _tokens(*texts: str | None) -> frozenset[str]:
    out: set[str] = set()
    for text in texts:
        if text:
            out.update(t for t in re.split(r"[^a-z0-9]+", text.lower()) if t)
    return frozenset(out)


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


def _export_counter(
    view: _View, device_id: str | None, conf: Confidence
) -> Discovered[str] | None:
    """The one export counter on the grid device, else None (never guessed)."""
    if not device_id:
        return None
    cands = [
        e
        for e in view.by_device.get(device_id, [])
        if _is_counter(e)
        and _entity_tokens(e) & _EXPORT
        and not _entity_tokens(e) & _IMPORT
    ]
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


def _grid(view: _View) -> tuple[GridMeterInfo | None, str | None]:
    best: tuple[int, EntitySnap, Confidence] | None = None
    tied = False
    for device_id, ents in sorted(view.by_device.items()):
        power = [e for e in ents if _is_power(e) and not view.is_forecast(e)]
        counters = [e for e in ents if _is_counter(e)]
        imp = any(_entity_tokens(e) & _IMPORT for e in counters)
        exp = any(_entity_tokens(e) & _EXPORT for e in counters)
        for e in power:
            toks = _entity_tokens(e) | view.device_tokens(device_id)
            if toks & (_PV | _OTHER_ASSET - {"net", "netto"}):
                continue
            named = bool(toks & _GRID)
            paired = imp and exp
            if not (named or paired):
                continue
            conf = Confidence.LIKELY if (named or paired) else Confidence.UNCERTAIN
            dev_toks = view.device_tokens(device_id)
            meter = bool(dev_toks & _METER) and not dev_toks & _INVERTER
            score = 2 * named + paired + 4 * meter
            if best is None or score > best[0]:
                best, tied = (score, e, conf), False
            elif score == best[0] and e.device_id != best[1].device_id:
                tied = True
    if best is None:
        return None, None
    _, e, conf = best
    if tied:
        conf = Confidence.UNCERTAIN
    src = _src(e)
    sign = discovered(
        "import_positive",
        Confidence.UNCERTAIN,
        src,
        safety_critical=True,
        needs_confirmation=True,
    )
    limit: Discovered[float] | None = None  # never inferred
    info = GridMeterInfo(
        ref=e.device_id or e.entity_id,
        power_entity=_found(e.entity_id, conf, src, confirm=tied),
        connection_limit_kw=limit,
        sign_convention=sign,
        export_energy_entity=None if tied else _export_counter(view, e.device_id, conf),
    )
    return info, e.device_id


def _pv(view: _View, skip_devices: set[str]) -> tuple[PvInfo, ...]:
    out: list[PvInfo] = []
    for device_id, ents in sorted(view.by_device.items()):
        if device_id in skip_devices:
            continue
        pv_ents = [
            e
            for e in ents
            if (_is_power(e) or _is_energy(e))
            and _is_pv_token_set(_entity_tokens(e))
            and not view.is_forecast(e)
        ]
        power = [e for e in pv_ents if _is_power(e)]
        if not pv_ents:
            continue
        inverter = bool(view.device_tokens(device_id) & _INVERTER)
        if power:
            e = power[0]
            conf = Confidence.LIKELY
            ambiguous = len(power) > 1 and not inverter
            if ambiguous:
                conf = Confidence.UNCERTAIN
            field = _found(e.entity_id, conf, _src(e), confirm=ambiguous)
        else:
            field = None
        out.append(PvInfo(ref=device_id, power_entity=field))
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
