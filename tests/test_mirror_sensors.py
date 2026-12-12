"""Measured mirror sensors: house load, PV, grid, battery power and SoC (#553).

All data is invented. Each sign quadrant is a literal worked out by hand.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.normalization import PowerFlows
from custom_components.alpha_ems_manager.sensor import SENSORS

CONFIG = SimpleNamespace(
    house_load_entity="sensor.invented_load",
    pv_power_entity="sensor.invented_pv",
    grid_power_entity="sensor.invented_grid",
    battery_power_entity="sensor.invented_battery",
    battery_soc_entity="sensor.invented_soc",
)


def _description(key: str):
    return next(d for d in SENSORS if d.key == key)


def _coordinator(flows: PowerFlows, soc: float | None = None) -> MagicMock:
    coordinator = MagicMock()
    coordinator.config = CONFIG
    coordinator.read_flows.return_value = flows
    coordinator.read_soc_percent.return_value = soc
    return coordinator


def _value(key: str, flows: PowerFlows, soc: float | None = None):
    return _description(key).value_fn(_coordinator(flows, soc))


def test_the_five_sensors_have_the_documented_units() -> None:
    for key in ("house_load_power", "solar_power", "grid_power", "battery_power"):
        description = _description(key)
        assert description.native_unit_of_measurement == "kW"
        assert description.device_class == "power"
        assert description.state_class == "measurement"
    soc = _description("battery_soc")
    assert soc.native_unit_of_measurement == "%"
    assert soc.device_class == "battery"


@pytest.mark.parametrize(
    ("charge_w", "discharge_w", "expected_kw"),
    [
        (2500.0, 0.0, 2.5),  # charging: positive
        (0.0, 1500.0, -1.5),  # discharging: negative
        (0.0, 0.0, 0.0),  # idle
    ],
)
def test_battery_power_is_positive_when_charging(
    charge_w: float, discharge_w: float, expected_kw: float
) -> None:
    flows = PowerFlows(battery_charge_w=charge_w, battery_discharge_w=discharge_w)
    assert _value("battery_power", flows) == expected_kw


@pytest.mark.parametrize(
    ("import_w", "export_w", "expected_kw"),
    [
        (3200.0, 0.0, 3.2),  # importing: positive
        (0.0, 4100.0, -4.1),  # exporting: negative
        (0.0, 0.0, 0.0),  # balanced
    ],
)
def test_grid_power_is_positive_when_importing(
    import_w: float, export_w: float, expected_kw: float
) -> None:
    flows = PowerFlows(grid_import_w=import_w, grid_export_w=export_w)
    assert _value("grid_power", flows) == expected_kw


def test_house_load_and_pv_are_converted_to_kw() -> None:
    flows = PowerFlows(house_load_w=1234.0, pv_w=5600.0)
    assert _value("house_load_power", flows) == 1.234
    assert _value("solar_power", flows) == 5.6


def test_unavailable_inputs_give_unknown_never_zero() -> None:
    flows = PowerFlows()
    for key in ("house_load_power", "solar_power", "grid_power", "battery_power"):
        assert _value(key, flows) is None, key
    assert _value("battery_soc", flows, None) is None
    # One side missing is unknown as well, not the other side alone.
    assert _value("grid_power", PowerFlows(grid_import_w=100.0)) is None
    assert _value("battery_power", PowerFlows(battery_discharge_w=100.0)) is None


def test_battery_soc_is_fed_by_the_coordinator_accessor() -> None:
    coordinator = _coordinator(PowerFlows(), soc=64.5)
    assert _description("battery_soc").value_fn(coordinator) == 64.5
    coordinator.read_soc_percent.assert_called_once_with()


def test_the_public_accessor_wraps_the_private_soc_reader() -> None:
    coordinator = MagicMock(spec=AlphaEmsCoordinator)
    coordinator._read_soc_percent.return_value = 42.0
    assert AlphaEmsCoordinator.read_soc_percent(coordinator) == 42.0
    coordinator._read_soc_percent.return_value = None
    assert AlphaEmsCoordinator.read_soc_percent(coordinator) is None


def test_attributes_carry_the_source_entity_and_the_sign_convention() -> None:
    coordinator = _coordinator(PowerFlows())
    expected = {
        "house_load_power": "sensor.invented_load",
        "solar_power": "sensor.invented_pv",
        "grid_power": "sensor.invented_grid",
        "battery_power": "sensor.invented_battery",
        "battery_soc": "sensor.invented_soc",
    }
    for key, entity in expected.items():
        attrs = _description(key).attributes_fn(coordinator)
        assert attrs["source_entity"] == entity
        assert attrs["sign_convention"]
    grid = _description("grid_power").attributes_fn(coordinator)["sign_convention"]
    assert "importing" in grid and "exporting" in grid
    battery = _description("battery_power").attributes_fn(coordinator)[
        "sign_convention"
    ]
    assert "charging" in battery and "discharging" in battery


def test_a_missing_source_entity_is_none() -> None:
    coordinator = _coordinator(PowerFlows())
    coordinator.config = SimpleNamespace(pv_power_entity=None)
    attrs = _description("solar_power").attributes_fn(coordinator)
    assert attrs["source_entity"] is None
