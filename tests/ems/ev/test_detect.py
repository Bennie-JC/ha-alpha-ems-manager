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


def _snapshot_states() -> list[SimpleNamespace]:
    return [
        st("number.audi_a3_global_charge_target", unit_of_measurement="%"),
        st("binary_sensor.audi_a3_plug_state", device_class="plug"),
        st("sensor.audi_a3_vehicle_data_age", unit_of_measurement="min"),
        st(
            "sensor.easee_sessie_energie",
            device_class="energy",
            unit_of_measurement="kWh",
        ),
        # Unrelated: a smart plug, a house energy sensor, a generic age sensor.
        st("binary_sensor.kitchen_plug_state_x", device_class="plug"),
        st("sensor.house_energy", device_class="energy", unit_of_measurement="kWh"),
        st("sensor.weather_data_age", unit_of_measurement="min"),
        st("number.thermostat_target", unit_of_measurement="%"),
    ]


def test_snapshot_shaped_states_give_limit_plug_age_and_energy() -> None:
    got = suggest_ev_entities(_snapshot_states())
    assert got["ev_charge_limit_entity"] == "number.audi_a3_global_charge_target"
    assert got["ev_plug_entity"] == "binary_sensor.audi_a3_plug_state"
    assert got["ev_soc_age_entity"] == "sensor.audi_a3_vehicle_data_age"
    assert got["ev_energy_added_entity"] == "sensor.easee_sessie_energie"
    # The charge limit is never mistaken for the car SoC or state sensor.
    assert "ev_soc_entity" not in got
    assert "ev_state_entity" not in got


def test_unrelated_entities_are_not_suggested_for_the_new_keys() -> None:
    got = suggest_ev_entities(_snapshot_states()[5:])
    assert got == {}


def test_own_entities_are_not_suggested_for_the_new_keys() -> None:
    from custom_components.alpha_ems_manager.ems.discovery.own import (
        build_own_context,
    )

    own = build_own_context(["e1"])
    states = [st("number.alpha_ems_ev_charge_limit", unit_of_measurement="%")]
    assert suggest_ev_entities(states, own=own) == {}
