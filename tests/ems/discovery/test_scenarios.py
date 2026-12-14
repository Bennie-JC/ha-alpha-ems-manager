"""Scenario library: validity, determinism and the brand deny-list."""

from __future__ import annotations

import json
from dataclasses import fields, is_dataclass

import pytest

from custom_components.alpha_ems_manager.ems.discovery import RegistrySnapshot
from custom_components.alpha_ems_manager.ems.discovery.classify import run_classifiers
from custom_components.alpha_ems_manager.option_suggestions import (
    detected_source_entities,
)
from tests.ems.discovery.scenarios import ALL_SCENARIOS, find_denied, loader
from tests.ems.discovery.scenarios.denylist import DENYLIST_TOKENS, find_denied_in_json

NAMES = sorted(ALL_SCENARIOS)


def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif is_dataclass(obj):
        for f in fields(obj):
            yield from _strings(getattr(obj, f.name))
    elif isinstance(obj, tuple | list):
        for item in obj:
            yield from _strings(item)


def test_at_least_eight_scenarios():
    assert len(ALL_SCENARIOS) >= 8


@pytest.mark.parametrize("name", NAMES)
def test_scenario_is_valid(name):
    sc = ALL_SCENARIOS[name]()
    snap = sc.snapshot
    assert isinstance(snap, RegistrySnapshot)
    ids = [e.entity_id for e in snap.entities]
    assert len(ids) == len(set(ids))
    assert {s.entity_id for s in snap.states} == set(ids)
    device_ids = {d.device_id for d in snap.devices}
    entry_ids = {c.entry_id for c in snap.config_entries}
    assert len(device_ids) == len(snap.devices)
    for e in snap.entities:
        assert e.device_id is None or e.device_id in device_ids
    for d in snap.devices:
        assert d.via_device_id is None or d.via_device_id in device_ids
        assert set(d.config_entry_ids) <= entry_ids
    assert sc.expected_counts


def test_expected_counts():
    assert ALL_SCENARIOS["grid_only"]().expected_counts == {"grid_meter": 1}
    full = ALL_SCENARIOS["full"]().expected_counts
    assert full == {
        "inverter": 1,
        "pv": 1,
        "battery": 1,
        "grid_meter": 1,
        "ev": 1,
        "charger": 1,
        "climate": 1,
        "boiler": 1,
        "ups": 1,
    }
    assert "battery" not in ALL_SCENARIOS["no_battery"]().expected_counts
    assert "pv" not in ALL_SCENARIOS["no_pv"]().expected_counts


def test_full_scenario_has_via_device_and_metadata():
    snap = ALL_SCENARIOS["full"]().snapshot
    assert any(d.via_device_id for d in snap.devices)
    assert any(e.entity_category == "diagnostic" for e in snap.entities)
    assert any(e.translation_key for e in snap.entities)
    assert any(e.state_class == "total_increasing" for e in snap.entities)


def test_noisy_scenario_is_noisy():
    snap = ALL_SCENARIOS["noisy"]().snapshot
    units = {e.unit for e in snap.entities}
    assert "zorps" in units
    assert "KW" in units and "wh" in units
    assert any(e.disabled for e in snap.entities)
    powers = [
        e for e in snap.entities if e.entity_id.startswith("sensor.test_pv_power")
    ]
    assert len(powers) == 2


@pytest.mark.parametrize("name", NAMES)
def test_scenarios_are_deterministic(name):
    assert ALL_SCENARIOS[name]() == ALL_SCENARIOS[name]()
    assert ALL_SCENARIOS[name]().snapshot is not ALL_SCENARIOS[name]().snapshot


@pytest.mark.parametrize("name", NAMES)
def test_no_fixture_string_matches_denylist(name):
    for text in _strings(ALL_SCENARIOS[name]().snapshot):
        assert find_denied(text) == [], text
    # state attributes hold plain values too
    for st in ALL_SCENARIOS[name]().snapshot.states:
        for key, value in st.attributes:
            assert find_denied(f"{key} {value}") == []


@pytest.mark.parametrize("path", loader.fixture_paths(), ids=lambda p: p.stem)
def test_json_fixture_strings_match_no_denylist_token(path):
    assert find_denied_in_json(json.loads(path.read_text(encoding="utf-8"))) == []


def test_json_denylist_scan_finds_keys_and_nested_values():
    doc = {"a": [{"name": "My Victron box"}], "http://x": "ok"}
    assert sorted(t for _, t in find_denied_in_json(doc)) == [
        r"\bhttps?://",
        "victron",
    ]
    assert find_denied_in_json({"name": "Vendor A"}) == []


def test_denylist_helper_detects_tokens():
    assert tuple(t for t in DENYLIST_TOKENS if t == t.lower()) == DENYLIST_TOKENS
    assert find_denied("My Victron box") == ["victron"]
    assert find_denied("host http://192.168.1.5/x") == [
        r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b",
        r"\bhttps?://",
    ]
    assert find_denied("Vendor A Model X") == []


INSTALL_FIXTURES = ("alphaess_standard", "alphaess_extended")


def test_install_fixtures_expected_counts():
    standard = ALL_SCENARIOS["alphaess_standard"]().expected_counts
    assert standard == {"inverter": 1, "pv": 1, "battery": 1, "grid_meter": 1}
    profile = run_classifiers(ALL_SCENARIOS["alphaess_standard"]().snapshot)
    assert set(detected_source_entities(profile)) == {
        "battery_soc_entity",
        "battery_power_entity",
        "pv_power_entity",
        "grid_power_entity",
        "house_load_entity",
    }
    extended = ALL_SCENARIOS["alphaess_extended"]().expected_counts
    assert extended == {**standard, "ev": 1, "charger": 1, "boiler": 1}


def test_extended_fixture_only_adds_to_the_standard_one():
    standard = ALL_SCENARIOS["alphaess_standard"]().snapshot
    extended = ALL_SCENARIOS["alphaess_extended"]().snapshot
    assert set(standard.entities) < set(extended.entities)
    added = {e.entity_id for e in extended.entities} - {
        e.entity_id for e in standard.entities
    }
    assert added
    assert all(("ev" in i or "boiler" in i) for i in added)


@pytest.mark.parametrize("name", INSTALL_FIXTURES)
def test_install_fixtures_use_invented_ids_only(name):
    for e in ALL_SCENARIOS[name]().snapshot.entities:
        assert e.entity_id.split(".", 1)[1].startswith("test_"), e.entity_id


@pytest.mark.parametrize(
    "text",
    [
        "AL20012345678",
        "sensor.al20012345678_power",
        "aa:bb:cc:dd:ee:ff",
        "52.37403",
        "1012 AB",
        "Hoofdstraat 12",
        "10 Main Street",
    ],
)
def test_denylist_rejects_location_and_serial_like_identifiers(text):
    assert find_denied(text)


@pytest.mark.parametrize("text", ["1234.5", "1200", "sensor.test_pv_power", "3000 W"])
def test_denylist_keeps_plain_fixture_values_clean(text):
    assert find_denied(text) == []
