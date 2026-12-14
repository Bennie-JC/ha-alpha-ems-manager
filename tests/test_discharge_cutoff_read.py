"""The inverter's discharge cutoff is read as percent only, never raising."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.alphaess_adapter import (
    read_discharge_cutoff_percent,
)
from custom_components.alpha_ems_manager.alphaess_device import (
    NUMBER_DISCHARGE_CUTOFF_SOC,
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
