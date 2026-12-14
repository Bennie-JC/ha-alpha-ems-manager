"""Classify UPS devices, network equipment and price sources.

Pure and brand-free: only device_class, unit, domain, registry capabilities,
attributes, device grouping and name tokens are used; entity ids are never
read. Integration (platform) names are hints only: they lift ``uncertain`` to
``likely`` and never reach ``certain``. None of the fields set here is
safety-critical.

Monetary sensors that are not tariffs (running costs) stay ``uncertain``;
only price arrays in the attributes make a candidate ``likely``.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from typing import Any

from ..confidence import Confidence, Discovered, Source, discovered
from ..own import OwnContext, is_own_entity
from ..profile import NetworkInfo, PriceSourceInfo, UpsInfo
from ..snapshot import DeviceSnap, EntitySnap, RegistrySnapshot
from ..vocab import (
    EXPORT,
    IMPORT,
    NETWORK_PLATFORMS,
    PRICE_PLATFORMS,
    UPS_PLATFORMS,
)
from ..vocab import (
    FUTURE_KEYS as _FUTURE_KEYS,
)
from ..vocab import (
    NOT_TARIFF_TOKENS as _NOT_TARIFF,
)
from ..vocab import (
    POE as _POE,
)
from ..vocab import (
    PORT as _PORT,
)
from ..vocab import (
    RUNTIME as _RUNTIME,
)
from ..vocab import (
    STATUS as _STATUS,
)
from ..vocab import (
    SWITCH as _SWITCH,
)
from ..vocab import (
    TARIFF_OPTIONS as _TARIFF_OPTIONS,
)
from ..vocab import (
    TARIFF_WORDS as _TARIFF_WORDS,
)
from ..vocab import (
    UPS as _UPS,
)
from ..vocab import (
    UPS_LOAD as _LOAD,
)
from ..vocab import (
    UPS_OPTIONS as _UPS_OPTIONS,
)
from .battery_inverter import _number
from .grid_pv import _POWER_UNITS, _dev_class, _entity_tokens, _tokens, _unit

SOURCE_KIND = "classifier.misc"

_TIME_TO_S = {"s": 1.0, "sec": 1.0, "min": 60.0, "m": 60.0, "h": 3600.0}

_PRICE_UNIT = re.compile(r"^(eur|€|ct|cent|usd|\$|gbp|£|[a-z]{3})/\s*(kwh|mwh)$")


class HistoryAvailability:
    """Frozen mapping of entity reference -> recorded days (caller input)."""

    __slots__ = ("_days",)

    def __init__(self, days: Mapping[str, int] | None = None) -> None:
        object.__setattr__(self, "_days", tuple(sorted((days or {}).items())))

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("HistoryAvailability is frozen")

    def get(self, ref: str) -> int | None:
        return dict(self._days).get(ref)

    def __len__(self) -> int:
        return len(self._days)

    def __iter__(self) -> Iterator[str]:
        return (k for k, _ in self._days)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, HistoryAvailability) and self._days == other._days

    def __hash__(self) -> int:
        return hash(self._days)


def _found(value: Any, conf: Confidence, ref: str) -> Discovered[Any]:
    return discovered(value, conf, Source(SOURCE_KIND, ref))


def _hint(conf: Confidence, hinted: bool) -> Confidence:
    """A platform hint lifts uncertain to likely; it never reaches certain."""
    return Confidence.LIKELY if hinted and conf is Confidence.UNCERTAIN else conf


class _View:
    def __init__(self, snapshot: RegistrySnapshot) -> None:
        self.devices: dict[str, DeviceSnap] = {d.device_id: d for d in snapshot.devices}
        self.attrs = {s.entity_id: dict(s.attributes) for s in snapshot.states}
        self.states = {s.entity_id: s.state for s in snapshot.states}
        self.entities = sorted(
            (e for e in snapshot.entities if not e.disabled and not e.hidden),
            key=lambda e: e.entity_id,
        )
        self.by_device: dict[str, list[EntitySnap]] = {}
        for e in self.entities:
            if e.device_id:
                self.by_device.setdefault(e.device_id, []).append(e)

    def tokens(self, dev_id: str) -> frozenset[str]:
        d = self.devices.get(dev_id)
        out = _tokens(d.name, d.model) if d else frozenset()
        for e in self.by_device.get(dev_id, ()):
            out |= _entity_tokens(e)
        return out

    def options(self, e: EntitySnap) -> frozenset[str]:
        raw = dict(e.capabilities).get("options") or self.attrs.get(
            e.entity_id, {}
        ).get("options")
        if not isinstance(raw, (list, tuple)):
            return frozenset()
        return frozenset(str(o).strip().lower().replace(" ", "_") for o in raw)


# --- UPS -----------------------------------------------------------------


def _is_sensor(e: EntitySnap) -> bool:
    return e.domain in ("sensor", "")


def _ups_info(view: _View, dev_id: str) -> UpsInfo | None:
    ents = view.by_device[dev_id]
    battery = status = runtime = load = None
    for e in ents:
        toks = _entity_tokens(e)
        if not _is_sensor(e):
            continue
        if _dev_class(e) == "battery" and _unit(e) == "%" and battery is None:
            battery = e
        elif _dev_class(e) == "enum" or toks & _STATUS:
            if status is None and (view.options(e) & _UPS_OPTIONS or toks & _UPS):
                status = e
        elif _unit(e) in _TIME_TO_S and toks & _RUNTIME and runtime is None:
            runtime = e
        elif _unit(e) == "%" and toks & _LOAD and load is None:
            load = e
    token_hit = bool(view.tokens(dev_id) & _UPS)
    if not token_hit and not (status and (battery or runtime)):
        return None
    if not (battery or status or runtime):
        return None
    platforms = {e.platform for e in ents}
    strong = (status is not None or runtime is not None) and battery is not None
    conf = _hint(
        Confidence.LIKELY if strong else Confidence.UNCERTAIN,
        bool(platforms & UPS_PLATFORMS),
    )

    def ent(e: EntitySnap | None):
        return _found(e.entity_id, conf, dev_id) if e else None

    seconds = None
    if runtime is not None:
        value = _number(view.states.get(runtime.entity_id))
        if value is not None and value >= 0:
            seconds = _found(round(value * _TIME_TO_S[_unit(runtime)], 6), conf, dev_id)
    return UpsInfo(
        ref=dev_id,
        battery_entity=ent(battery),
        status_entity=ent(status),
        runtime_entity=ent(runtime),
        runtime_s=seconds,
        load_entity=ent(load),
    )


# --- network equipment ---------------------------------------------------


def _network_info(view: _View, dev_id: str) -> NetworkInfo | None:
    toks = view.tokens(dev_id)
    ents = view.by_device[dev_id]
    ports = [e for e in ents if _entity_tokens(e) & _PORT]
    poe = bool(toks & _POE)
    if not toks & _SWITCH or not (ports or poe):
        return None
    power = tuple(
        e.entity_id
        for e in ents
        if _is_sensor(e)
        and _dev_class(e) == "power"
        and _unit(e) in _POWER_UNITS
        and (_entity_tokens(e) & (_POE | _PORT) or poe)
    )
    conf = Confidence.LIKELY if poe and power else Confidence.UNCERTAIN
    conf = _hint(conf, bool({e.platform for e in ents} & NETWORK_PLATFORMS))
    return NetworkInfo(
        ref=dev_id,
        role=_found("poe_switch" if poe else "switch", conf, dev_id),
        power_entities=_found(power, conf, dev_id) if power else None,
        port_count=len(ports),
    )


# --- price sources -------------------------------------------------------


def _future_prices(attrs: Mapping[str, Any]) -> bool:
    return any(
        k in _FUTURE_KEYS and isinstance(v, (list, tuple)) and len(v) > 0
        for k, v in attrs.items()
    )


def _price_direction(toks: frozenset[str]) -> str | None:
    imp, exp = bool(toks & IMPORT), bool(toks & EXPORT)
    return "import" if imp and not exp else "export" if exp and not imp else None


def _price_candidate(
    view: _View, e: EntitySnap
) -> tuple[str, bool, frozenset[str]] | None:
    """Return (kind, has_future, tokens) for a tariff sensor, else None."""
    attrs = view.attrs.get(e.entity_id, {})
    toks = _entity_tokens(e) | _tokens(e.entity_id.split(".", 1)[-1], e.name)
    toks |= _tokens(str(attrs.get("friendly_name") or ""))
    if toks & _NOT_TARIFF or (e.state_class or "").startswith("total"):
        return None
    if _dev_class(e) == "enum":
        # A tariff enum (peak / off-peak): the options name a tariff period.
        if toks & _TARIFF_WORDS and view.options(e) & _TARIFF_OPTIONS:
            return "tariff_period", False, toks
        return None
    if _dev_class(e) == "monetary" or not _PRICE_UNIT.match(_unit(e)):
        return None
    future = _future_prices(attrs)
    return ("dynamic_tariff" if future else "price_per_kwh"), future, toks


def _price_sources(
    view: _View,
    history: HistoryAvailability | None,
    own_context: OwnContext | None = None,
) -> list[PriceSourceInfo]:
    scored: list[tuple[int, str, PriceSourceInfo]] = []
    for e in view.entities:
        if not _is_sensor(e) or is_own_entity(e, own_context):
            continue
        cand = _price_candidate(view, e)
        if cand is None:
            continue
        kind, future, toks = cand
        conf = _hint(
            Confidence.LIKELY if future else Confidence.UNCERTAIN,
            e.platform in PRICE_PLATFORMS,
        )
        days = history.get(e.entity_id) if history is not None else None
        direction = _price_direction(toks)
        info = PriceSourceInfo(
            ref=e.entity_id,
            kind=_found(kind, conf, e.entity_id),
            has_future_prices=future,
            history_days=(
                _found(days, Confidence.LIKELY, e.entity_id)
                if days is not None
                else None
            ),
            direction=(
                _found(direction, Confidence.LIKELY, e.entity_id) if direction else None
            ),
        )
        scored.append((-(2 * future + conf.rank), e.entity_id, info))
    return [i for _, _, i in sorted(scored, key=lambda t: (t[0], t[1]))]


def classify_misc(
    snapshot: RegistrySnapshot,
    history: HistoryAvailability | None = None,
    own_context: OwnContext | None = None,
) -> dict[str, Any]:
    view = _View(snapshot)
    devs = sorted(view.by_device)
    return {
        "ups": tuple(i for d in devs if (i := _ups_info(view, d))),
        "network": tuple(i for d in devs if (i := _network_info(view, d))),
        "price_sources": tuple(_price_sources(view, history, own_context)),
    }


__all__ = ["HistoryAvailability", "classify_misc"]
