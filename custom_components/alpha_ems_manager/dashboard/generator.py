"""Build a Lovelace config (sections layout) from an installation profile.

Pure code: no Home Assistant imports, no I/O. Entity ids are derived from the
sensor keys in ``const.py`` through :func:`entity_id`; nothing here spells an
entity id. Only Home Assistant core card types are emitted, and every
``statistic`` card carries a ``period`` (a card without one fails in the
frontend with "Period must be specified").
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from typing import Any

from .. import const
from .profile_stub import InstallationProfile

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

#: Sensor key -> (domain, English entity name). The entity id of an integration
#: entity is ``<domain>.<device>_<slug of the English name>``.
_SENSORS: dict[str, tuple[str, str]] = {
    const.SENSOR_HOUSE_LOAD_POWER: ("sensor", "House Load Power"),
    const.SENSOR_SOLAR_POWER: ("sensor", "Solar Power"),
    const.SENSOR_GRID_POWER: ("sensor", "Grid Power"),
    const.SENSOR_BATTERY_POWER: ("sensor", "Battery Power"),
    const.SENSOR_BATTERY_SOC: ("sensor", "Battery SoC"),
    const.SENSOR_EXPECTED_LOAD_TODAY: ("sensor", "Expected House Load Today"),
    const.SENSOR_EXPECTED_LOAD_TOMORROW: ("sensor", "Expected House Load Tomorrow"),
    const.SENSOR_EXPECTED_BASE: ("sensor", "Expected Base Load"),
    const.SENSOR_EXPECTED_PV: ("sensor", "Expected PV"),
    const.SENSOR_EXPECTED_NET_IMPORT: ("sensor", "Expected Net Import"),
    const.SENSOR_EXPECTED_NET_EXPORT: ("sensor", "Expected Net Export"),
    const.SENSOR_EXPECTED_ENERGY_COST: ("sensor", "Expected Energy Cost"),
    const.SENSOR_EXPECTED_HEATING_COOLING: ("sensor", "Expected Heating Cooling"),
    const.SENSOR_EXPECTED_BOILER: ("sensor", "Expected Boiler"),
    const.SENSOR_EXPECTED_EV: ("sensor", "Expected EV Need"),
    const.SENSOR_BATTERY_PLANNED_POWER: ("sensor", "Planned Battery Power"),
    const.SENSOR_BATTERY_USABLE_ENERGY: ("sensor", "Usable Battery Energy"),
    const.SENSOR_MINIMUM_SOC_FORECAST: ("sensor", "Minimum SoC Forecast"),
    const.SENSOR_NEXT_PLANNED_ACTION: ("sensor", "Next Planned Action"),
    const.SENSOR_ECONOMIC_ACTION: ("sensor", "Economic Action"),
    const.SENSOR_EV_CHARGE_PLAN: ("sensor", "EV Charge Plan"),
    const.SENSOR_EV_EXPECTED_SOC_AT_DEPARTURE: (
        "sensor",
        "EV Expected SoC at Departure",
    ),
    const.SENSOR_EV_DECISION_REASON: ("sensor", "EV Decision Reason"),
    const.SENSOR_IMPORT_PRICE: ("sensor", "Import Price"),
    const.SENSOR_EXPORT_PRICE: ("sensor", "Export Price"),
    const.SENSOR_NG_START_ADVICE_TIME: ("sensor", "Start advice"),
    const.SENSOR_NG_NET_RETURN_TODAY: ("sensor", "Net return today"),
    const.SENSOR_NG_NET_RETURN_MONTH: ("sensor", "Net return this month"),
    const.SENSOR_BATTERY_ROI: ("sensor", "Battery Return"),
    const.SENSOR_BATTERY_THROUGHPUT: ("sensor", "Battery Throughput"),
    const.SENSOR_NG_EQUIVALENT_CYCLES_TODAY: ("sensor", "Equivalent cycles today"),
    const.SENSOR_DYNAMIC_RESERVE: ("sensor", "Dynamic Battery Reserve"),
    const.SENSOR_LEARNING_DAYS: ("sensor", "Learning Days"),
    const.SENSOR_FORECAST_ERROR_YESTERDAY: ("sensor", "Forecast Error Yesterday"),
    const.SENSOR_FORECAST_RELIABILITY: ("sensor", "Forecast Reliability"),
}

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
_SENSORS.update({key: ("sensor", key.replace("_", " ")) for key in _OUTAGE_KEYS})
_SENSORS[_PROBLEM_KEY] = ("binary_sensor", "Problem")

#: Optional replacement for :func:`entity_id` (registry-only resolution, #1145).
Resolver = Callable[[InstallationProfile, str], str]


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def entity_id(profile: InstallationProfile, key: str) -> str:
    """Derive the entity id of a sensor key for this installation."""
    domain, name = _SENSORS[key]
    return f"{domain}.{profile.device_prefix}_{_slug(name)}"


def _entities(ids: list[str], title: str) -> dict[str, Any]:
    return {"type": "entities", "title": title, "entities": ids}


def _gauge(entity: str, name: str, maximum: int) -> dict[str, Any]:
    return {
        "type": "gauge",
        "entity": entity,
        "name": name,
        "min": 0,
        "max": maximum,
    }


def _statistic(entity: str, name: str, period: str, stat_type: str) -> dict[str, Any]:
    # ``period`` is mandatory for the frontend; never emit the card without it.
    return {
        "type": "statistic",
        "entity": entity,
        "name": name,
        "period": {"calendar": {"period": period}},
        "stat_type": stat_type,
    }


def _history(ids: list[str], title: str, hours: int = 24) -> dict[str, Any]:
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
    """Return the Lovelace config for ``profile`` (absent equipment: no view)."""
    resolver = resolve or entity_id

    def e(key: str) -> str:
        return resolver(profile, key)

    def keys(*names: str) -> list[str]:
        return [e(name) for name in names]

    views: list[tuple[str, str, str, list[dict[str, Any]]]] = []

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
                    keys(
                        const.SENSOR_LEARNING_DAYS,
                        const.SENSOR_FORECAST_ERROR_YESTERDAY,
                        const.SENSOR_FORECAST_RELIABILITY,
                    ),
                    "Learning",
                )
            ],
        )
    )

    status = [e(_PROBLEM_KEY)]
    if profile.system_status_entity:
        status.insert(0, profile.system_status_entity)
    views.append(
        (
            "status",
            "System status",
            "mdi:heart-pulse",
            [_entities(status, "System status and problems")],
        )
    )

    return {
        "title": "Alpha EMS",
        "views": [
            {
                "type": "sections",
                "title": title,
                "path": path,
                "icon": icon,
                "sections": [_section([card]) for card in cards],
            }
            for path, title, icon, cards in views
        ],
    }


def config_hash(config: dict[str, Any]) -> str:
    """Return the sha256 of the canonical JSON of ``config``."""
    canonical = json.dumps(
        config, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
