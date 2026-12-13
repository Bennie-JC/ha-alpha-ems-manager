"""Every generated card validates against the required keys of its type."""

from __future__ import annotations

import copy
from typing import Any

import homeassistant.const as ha_const

from custom_components.alpha_ems_manager.dashboard import (
    InstallationProfile,
    build_dashboard,
)
from scripts.dashboard_e2e import RELEASE_CHECK_HA_VERSION
from tests.fixtures.dashboard_card_schema import (
    CARD_SCHEMA,
    FRONTEND_VERSION,
    LAYOUT_TYPES,
    PERIOD_CALENDAR_VALUES,
)

FULL = InstallationProfile(
    has_pv=True,
    has_battery=True,
    has_ev=True,
    has_heating_cooling=True,
    has_boiler=True,
    has_outage_management=True,
)


def _walk(node: Any):
    """Yield every dict with a ``type`` key, recursing through all containers."""
    if isinstance(node, dict):
        if "type" in node:
            yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk(item)


def _build(profile):
    """Build with a resolver that finds every key (as a full registry would)."""
    return build_dashboard(profile, lambda key: f"sensor.reg_{key}")


def validate(config: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for card in _walk(config):
        ctype = card["type"]
        if ctype in LAYOUT_TYPES:
            continue
        schema = CARD_SCHEMA.get(ctype)
        if schema is None:
            errors.append(f"unknown card type {ctype!r}")
            continue
        for key in schema["required"]:
            if key not in card:
                errors.append(f"{ctype}: missing {key!r}")
        for key, allowed in schema["enums"].items():
            values = card.get(key)
            for value in values if isinstance(values, list) else [values]:
                if key in card and value not in allowed:
                    errors.append(f"{ctype}: {key}={value!r} not in {sorted(allowed)}")
        period = card.get("period")
        if ctype in ("statistic", "statistics-graph") and "period" in card:
            ok = (
                isinstance(period, dict)
                and isinstance(period.get("calendar"), dict)
                and period["calendar"].get("period") in PERIOD_CALENDAR_VALUES
            )
            if not ok:
                errors.append(f"{ctype}: invalid period {period!r}")
    return errors


def _first(config: dict[str, Any], ctype: str) -> dict[str, Any]:
    return next(c for c in _walk(config) if c["type"] == ctype)


def test_full_profile_validates_and_covers_statistic_cards():
    config = _build(FULL)
    assert validate(config) == []
    assert any(c["type"] == "statistic" for c in _walk(config))


def test_every_profile_validates():
    for flags in range(32):
        profile = InstallationProfile(
            has_pv=bool(flags & 1),
            has_battery=bool(flags & 2),
            has_ev=bool(flags & 4),
            has_heating_cooling=bool(flags & 8),
            has_boiler=bool(flags & 16),
        )
        assert validate(_build(profile)) == []


def test_statistic_without_period_fails():
    config = copy.deepcopy(_build(FULL))
    del _first(config, "statistic")["period"]
    assert "statistic: missing 'period'" in validate(config)


def test_statistics_graph_without_period_fails():
    config = {
        "type": "sections",
        "sections": [
            {
                "type": "grid",
                "cards": [
                    {
                        "type": "statistics-graph",
                        "entities": ["sensor.x"],
                        "stat_types": ["mean"],
                    }
                ],
            }
        ],
    }
    assert "statistics-graph: missing 'period'" in validate(config)


def test_unknown_card_type_fails():
    config = {
        "type": "sections",
        "sections": [{"type": "grid", "cards": [{"type": "nope"}]}],
    }
    assert validate(config) == ["unknown card type 'nope'"]


def test_bad_enum_and_nested_stack_card_fail():
    config = {
        "type": "vertical-stack",
        "cards": [
            {
                "type": "statistic",
                "entity": "sensor.x",
                "period": {"calendar": {"period": "day"}},
                "stat_type": "bogus",
            }
        ],
    }
    assert any("stat_type" in e for e in validate(config))


def test_release_check_version_matches_installed_homeassistant():
    assert ha_const.__version__ == RELEASE_CHECK_HA_VERSION
    assert FRONTEND_VERSION == RELEASE_CHECK_HA_VERSION


def test_scripts_dashboard_e2e_is_importable():
    import scripts.dashboard_e2e as pkg

    assert pkg.RELEASE_CHECK_HA_VERSION
