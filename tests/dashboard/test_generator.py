"""Profile-driven dashboard generator: sections, vocabulary, determinism."""

from __future__ import annotations

import re

import pytest

from custom_components.alpha_ems_manager.dashboard import (
    InstallationProfile,
    build_dashboard,
    config_hash,
)
from custom_components.alpha_ems_manager.dashboard.generator import CORE_CARD_TYPES
from custom_components.alpha_ems_manager.ems_runtime.deprecation_notices import (
    RETIRED_SENSORS,
)
from tests.entity_ids import (
    ALL_ENTITY_IDS,
    EXPECTATION_OPTIONAL_ENTITIES,
    OUTAGE_ENTITY_IDS,
)
from tests.test_dashboard_yaml import CORE_CARDS

SYNTHETIC_STATUS = "sensor.synthetic_system_status"

FULL = InstallationProfile(
    has_pv=True,
    has_battery=True,
    has_ev=True,
    has_heating_cooling=True,
    has_boiler=True,
    has_outage_management=True,
    system_status_entity=SYNTHETIC_STATUS,
)
NO_EV = InstallationProfile(
    has_pv=True,
    has_battery=True,
    has_heating_cooling=True,
    has_boiler=True,
    has_outage_management=True,
)
PV_ONLY = InstallationProfile(has_pv=True)

#: Golden hash of the full profile; update on purpose when the layout changes.
FULL_HASH = "d9351ae4df8cc2b42dbe5d000b055d075db46d486e14261b40e1ab7627f71a5d"

KNOWN = (
    set(ALL_ENTITY_IDS) | set(OUTAGE_ENTITY_IDS) | set(EXPECTATION_OPTIONAL_ENTITIES)
)


def _paths(config):
    return [view["path"] for view in config["views"]]


def _cards(config):
    for view in config["views"]:
        for section in view["sections"]:
            stack = list(section["cards"])
            while stack:
                card = stack.pop()
                yield card
                stack.extend(card.get("cards", []))


def _entity_ids(config):
    found = set()
    for card in _cards(config):
        if "entity" in card:
            found.add(card["entity"])
        for item in card.get("entities", []):
            found.add(item if isinstance(item, str) else item["entity"])
    return found


def test_card_vocabulary_matches_the_yaml_test():
    assert CORE_CARD_TYPES == CORE_CARDS


@pytest.mark.parametrize("profile", [FULL, NO_EV, PV_ONLY])
def test_cards_core_and_entities_known(profile):
    config = build_dashboard(profile)
    ids = _entity_ids(config) - {SYNTHETIC_STATUS}
    assert ids
    assert ids <= KNOWN
    assert not any(i.endswith(f"_{k}") for i in ids for k in RETIRED_SENSORS)
    for card in _cards(config):
        assert card["type"] in CORE_CARD_TYPES
        if card["type"] in {"statistic", "statistics-graph"}:
            assert card.get("period")


def test_full_profile_has_every_view():
    assert _paths(build_dashboard(FULL)) == [
        "flows",
        "expectations",
        "solar",
        "battery",
        "ev",
        "thermal",
        "prices",
        "financial",
        "reserve",
        "learning",
        "status",
    ]


def test_no_ev_has_no_ev_section():
    config = build_dashboard(NO_EV)
    assert "ev" not in _paths(config)
    assert not [i for i in _entity_ids(config) if "_ev_" in i]


def test_pv_only_has_no_battery_thermal_ev_or_outage():
    config = build_dashboard(PV_ONLY)
    paths = _paths(config)
    for absent in ("battery", "ev", "thermal", "reserve"):
        assert absent not in paths
    assert "solar" in paths
    ids = _entity_ids(config)
    assert not [i for i in ids if "battery" in i]
    assert not [i for i in ids if "outage" in i]


def test_outage_only_with_outage_management():
    ids = _entity_ids(build_dashboard(InstallationProfile(has_outage_management=True)))
    assert {i for i in ids if "outage" in i}
    assert not {i for i in _entity_ids(build_dashboard(PV_ONLY)) if "outage" in i}


def test_system_status_only_when_in_profile():
    assert SYNTHETIC_STATUS in _entity_ids(build_dashboard(FULL))
    assert SYNTHETIC_STATUS not in _entity_ids(build_dashboard(NO_EV))


def test_statistic_cards_carry_a_period():
    stats = [c for c in _cards(build_dashboard(FULL)) if c["type"] == "statistic"]
    assert stats
    assert all(c["period"] for c in stats)


def test_device_prefix_is_used_not_hardcoded():
    profile = InstallationProfile(device_prefix="synthetic_home", has_pv=True)
    ids = _entity_ids(build_dashboard(profile))
    assert all(re.match(r"(binary_)?sensor\.synthetic_home_", i) for i in ids)


def test_resolver_replaces_derivation():
    config = build_dashboard(PV_ONLY, resolve=lambda _p, key: f"sensor.x_{key}")
    assert all(i.startswith("sensor.x_") for i in _entity_ids(config))


@pytest.mark.parametrize("profile", [FULL, NO_EV, PV_ONLY])
def test_deterministic(profile):
    first, second = build_dashboard(profile), build_dashboard(profile)
    assert first == second
    assert config_hash(first) == config_hash(second)


def test_hash_differs_between_profiles_and_is_canonical():
    assert config_hash(build_dashboard(FULL)) != config_hash(build_dashboard(PV_ONLY))
    assert config_hash({"a": 1, "b": 2}) == config_hash({"b": 2, "a": 1})


def test_full_profile_golden_hash():
    assert config_hash(build_dashboard(FULL)) == FULL_HASH
