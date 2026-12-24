"""Auto-detection of EV entities from a synthetic state list."""

from __future__ import annotations

from types import SimpleNamespace

from custom_components.alpha_ems_manager.ems.ev.detect import suggest_ev_entities


def st(entity_id: str, **attrs: str) -> SimpleNamespace:
    return SimpleNamespace(entity_id=entity_id, attributes=attrs)


STATES = [
    st("sensor.car_battery", device_class="battery", unit_of_measurement="%"),
    st("sensor.home_battery", device_class="battery", unit_of_measurement="%"),
    st("binary_sensor.charger_cable", device_class="plug"),
    st("sensor.charger_power", device_class="power", unit_of_measurement="kW"),
    st(
        "sensor.charger_energy_session",
        device_class="energy",
        unit_of_measurement="kWh",
    ),
    st("sensor.house_load", device_class="power", unit_of_measurement="W"),
    st(
        "sensor.outside_temperature",
        device_class="temperature",
        unit_of_measurement="C",
    ),
]


def test_suggests_each_kind() -> None:
    assert suggest_ev_entities(STATES) == {
        "ev_soc_entity": "sensor.car_battery",
        "ev_charger_entity": "binary_sensor.charger_cable",
        "ev_power_entity": "sensor.charger_power",
        "ev_energy_added_entity": "sensor.charger_energy_session",
    }


def test_unrelated_entities_give_nothing() -> None:
    assert suggest_ev_entities([STATES[1], STATES[5], STATES[6]]) == {}


def test_empty_and_malformed_input() -> None:
    assert suggest_ev_entities([]) == {}
    assert suggest_ev_entities(None) == {}
    assert suggest_ev_entities([SimpleNamespace(entity_id=None, attributes=None)]) == {}


def test_own_entities_are_never_suggested():
    from custom_components.alpha_ems_manager.ems.discovery.own import (
        build_own_context,
    )

    own = build_own_context(["e1"])
    states = [
        *STATES,
        st(
            "sensor.alpha_ems_ev_charger_power",
            device_class="power",
            unit_of_measurement="kW",
        ),
    ]
    result = suggest_ev_entities(states, own=own)
    assert "sensor.alpha_ems_ev_charger_power" not in result.values()
    assert result == suggest_ev_entities(STATES, own=own)


def test_lifetime_counter_beats_session_counter_with_equal_base_score() -> None:
    states = [
        st(
            "sensor.charger_energy_a_session",
            device_class="energy",
            unit_of_measurement="kWh",
        ),
        st(
            "sensor.charger_energy_b",
            device_class="energy",
            unit_of_measurement="kWh",
            state_class="total_increasing",
        ),
    ]
    got = suggest_ev_entities(states)
    assert got["ev_energy_added_entity"] == "sensor.charger_energy_b"
    assert (
        suggest_ev_entities(states[:1])["ev_energy_added_entity"]
        == "sensor.charger_energy_a_session"
    )
