"""Build a Lovelace config (sections layout) from an installation profile.

Pure code: no Home Assistant imports, no I/O. Entity ids come only from the entity
registry through :func:`resolve_entity_id` (unique id ``<entry_id>_<key>``);
nothing here spells or derives an entity id. Only Home Assistant core card
types are emitted, and every ``statistic`` card carries a ``period`` (a card
without one fails in the frontend with "Period must be specified").
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable, Iterable
from typing import Any

from .. import const
from .profile_stub import InstallationProfile

_LOGGER = logging.getLogger(__name__)

#: Card types the generator may emit (same vocabulary as tests/test_dashboard_yaml.py).
CORE_CARD_TYPES: frozenset[str] = frozenset(
    {
        "entities",
        "statistic",
        "history-graph",
        "horizontal-stack",
        "vertical-stack",
        "gauge",
        "glance",
        "markdown",
    }
)

#: Outage sensors (registered only when outage detection is configured) and the
#: problem binary sensor have no ``SENSOR_*`` constant in ``const.py``; their
#: sensor keys are named here once.
_OUTAGE_KEYS: tuple[str, ...] = (
    "outage_state",
    "outage_mode",
    "outage_autonomy",
    "outage_savings",
    "outage_status",
)
_PROBLEM_KEY = "problem"
#: Key of the system status sensor (#1095); resolved like every other key, so the
#: view omits it on an installation whose registry does not hold it.
_SYSTEM_STATUS_KEY = "system_status"

#: Maps a sensor key to the registry entity id, or ``None`` when absent.
Resolver = Callable[[str], str | None]


def resolve_entity_id(
    registry_entries: Iterable[Any], entry_id: str, key: str
) -> str | None:
    """Return the registry entity id for ``key`` of config entry ``entry_id``.

    ``registry_entries`` are the entity registry entries of the entry (from
    ``er.async_entries_for_config_entry``). The unique id of an integration
    entity is ``<entry_id>_<key>``; nothing is derived from names.
    """
    unique_id = f"{entry_id}_{key}"
    for entry in registry_entries:
        if entry.unique_id == unique_id:
            return entry.entity_id
    return None


def registry_resolver(registry_entries: Iterable[Any], entry_id: str) -> Resolver:
    """Return a :data:`Resolver` over a fixed snapshot of registry entries."""
    by_unique_id = {entry.unique_id: entry.entity_id for entry in registry_entries}

    def resolve(key: str) -> str | None:
        return by_unique_id.get(f"{entry_id}_{key}")

    return resolve


def _entities(ids: list[str], title: str) -> dict[str, Any] | None:
    return {"type": "entities", "title": title, "entities": ids} if ids else None


def _gauge(entity: str | None, name: str, maximum: int) -> dict[str, Any] | None:
    if entity is None:
        return None
    return {
        "type": "gauge",
        "entity": entity,
        "name": name,
        "min": 0,
        "max": maximum,
    }


def _statistic(
    entity: str | None, name: str, period: str, stat_type: str
) -> dict[str, Any] | None:
    if entity is None:
        return None
    # ``period`` is mandatory for the frontend; never emit the card without it.
    return {
        "type": "statistic",
        "entity": entity,
        "name": name,
        "period": {"calendar": {"period": period}},
        "stat_type": stat_type,
    }


def _history(ids: list[str], title: str, hours: int = 24) -> dict[str, Any] | None:
    if not ids:
        return None
    return {
        "type": "history-graph",
        "title": title,
        "hours_to_show": hours,
        "entities": ids,
    }


def _section(cards: list[dict[str, Any]]) -> dict[str, Any]:
    return {"type": "grid", "cards": cards}


def build_dashboard(
    profile: InstallationProfile, resolve: Resolver | None = None
) -> dict[str, Any]:
    """Return the Lovelace config for ``profile`` (absent equipment: no view).

    Every entity id comes from ``resolve`` (see :func:`registry_resolver`). A key
    that does not resolve is skipped, a card left without entities is dropped,
    and a view left without cards is dropped. Without a resolver nothing
    resolves, so the result has no views.
    """
    resolver: Resolver = resolve or (lambda _key: None)

    def e(key: str) -> str | None:
        found = resolver(key)
        if found is None:
            _LOGGER.debug("Dashboard: no registry entity for key %s, skipped", key)
        return found

    def keys(*names: str) -> list[str]:
        return [found for found in map(e, names) if found is not None]

    views: list[tuple[str, str, str, list[dict[str, Any] | None]]] = []

    # Energy flows.
    flows = [const.SENSOR_HOUSE_LOAD_POWER, const.SENSOR_GRID_POWER]
    if profile.has_pv:
        flows.append(const.SENSOR_SOLAR_POWER)
    if profile.has_battery:
        flows.append(const.SENSOR_BATTERY_POWER)
    cards = [_history(keys(*flows), "Power flows")]
    if profile.has_battery:
        cards.append(_gauge(e(const.SENSOR_BATTERY_SOC), "Battery", 100))
    views.append(("flows", "Energy flows", "mdi:transmission-tower", cards))

    # Expectations today and tomorrow.
    expected = [
        const.SENSOR_EXPECTED_LOAD_TODAY,
        const.SENSOR_EXPECTED_LOAD_TOMORROW,
        const.SENSOR_EXPECTED_BASE,
        const.SENSOR_EXPECTED_NET_IMPORT,
        const.SENSOR_EXPECTED_NET_EXPORT,
        const.SENSOR_EXPECTED_ENERGY_COST,
    ]
    if profile.has_pv:
        expected.append(const.SENSOR_EXPECTED_PV)
    views.append(
        (
            "expectations",
            "Expectations",
            "mdi:calendar-today",
            [_entities(keys(*expected), "Expected today and tomorrow")],
        )
    )

    if profile.has_pv:
        views.append(
            (
                "solar",
                "Solar",
                "mdi:solar-power",
                [
                    _history(
                        keys(const.SENSOR_SOLAR_POWER, const.SENSOR_EXPECTED_PV),
                        "Solar production",
                    )
                ],
            )
        )

    if profile.has_battery:
        views.append(
            (
                "battery",
                "Battery plan",
                "mdi:battery-charging",
                [
                    _entities(
                        keys(
                            const.SENSOR_NEXT_PLANNED_ACTION,
                            const.SENSOR_ECONOMIC_ACTION,
                            const.SENSOR_BATTERY_PLANNED_POWER,
                            const.SENSOR_BATTERY_USABLE_ENERGY,
                            const.SENSOR_MINIMUM_SOC_FORECAST,
                        ),
                        "Battery plan",
                    ),
                    _history(
                        keys(
                            const.SENSOR_BATTERY_SOC,
                            const.SENSOR_BATTERY_PLANNED_POWER,
                        ),
                        "Battery state and plan",
                    ),
                ],
            )
        )

    if profile.has_ev:
        views.append(
            (
                "ev",
                "EVs and charge plan",
                "mdi:ev-station",
                [
                    _entities(
                        keys(
                            const.SENSOR_EV_CHARGE_PLAN,
                            const.SENSOR_EV_EXPECTED_SOC_AT_DEPARTURE,
                            const.SENSOR_EV_DECISION_REASON,
                            const.SENSOR_EXPECTED_EV,
                        ),
                        "EV charge plan",
                    )
                ],
            )
        )

    thermal = []
    if profile.has_heating_cooling:
        thermal.append(const.SENSOR_EXPECTED_HEATING_COOLING)
    if profile.has_boiler:
        thermal.append(const.SENSOR_EXPECTED_BOILER)
    if thermal:
        views.append(
            (
                "thermal",
                "Heating, cooling and hot water",
                "mdi:thermometer",
                [_entities(keys(*thermal), "Expected demand")],
            )
        )

    views.append(
        (
            "prices",
            "Buy and sell moments",
            "mdi:currency-eur",
            [
                _entities(
                    keys(
                        const.SENSOR_IMPORT_PRICE,
                        const.SENSOR_EXPORT_PRICE,
                        const.SENSOR_NG_START_ADVICE_TIME,
                    ),
                    "Prices and start advice",
                ),
                _history(
                    keys(const.SENSOR_IMPORT_PRICE, const.SENSOR_EXPORT_PRICE),
                    "Prices",
                ),
            ],
        )
    )

    financial = [
        _statistic(
            e(const.SENSOR_NG_NET_RETURN_TODAY), "Net return today", "day", "change"
        ),
        _statistic(
            e(const.SENSOR_NG_NET_RETURN_MONTH),
            "Net return this month",
            "month",
            "change",
        ),
    ]
    if profile.has_battery:
        financial.append(
            _entities(
                keys(
                    const.SENSOR_BATTERY_ROI,
                    const.SENSOR_BATTERY_THROUGHPUT,
                    const.SENSOR_NG_EQUIVALENT_CYCLES_TODAY,
                ),
                "Battery return and wear",
            )
        )
    views.append(("financial", "Financial result", "mdi:cash", financial))

    safety = []
    if profile.has_battery:
        safety.append(
            _entities(keys(const.SENSOR_DYNAMIC_RESERVE), "Emergency reserve")
        )
    if profile.has_outage_management:
        safety.append(_entities(keys(*_OUTAGE_KEYS), "Outage management"))
    if safety:
        views.append(("reserve", "Reserve and outages", "mdi:shield-home", safety))

    views.append(
        (
            "learning",
            "Learning and forecast quality",
            "mdi:school",
            [
                _entities(
                    keys(const.SENSOR_FORECAST_RELIABILITY),
                    "Learning",
                )
            ],
        )
    )

    status = keys(_SYSTEM_STATUS_KEY, _PROBLEM_KEY)
    views.append(
        (
            "status",
            "System status",
            "mdi:heart-pulse",
            [_entities(status, "System status and problems")],
        )
    )

    built = []
    for path, title, icon, maybe_cards in views:
        cards = [card for card in maybe_cards if card is not None]
        if not cards:
            _LOGGER.debug("Dashboard: view %s has no resolvable card, dropped", path)
            continue
        built.append(
            {
                "type": "sections",
                "title": title,
                "path": path,
                "icon": icon,
                "sections": [_section([card]) for card in cards],
            }
        )
    return {"title": "Alpha EMS", "views": built}


def config_hash(config: dict[str, Any]) -> str:
    """Return the sha256 of the canonical JSON of ``config``."""
    canonical = json.dumps(
        config, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
