"""The dashboard never names a sensor this installation does not create (#2500).

The registry snapshot comes from the real sensor description functions, so a new
conditional sensor is covered without editing this file.
"""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import const, sensor
from custom_components.alpha_ems_manager.dashboard import (
    InstallationProfile,
    build_dashboard,
    registry_resolver,
)

ENTRY_ID = "synthetic_entry_2500"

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
BATTERY_ONLY = InstallationProfile(has_battery=True)
#: Profile flags that say yes while the sensors are not created.
OPTIMISTIC = FULL

PROFILES = {"bare": BARE, "battery_only": BATTERY_ONLY, "full": FULL}
INVESTMENTS = {
    "none": {},
    "one": {"battery": 5000.0},
    "two": {"battery": 5000.0, "boiler": 1500.0},
    "measured_two": {"battery": 5000.0, "pv": 8000.0},
}


def _all_keys() -> set[str]:
    seen: set[str] = set()
    build_dashboard(FULL, resolve=lambda key: seen.add(key))
    return seen


def _conditional_keys() -> set[str]:
    return (
        set(sensor._option_gated_sensor_keys())
        | set(sensor._PAYBACK_TOTAL_REMOVAL_KEYS)
        | {d.key for d in sensor.PAYBACK_DEVICE_SENSORS.values()}
    )


def _created(monkeypatch, investments, options) -> set[str]:
    monkeypatch.setattr(sensor, "device_investments", lambda _c: investments)
    coordinator = SimpleNamespace(ev_configured=False)
    payback = sensor._payback_descriptions(coordinator)
    created = {d.key for d in payback}
    if sensor._payback_total_possible(payback):
        created.add(sensor.PAYBACK_TOTAL_SENSOR.key)
    created |= {d.key for d in sensor._expectation_descriptions(options, coordinator)}
    return created


def _dashboard(monkeypatch, profile, investments, options):
    created = _created(monkeypatch, investments, options)
    present = (_all_keys() - _conditional_keys()) | (created & _conditional_keys())
    entries = [
        SimpleNamespace(unique_id=f"{ENTRY_ID}_{k}", entity_id=f"sensor.syn_{k}")
        for k in present
    ]
    return build_dashboard(profile, registry_resolver(entries, ENTRY_ID)), present


def _text(config) -> str:
    return repr(config)


@pytest.mark.parametrize("profile_name", PROFILES)
@pytest.mark.parametrize("invest_name", INVESTMENTS)
@pytest.mark.parametrize("boiler_plan", [False, True])
def test_dashboard_references_only_created_conditional_sensors(
    monkeypatch, profile_name, invest_name, boiler_plan
):
    options = {const.CONF_BOILER_PLANNING_ENABLED: boiler_plan}
    config, present = _dashboard(
        monkeypatch, PROFILES[profile_name], INVESTMENTS[invest_name], options
    )
    text = _text(config)
    referenced = set(re.findall(r"sensor\.syn_([a-z0-9_]+)", text))
    for key in _conditional_keys() - present:
        assert key not in referenced, key
    assert referenced <= present


def test_battery_only_without_boiler_plan_has_no_payback_total_or_boiler(monkeypatch):
    config, _ = _dashboard(
        monkeypatch,
        OPTIMISTIC,
        INVESTMENTS["one"],
        {const.CONF_BOILER_PLANNING_ENABLED: False},
    )
    text = _text(config)
    assert const.SENSOR_PAYBACK_TOTAL not in text
    assert const.SENSOR_EXPECTED_BOILER not in text


def test_battery_and_boiler_investments_have_no_payback_total_card(monkeypatch):
    config, present = _dashboard(
        monkeypatch,
        FULL,
        INVESTMENTS["two"],
        {const.CONF_BOILER_PLANNING_ENABLED: True},
    )
    assert const.SENSOR_PAYBACK_TOTAL not in present
    assert const.SENSOR_PAYBACK_TOTAL not in _text(config)


def test_both_cards_present_with_boiler_plan_and_two_measured_investments(monkeypatch):
    config, present = _dashboard(
        monkeypatch,
        FULL,
        INVESTMENTS["measured_two"],
        {const.CONF_BOILER_PLANNING_ENABLED: True},
    )
    text = _text(config)
    assert const.SENSOR_PAYBACK_TOTAL in present
    assert f"sensor.syn_{const.SENSOR_PAYBACK_TOTAL}" in text
    assert f"sensor.syn_{const.SENSOR_EXPECTED_BOILER}" in text


def test_a_leaking_unconditional_reference_would_be_caught(monkeypatch):
    """Proof that the check bites: a resolver that always answers leaks."""
    config = build_dashboard(FULL, lambda key: f"sensor.syn_{key}")
    assert f"sensor.syn_{const.SENSOR_PAYBACK_TOTAL}" in _text(config)


def test_plan_vs_executed_card_follows_the_lp_plan_series_entity():
    def cards(skip):
        config = build_dashboard(
            FULL, lambda key: None if key == skip else f"sensor.syn_{key}"
        )
        return _text(config)

    with_plan = cards(None)
    assert "plan_vs_executed" in with_plan
    assert f"sensor.syn_{const.SENSOR_LP_PLAN_SERIES}" in with_plan
    without = cards(const.SENSOR_LP_PLAN_SERIES)
    assert "plan_vs_executed" not in without
    assert const.SENSOR_LP_PLAN_SERIES not in without


def test_reserve_lines_follow_the_explanation_and_emergency_entities():
    def cards(skip):
        config = build_dashboard(
            BATTERY_ONLY, lambda key: None if key == skip else f"sensor.syn_{key}"
        )
        return _text(config)

    assert "reserve_readback_pct" in cards(None)
    without = cards(const.SENSOR_NG_DECISION_EXPLANATION)
    assert "reserve_readback_pct" not in without
    assert "write_floor_pct" not in without
    no_emergency = cards(const.SENSOR_EMERGENCY_RESERVE_PERCENT)
    assert "reserve_readback_pct" in no_emergency
    assert f"sensor.syn_{const.SENSOR_EMERGENCY_RESERVE_PERCENT}" not in no_emergency
