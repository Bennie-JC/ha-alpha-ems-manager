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
FULL_HASH = "08bbbe985b0aee35771eb1b08237ace219cc791e4d736574e89280440a27f902"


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


def _view(config, path):
    return next(v for v in config["views"] if v["path"] == path)


def _view_cards(config, path):
    return [c for s in _view(config, path)["sections"] for c in s["cards"]]


def _graph_entities(config, path):
    return [
        (c["title"], c["entities"])
        for c in _view_cards(config, path)
        if c["type"] == "history-graph"
    ]


def test_no_graph_mixes_measured_with_forecast_or_plan():
    config = _build(FULL)
    forecast = {"sensor.reg_expected_pv", "sensor.reg_battery_planned_power"}
    for path in ("flows", "solar", "battery", "ev"):
        for title, ids in _graph_entities(config, path):
            has_plan = bool(forecast & set(ids))
            if has_plan:
                assert title.startswith(("Planned:", "Forecast:")), title
                assert len(ids) == 1
            else:
                assert title.startswith("Measured:"), title


def test_solar_forecast_is_its_own_labelled_card():
    cards = _view_cards(_build(FULL), "solar")
    forecast = [c for c in cards if c.get("title") == "Forecast: solar production"]
    assert forecast[0]["entities"] == ["sensor.reg_expected_pv"]


def test_missing_source_is_explained_in_both_languages():
    for language, word in (("en", "No data"), ("nl", "Geen gegevens")):
        config = build_dashboard(
            FULL, registry_resolver(_all_present(), ENTRY_ID), language
        )
        for path, key in (
            ("flows", "grid_power"),
            ("solar", "solar_power"),
            ("battery", "battery_soc"),
            ("ev", "ev_charge_plan"),
        ):
            notes = [c for c in _view_cards(config, path) if c["type"] == "conditional"]
            assert {c["conditions"][0]["state"] for c in notes} == {
                "unknown",
                "unavailable",
            }
            for note in notes:
                assert note["conditions"][0]["entity"] == f"sensor.reg_{key}"
                assert word in note["card"]["content"]


def test_half_the_sources_missing_builds_without_notes_for_them():
    half = [e for i, e in enumerate(_all_present()) if i % 2]
    config = build_dashboard(FULL, registry_resolver(half, ENTRY_ID))
    present = {e.entity_id for e in half}
    for card in _cards(config):
        is_note = card["type"] == "conditional" and (
            "No data" in card["card"].get("content", "")
        )
        if is_note:
            assert card["conditions"][0]["entity"] in present
    assert build_dashboard(FULL, registry_resolver([], ENTRY_ID))["views"] == []


def _card(config, title):
    return next(c for c in _cards(config) if c.get("title") == title)


def _render(content, states, attrs):
    from jinja2 import Environment

    env = Environment()
    env.globals["states"] = lambda entity: states.get(entity, "unknown")
    env.globals["state_attr"] = lambda entity, name: attrs.get(entity, {}).get(name)
    return env.from_string(content).render()


RESERVE_STATES = [
    pytest.param(
        "unavailable",
        {"recovery_mode": "normal", "reserve_level": "normal", "level_source": "none"},
        "Emergency reserve off",
        id="off",
    ),
    pytest.param(
        "30.0",
        {"recovery_mode": "normal", "reserve_level": "winter", "level_source": "seed"},
        "on, not raised",
        id="on-not-raised",
    ),
    pytest.param(
        "60.0",
        {
            "recovery_mode": "elevated_risk",
            "reserve_level": "storm",
            "level_source": "reserve",
        },
        "Emergency reserve raised",
        id="on-raised",
    ),
]


@pytest.mark.parametrize(("reserve_state", "attrs", "line"), RESERVE_STATES)
def test_recovery_card_per_reserve_state(reserve_state, attrs, line):
    config = _build(FULL)
    card = _card(config, "Recovery and reserve")
    explanation = "sensor.reg_ng_decision_explanation"
    reserve = "sensor.reg_emergency_reserve_percent"
    text = _render(card["content"], {reserve: reserve_state}, {explanation: attrs})
    for value in attrs.values():
        assert value in text
    assert line in text
    others = {"Emergency reserve off", "on, not raised", "Emergency reserve raised"}
    assert not any(other in text for other in others - {line})
    assert "floor" not in text.replace("higher reserve floor", "")


def test_recovery_card_absent_without_battery():
    assert "Recovery and reserve" not in {
        c.get("title") for c in _cards(_build(PV_ONLY))
    }


def test_payback_card_shows_value_or_reason():
    card = _card(_build(FULL), "Payback")
    total = "sensor.reg_payback_total"
    battery = "sensor.reg_payback_battery"
    boiler = "sensor.reg_payback_boiler"
    text = _render(
        card["content"],
        {total: "7.5", battery: "6.0", boiler: "unknown"},
        {
            boiler: {
                "unavailable_reason": "no_investment_configured",
                "unavailable_reason_text": "No investment amount is set.",
            },
        },
    )
    assert "7.5 years" in text
    assert "6.0 years" in text
    assert "No investment amount is set." in text
    # A sensor without any reason still never renders blank.
    assert "Cannot be computed (no reason reported)" in text
    assert "unknown" not in text


def test_net_return_and_savings_card_present():
    card = _card(_build(FULL), "Net return after wear and savings")
    assert len(card["entities"]) == 3
