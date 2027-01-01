"""The dashboard generator takes every entity id from the entity registry (#1145)."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.dashboard import (
    InstallationProfile,
    build_dashboard,
    registry_resolver,
    resolve_entity_id,
)
from custom_components.alpha_ems_manager.dashboard import generator as generator_module
from custom_components.alpha_ems_manager.ems_runtime.deprecation_notices import (
    DEPRECATED_SENSORS,
    RETIRED_SENSORS,
)

DOMAIN = const.DOMAIN
ENTRY_ID = "synthetic_entry_1145"

FULL = InstallationProfile(
    has_pv=True,
    has_battery=True,
    has_ev=True,
    has_heating_cooling=True,
    has_boiler=True,
    has_boiler_plan=True,
    has_outage_management=True,
)
BARE = InstallationProfile(has_pv=True)


def _requested_keys(profile: InstallationProfile) -> list[str]:
    """Keys the generator asks for, recorded from the generator itself."""
    seen: list[str] = []
    build_dashboard(profile, resolve=lambda key: seen.append(key))
    return seen


def _register(hass, keys, *, entry_id=ENTRY_ID):
    """Register ``keys`` for a synthetic config entry; return its entries."""
    entry = MockConfigEntry(domain=DOMAIN, entry_id=entry_id)
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    for key in keys:
        domain = "binary_sensor" if key == "problem" else "sensor"
        registry.async_get_or_create(
            domain,
            DOMAIN,
            f"{entry_id}_{key}",
            config_entry=entry,
            suggested_object_id=f"synthetic_device_{key}",
        )
    return er.async_entries_for_config_entry(registry, entry_id), registry


def _entity_ids(config) -> set[str]:
    found: set[str] = set()
    stack = [c for v in config["views"] for s in v["sections"] for c in s["cards"]]
    while stack:
        card = stack.pop()
        stack.extend(card.get("cards", []))
        if "entity" in card:
            found.add(card["entity"])
        for item in card.get("entities", []):
            found.add(item if isinstance(item, str) else item["entity"])
    return found


def _cards_text(config) -> str:
    return repr(config)


def test_resolver_matches_unique_id_and_returns_none_for_unknown():
    entries = [
        SimpleNamespace(unique_id=f"{ENTRY_ID}_solar_power", entity_id="sensor.a"),
        SimpleNamespace(unique_id="other_entry_solar_power", entity_id="sensor.b"),
    ]
    assert resolve_entity_id(entries, ENTRY_ID, "solar_power") == "sensor.a"
    assert resolve_entity_id(entries, ENTRY_ID, "no_such_key") is None
    assert resolve_entity_id(entries, "other_entry", "solar_power") == "sensor.b"
    assert resolve_entity_id([], ENTRY_ID, "solar_power") is None


async def test_every_emitted_id_is_in_the_registry(hass):
    keys = set(_requested_keys(FULL))
    entries, registry = _register(hass, keys)
    config = build_dashboard(FULL, registry_resolver(entries, ENTRY_ID))
    ids = _entity_ids(config)
    assert ids
    assert ids == {e.entity_id for e in entries} & ids
    assert all(registry.async_get(i) is not None for i in ids)
    # The ids are the registry's, not a derivation from a name.
    assert all(
        i.startswith(("sensor.synthetic_device_", "binary_sensor.")) for i in ids
    )


async def test_absent_registry_entry_drops_its_card(hass):
    keys = set(_requested_keys(FULL))
    entries, _ = _register(hass, keys - {const.SENSOR_BATTERY_SOC})
    config = build_dashboard(FULL, registry_resolver(entries, ENTRY_ID))
    assert "sensor.synthetic_device_" + const.SENSOR_BATTERY_SOC not in _entity_ids(
        config
    )
    assert not [
        c
        for v in config["views"]
        for s in v["sections"]
        for c in s["cards"]
        if c["type"] == "gauge"
    ]


async def test_only_other_entry_registered_gives_empty_dashboard(hass):
    entries, _ = _register(hass, set(_requested_keys(FULL)), entry_id="other_entry")
    config = build_dashboard(FULL, registry_resolver(entries, ENTRY_ID))
    assert config["views"] == []


def test_a_generator_that_emits_an_unknown_id_is_caught():
    entries = [
        SimpleNamespace(unique_id=f"{ENTRY_ID}_solar_power", entity_id="sensor.real")
    ]
    config = build_dashboard(
        BARE, lambda key: "sensor.invented" if key != "solar_power" else "sensor.real"
    )
    registry_ids = {e.entity_id for e in entries}
    with pytest.raises(AssertionError):
        assert _entity_ids(config) <= registry_ids


def test_generator_source_has_no_entity_id_literal():
    tree = ast.parse(Path(generator_module.__file__).read_text(encoding="utf-8"))
    domains = ("sensor", "binary_sensor", "select", "switch", "number", "button")
    pattern = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")
    bad = [
        n.value
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant)
        and isinstance(n.value, str)
        and pattern.match(n.value)
        and n.value.split(".")[0] in domains
    ]
    assert bad == []
    # f-strings that spell a domain prefix are caught as well.
    for n in ast.walk(tree):
        if isinstance(n, ast.JoinedStr) and n.values:
            first = n.values[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                assert not first.value.startswith(tuple(f"{d}." for d in domains))


def test_static_scan_catches_a_literal():
    tree = ast.parse('x = "sensor.alpha_ems_solar_power"')
    consts = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)]
    assert any(re.match(r"^[a-z_]+\.[a-z0-9_]+$", c) for c in consts)


@pytest.mark.parametrize("profile", [FULL, BARE])
def test_no_retired_or_deprecated_key_is_requested(profile):
    banned = set(RETIRED_SENSORS) | {key for key, _new in DEPRECATED_SENSORS}
    assert banned
    assert banned.isdisjoint(_requested_keys(profile))


def test_profile_without_ev_boiler_airco_requests_none_of_them():
    keys = set(_requested_keys(BARE))
    for gone in (
        const.SENSOR_EV_CHARGE_PLAN,
        const.SENSOR_EV_EXPECTED_SOC_AT_DEPARTURE,
        const.SENSOR_EV_DECISION_REASON,
        const.SENSOR_EXPECTED_EV,
        const.SENSOR_EXPECTED_BOILER,
        const.SENSOR_EXPECTED_HEATING_COOLING,
    ):
        assert gone not in keys
    config = build_dashboard(BARE, lambda key: f"sensor.x_{key}")
    paths = [v["path"] for v in config["views"]]
    assert "ev" not in paths
    assert "thermal" not in paths
    assert "_ev" not in _cards_text(config)
    assert "boiler" not in _cards_text(config)
    assert "heating" not in _cards_text(config)


@pytest.mark.parametrize(
    ("flags", "card"),
    [
        ({"has_boiler_plan": True}, True),
        ({"has_boiler": True}, False),  # device or forecast only
        ({}, False),
    ],
)
def test_expected_boiler_card_needs_boiler_planning(flags, card):
    keys = _requested_keys(InstallationProfile(has_pv=True, **flags))
    assert (const.SENSOR_EXPECTED_BOILER in keys) is card


def test_payback_boiler_row_keeps_the_wider_has_boiler_condition():
    wide = _requested_keys(InstallationProfile(has_pv=True, has_boiler=True))
    assert const.SENSOR_PAYBACK_BOILER in wide
    assert const.SENSOR_EXPECTED_BOILER not in wide


def test_requested_keys_are_real_integration_keys():
    root = Path(generator_module.__file__).resolve().parents[1]
    source = "".join(
        (root / name).read_text(encoding="utf-8")
        for name in (
            "sensor.py",
            "binary_sensor.py",
            "const.py",
            "ems/outage/const.py",
        )
    )
    # The system status sensor (#1095) is not in the integration yet; its key
    # resolves to nothing until it is registered.
    for key in set(_requested_keys(FULL)) - {"system_status"}:
        assert f'"{key}"' in source, key


def _expectations_keys(profile: InstallationProfile) -> list[str]:
    seen: list[str] = []

    def resolve(key):
        seen.append(key)
        return f"sensor.{key}"

    config = build_dashboard(profile, resolve=resolve)
    view = next(v for v in config["views"] if v.get("path") == "expectations")
    ids = [
        i if isinstance(i, str) else i["entity"]
        for c in view["sections"][0]["cards"]
        for i in c.get("entities", [])
    ]
    return [i.removeprefix("sensor.") for i in ids]


def test_expected_card_lists_house_ev_total_per_day_with_ev():
    keys = _expectations_keys(FULL)
    assert keys[:8] == [
        const.SENSOR_EXPECTED_BASE_TODAY,
        const.SENSOR_EXPECTED_EV_TODAY,
        const.SENSOR_EXPECTED_LOAD_TODAY,
        const.SENSOR_EXPECTED_AIRCO_TODAY,
        const.SENSOR_EXPECTED_BASE_TOMORROW,
        const.SENSOR_EXPECTED_EV_TOMORROW,
        const.SENSOR_EXPECTED_AIRCO_TOMORROW,
        const.SENSOR_EXPECTED_LOAD_TOMORROW,
    ]


def test_expected_card_has_no_ev_entries_without_ev():
    keys = _expectations_keys(BARE)
    assert const.SENSOR_EXPECTED_EV_TODAY not in keys
    assert const.SENSOR_EXPECTED_EV_TOMORROW not in keys
    assert keys[:6] == [
        const.SENSOR_EXPECTED_BASE_TODAY,
        const.SENSOR_EXPECTED_LOAD_TODAY,
        const.SENSOR_EXPECTED_AIRCO_TODAY,
        const.SENSOR_EXPECTED_BASE_TOMORROW,
        const.SENSOR_EXPECTED_AIRCO_TOMORROW,
        const.SENSOR_EXPECTED_LOAD_TOMORROW,
    ]


def test_reserve_card_shows_level_reason_and_guard():
    ids = {k: f"sensor.x_{k}" for k in _requested_keys(FULL)}
    config = build_dashboard(FULL, lambda key: ids.get(key))
    reason = ids[const.SENSOR_EMERGENCY_RESERVE_REASON]
    cards = [c for v in config["views"] for s in v["sections"] for c in s["cards"]]
    card = next(c for c in cards if c.get("title") == "Emergency reserve status")
    assert card["type"] == "markdown"
    for attribute in ("level", "reason_code", "reserve_guard"):
        assert f"state_attr('{reason}', '{attribute}')" in card["content"]
    assert "@" not in card["content"]


def test_ev_view_skips_ev_plan_sensors_that_were_not_created():
    """With EV planning off the two plan sensors are not registered (#2125).

    The generator resolves every key through the registry, so the EV view must
    not mention them and must not build a source note for them.
    """
    absent = {
        const.SENSOR_EV_CHARGE_PLAN,
        const.SENSOR_EV_EXPECTED_SOC_AT_DEPARTURE,
    }
    config = build_dashboard(
        FULL, lambda key: None if key in absent else f"sensor.x_{key}"
    )
    assert "ev" in [v["path"] for v in config["views"]]
    text = _cards_text(config)
    assert "ev_charge_plan" not in text
    assert "ev_expected_soc_at_departure" not in text
    assert "sensor.x_ev_decision_reason" in text
    assert generator_module._source_notes(None, lambda key: key) == []
    with_keys = _cards_text(build_dashboard(FULL, lambda key: f"sensor.x_{key}"))
    assert "ev_charge_plan" in with_keys


def _render(template: str, states: dict, attrs: dict) -> str:
    import jinja2

    env = jinja2.Environment()
    return env.from_string(template).render(
        states=lambda entity: states[entity],
        state_attr=lambda entity, name: attrs.get(entity, {}).get(name),
    )


def test_ev_cards_show_the_status_text_for_an_empty_value():
    """#4997: the EV plan and expected-EV rows show status_text, not unknown."""
    config = build_dashboard(FULL, lambda key: f"sensor.x_{key}")
    ev_view = next(v for v in config["views"] if v["path"] == "ev")
    text = _cards_text(config)
    assert "sensor.x_ev_connection_status" in text
    markdown = [
        c["content"]
        for section in ev_view["sections"]
        for c in section["cards"]
        if c["type"] == "markdown" and "ev_charge_plan" in c.get("content", "")
    ]
    assert markdown, "the EV plan status card is missing"
    for entity in (
        "sensor.x_ev_charge_plan",
        "sensor.x_ev_expected_cost",
        "sensor.x_ev_expected_soc_at_departure",
        "sensor.x_expected_ev_need",
    ):
        assert entity in markdown[0]
    empty = {"sensor.x_ev_expected_cost": "unknown"}
    out = _render(
        "".join(
            line
            for line in markdown[0].split("\n\n")
            if "sensor.x_ev_expected_cost" in line
        ),
        {**dict.fromkeys(("sensor.x_ev_expected_cost",), "5"), **empty},
        {"sensor.x_ev_expected_cost": {"status_text": "Niet aangesloten"}},
    )
    assert "Niet aangesloten" in out
    filled = _render(
        next(line for line in markdown[0].split("\n\n") if "expected_cost" in line),
        {"sensor.x_ev_expected_cost": "1.5"},
        {"sensor.x_ev_expected_cost": {"status_text": "Niet aangesloten"}},
    )
    assert "1.5" in filled
    assert "Niet aangesloten" not in filled


def test_expected_ev_card_prefers_the_status_text_over_the_reason():
    cards = generator_module._expected_ev_cards(
        lambda key: f"sensor.x_{key}", lambda key: key, True
    )
    content = cards[0]["content"].split("\n\n")[0]
    empty = _render(
        content,
        {"sensor.x_expected_ev_today": "unknown"},
        {
            "sensor.x_expected_ev_today": {
                "status_text": "Not connected",
                "unavailable_reason_text": "No car is connected.",
            }
        },
    )
    assert "Not connected" in empty
    assert "No car is connected" not in empty


@pytest.mark.parametrize(
    ("kind", "label"),
    [
        ("plan", "expected_ev_source_plan"),
        ("user_set", "expected_ev_source_user_set"),
        ("history", "expected_ev_source_history"),
    ],
)
def test_expected_ev_card_shows_the_translated_source_kind(kind, label):
    cards = generator_module._expected_ev_cards(
        lambda key: f"sensor.x_{key}", lambda key: f"T:{key}", True
    )
    content = cards[0]["content"].split("\n\n")[0]
    shown = _render(
        content,
        {"sensor.x_expected_ev_today": "4.0"},
        {"sensor.x_expected_ev_today": {"source_kind": kind}},
    )
    assert f"(T:{label})" in shown
    bare = _render(
        content,
        {"sensor.x_expected_ev_today": "4.0"},
        {"sensor.x_expected_ev_today": {}},
    )
    assert "(T:" not in bare


def test_expected_ev_source_labels_exist_in_both_languages():
    from custom_components.alpha_ems_manager.dashboard import titles

    for lang in ("en", "nl"):
        for kind in ("plan", "user_set", "history"):
            assert titles.title_lookup(lang)(f"expected_ev_source_{kind}")


def _savings_card(language: str, resolver=lambda key: f"sensor.x_{key}"):
    config = build_dashboard(FULL, resolver, language=language)
    cards = [
        c
        for view in config["views"]
        for section in view.get("sections", [])
        for c in section["cards"]
        if c["type"] == "markdown" and "savings_vs_no_battery" in c.get("content", "")
    ]
    return cards[0] if cards else None


@pytest.mark.parametrize(
    ("language", "days_word", "no_value", "money", "window"),
    [
        (
            "en",
            "days",
            "No value or no window available",
            "€ 14.80",
            "2026-12-15 to 2026-12-31",
        ),
        (
            "nl",
            "dagen",
            "Geen waarde of geen venster beschikbaar",
            "€ 14,80",
            "15-12-2026 t/m 31-12-2026",
        ),
    ],
)
def test_net_return_card_shows_window_and_days_per_figure(
    language, days_word, no_value, money, window
):
    card = _savings_card(language)
    assert card is not None
    assert card["type"] == "markdown"
    assert not re.search(
        r"\d", re.sub(r"sensor\.x_\w+|\{[%{].*?[%}]\}", "", card["content"])
    )
    ids = {
        const.SENSOR_NET_RETURN_AFTER_WEAR: ("period", "sealed_days"),
        const.SENSOR_SAVINGS_VS_NO_BATTERY: ("window", "days"),
        const.SENSOR_SAVINGS_VS_SELF_CONSUMPTION: ("window", "days"),
    }
    lines = card["content"].split("\n\n")
    assert len(lines) == 3
    for line, (key, (win, days)) in zip(lines, ids.items(), strict=True):
        entity = f"sensor.x_{key}"
        assert entity in line
        full = _render(
            line,
            {entity: "14.8"},
            {entity: {win: "2026-12-15/2026-12-31", days: 15}},
        )
        assert money in full
        assert f"{window}, 15 {days_word}" in full
        # unknown state, missing window, missing days: the no-value text.
        for st, attrs in (
            ("unknown", {win: "w", days: 3}),
            ("unavailable", {win: "w", days: 3}),
            ("14.8", {days: 3}),
            ("14.8", {win: "w"}),
        ):
            out = _render(line, {entity: st}, {entity: attrs})
            assert no_value in out
            assert "14.8" not in out


def test_net_return_card_skips_a_missing_entity():
    card = _savings_card(
        "en",
        lambda key: (
            None
            if key == const.SENSOR_SAVINGS_VS_SELF_CONSUMPTION
            else f"sensor.x_{key}"
        ),
    )
    assert card is not None
    assert "savings_vs_self_consumption" not in card["content"]
    assert len(card["content"].split("\n\n")) == 2
