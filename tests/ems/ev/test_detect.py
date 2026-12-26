"""Auto-detection of EV entities from a synthetic state list."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.ems.ev.detect import (
    home_battery_counter_reason,
    is_home_battery_counter,
    suggest_ev_entities,
)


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


def _energy(entity_id: str, **extra: str) -> SimpleNamespace:
    return st(
        entity_id,
        device_class="energy",
        unit_of_measurement="kWh",
        state_class="total_increasing",
        **extra,
    )


BATTERY_COUNTER = "sensor.inverter_today_s_energy_charge_battery"


def test_battery_counter_alone_is_never_suggested_as_energy_added() -> None:
    assert "ev_energy_added_entity" not in suggest_ev_entities(
        [_energy(BATTERY_COUNTER)]
    )


def test_charger_session_sensor_wins_over_a_battery_counter() -> None:
    result = suggest_ev_entities(
        [
            _energy(BATTERY_COUNTER),
            st(
                "sensor.charger_energy_session",
                device_class="energy",
                unit_of_measurement="kWh",
            ),
        ]
    )
    assert result["ev_energy_added_entity"] == "sensor.charger_energy_session"


def test_wallbox_sensor_with_battery_in_its_name_is_not_excluded() -> None:
    result = suggest_ev_entities([_energy("sensor.wallbox_battery_energy_added")])
    assert result["ev_energy_added_entity"] == "sensor.wallbox_battery_energy_added"


def test_battery_soc_suggestion_is_unchanged() -> None:
    result = suggest_ev_entities(
        [
            st("sensor.car_battery", device_class="battery", unit_of_measurement="%"),
            _energy(BATTERY_COUNTER),
        ]
    )
    assert result["ev_soc_entity"] == "sensor.car_battery"


@pytest.mark.parametrize(
    ("entity_id", "name", "expected"),
    [
        (BATTERY_COUNTER, "", True),
        ("sensor.x", "Home Battery Charge Energy", True),
        ("sensor.wallbox_battery_energy", "", False),
        ("sensor.ev_battery_charged", "", False),
        ("sensor.battery_session_energy", "", False),
        ("sensor.car_energy", "", False),
        ("sensor.charge_total", "", False),
        ("sensor.x", None, False),
    ],
)
def test_is_home_battery_counter(
    entity_id: str, name: str | None, expected: bool
) -> None:
    assert is_home_battery_counter(entity_id, name, {}) is expected


def test_is_home_battery_counter_reads_the_friendly_name_attribute() -> None:
    assert is_home_battery_counter(
        "sensor.x_1", None, {"friendly_name": "House battery"}
    )


@pytest.mark.parametrize(
    ("entity_id", "platform", "reason"),
    [
        ("sensor.alphaess_today_s_energy_charge_battery", None, "known_entity"),
        ("sensor.house_battery_charged", None, "battery_name"),
        ("sensor.inverter_energy_charge", "alphaess", "battery_platform"),
        ("sensor.easee_sessie_energie", "easee", None),
        ("sensor.car_energy_added", "alphaess", None),
        ("sensor.wallbox_energy", "alphaess", None),
        ("sensor.inverter_energy_charge", "easee", None),
    ],
)
def test_home_battery_counter_reason(entity_id, platform, reason) -> None:
    assert home_battery_counter_reason(entity_id, platform) == reason
