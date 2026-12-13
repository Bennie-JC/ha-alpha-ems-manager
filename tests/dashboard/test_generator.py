"""Profile-driven dashboard generator: sections, vocabulary, determinism."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.dashboard import (
    InstallationProfile,
    build_dashboard,
    config_hash,
    registry_resolver,
)
from custom_components.alpha_ems_manager.dashboard.generator import CORE_CARD_TYPES
from tests.test_dashboard_yaml import CORE_CARDS

ENTRY_ID = "synthetic_entry"

FULL = InstallationProfile(
    has_pv=True,
    has_battery=True,
    has_ev=True,
    has_heating_cooling=True,
    has_boiler=True,
    has_outage_management=True,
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
FULL_HASH = "a43959e2fea1cc6d60051b3010a2669088bbacad83a361df54f5470b92b01c2b"


class _Entry:
    """Minimal registry-entry stand-in (``unique_id`` and ``entity_id``)."""

    def __init__(self, unique_id, entity_id):
        self.unique_id = unique_id
        self.entity_id = entity_id


def _requested_keys(profile):
    seen = []
    build_dashboard(profile, resolve=lambda key: seen.append(key))
    return seen


def _all_present(profile=FULL):
    """Registry entries for every key the generator asks for (full profile)."""
    keys = set(_requested_keys(FULL)) | set(_requested_keys(profile))
    return [_Entry(f"{ENTRY_ID}_{k}", f"sensor.reg_{k}") for k in sorted(keys)]


def _build(profile):
    return build_dashboard(profile, registry_resolver(_all_present(), ENTRY_ID))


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
    # The yaml test now allows the conditional card (#1328), so the two agree.
    assert CORE_CARD_TYPES == CORE_CARDS


@pytest.mark.parametrize("profile", [FULL, NO_EV, PV_ONLY])
def test_cards_core_and_period(profile):
    config = _build(profile)
    assert _entity_ids(config)
    for card in _cards(config):
        assert card["type"] in CORE_CARD_TYPES
        if card["type"] in {"statistic", "statistics-graph"}:
            assert card.get("period")


def test_full_profile_has_every_view():
    assert _paths(_build(FULL)) == [
        "plan",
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
    config = _build(NO_EV)
    assert "ev" not in _paths(config)
    assert not [i for i in _entity_ids(config) if "_ev_" in i]


def test_pv_only_has_no_battery_thermal_ev_or_outage():
    config = _build(PV_ONLY)
    paths = _paths(config)
    for absent in ("battery", "ev", "thermal", "reserve"):
        assert absent not in paths
    assert "solar" in paths
    ids = _entity_ids(config)
    assert not [i for i in ids if "battery" in i]
    assert not [i for i in ids if "outage" in i]


def test_outage_only_with_outage_management():
    ids = _entity_ids(_build(InstallationProfile(has_outage_management=True)))
    assert {i for i in ids if "outage" in i}
    assert not {i for i in _entity_ids(_build(PV_ONLY)) if "outage" in i}


def test_system_status_is_resolved_like_any_key():
    assert "sensor.reg_system_status" in _entity_ids(_build(FULL))
    entries = [e for e in _all_present() if not e.unique_id.endswith("_system_status")]
    config = build_dashboard(FULL, registry_resolver(entries, ENTRY_ID))
    assert "sensor.reg_system_status" not in _entity_ids(config)
    assert "sensor.reg_problem" in _entity_ids(config)


def test_statistic_cards_carry_a_period():
    stats = [c for c in _cards(_build(FULL)) if c["type"] == "statistic"]
    assert stats
    assert all(c["period"] for c in stats)


def test_no_resolver_means_nothing_resolves():
    assert build_dashboard(FULL)["views"] == []


@pytest.mark.parametrize("profile", [FULL, NO_EV, PV_ONLY])
def test_deterministic(profile):
    first, second = _build(profile), _build(profile)
    assert first == second
    assert config_hash(first) == config_hash(second)


def test_hash_differs_between_profiles_and_is_canonical():
    assert config_hash(_build(FULL)) != config_hash(_build(PV_ONLY))
    assert config_hash({"a": 1, "b": 2}) == config_hash({"b": 2, "a": 1})


def test_full_profile_golden_hash():
    assert config_hash(_build(FULL)) == FULL_HASH
