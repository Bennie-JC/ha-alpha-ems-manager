"""The inverter's discharge cutoff is read as percent only, never raising."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.alphaess_adapter import (
    read_discharge_cutoff_percent,
)
from custom_components.alpha_ems_manager.alphaess_device import (
    NUMBER_DISCHARGE_CUTOFF_SOC,
    SENSOR_DISCHARGE_CUTOFF_SOC,
)


@pytest.mark.parametrize(
    ("state", "attrs", "expected"),
    [
        ("12", {"unit_of_measurement": "%"}, 12.0),
        ("12", {}, 12.0),
        ("unavailable", {"unit_of_measurement": "%"}, None),
        ("unknown", {}, None),
        ("abc", {}, None),
        ("500", {"unit_of_measurement": "W"}, None),  # a non-percent unit
        ("0.12", {"unit_of_measurement": "kWh"}, None),
        ("150", {"unit_of_measurement": "%"}, None),
        ("-3", {"unit_of_measurement": "%"}, None),
    ],
)
def test_read_discharge_cutoff_percent(hass, state, attrs, expected):
    hass.states.async_set(NUMBER_DISCHARGE_CUTOFF_SOC, state, attrs)
    assert read_discharge_cutoff_percent(hass) == expected


def test_missing_entity_gives_none(hass):
    assert read_discharge_cutoff_percent(hass) is None


PCT = {"unit_of_measurement": "%"}


def test_sensor_used_when_number_unavailable(hass):
    hass.states.async_set(NUMBER_DISCHARGE_CUTOFF_SOC, "unavailable", PCT)
    hass.states.async_set(SENSOR_DISCHARGE_CUTOFF_SOC, "17", PCT)
    assert read_discharge_cutoff_percent(hass) == 17.0


@pytest.mark.parametrize(
    ("number", "sensor", "expected"),
    [("12", "17", 17.0), ("20", "13", 20.0), ("15", "15", 15.0)],
)
def test_both_readable_returns_higher(hass, number, sensor, expected):
    hass.states.async_set(NUMBER_DISCHARGE_CUTOFF_SOC, number, PCT)
    hass.states.async_set(SENSOR_DISCHARGE_CUTOFF_SOC, sensor, PCT)
    assert read_discharge_cutoff_percent(hass) == expected


@pytest.mark.parametrize(
    ("state", "attrs"),
    [
        ("500", {"unit_of_measurement": "W"}),
        ("150", PCT),
        ("-3", PCT),
        ("unavailable", PCT),
    ],
)
def test_invalid_sensor_ignored(hass, state, attrs):
    hass.states.async_set(SENSOR_DISCHARGE_CUTOFF_SOC, state, attrs)
    assert read_discharge_cutoff_percent(hass) is None
    hass.states.async_set(NUMBER_DISCHARGE_CUTOFF_SOC, "12", PCT)
    assert read_discharge_cutoff_percent(hass) == 12.0


def test_input_number_helper_never_read(hass):
    hass.states.async_set(NUMBER_DISCHARGE_CUTOFF_SOC, "15", PCT)
    hass.states.async_set("input_number.alphaess_discharge_cutoff_soc", "5", PCT)
    hass.states.async_set("input_number.alphaess_discharging_cutoff_soc", "5", PCT)
    assert read_discharge_cutoff_percent(hass) == 15.0
    hass.states.async_remove(NUMBER_DISCHARGE_CUTOFF_SOC)
    assert read_discharge_cutoff_percent(hass) is None
