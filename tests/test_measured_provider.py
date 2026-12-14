"""Measured household load serves from the day store, never from the plan."""

from __future__ import annotations

import ast
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.components.sensor import SensorDeviceClass

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.const import (
    SENSOR_ACTUAL_LOAD_SO_FAR,
    SENSOR_MEASURED_LOAD_SO_FAR,
)
from custom_components.alpha_ems_manager.data_provider.measured import (
    measured_load_today,
)
from custom_components.alpha_ems_manager.data_provider.reasons import REASON_CODES
from custom_components.alpha_ems_manager.data_provider.types import Kind
from custom_components.alpha_ems_manager.storage import DayRecord

DAY = date(2026, 6, 1)
MODULE = Path(sensor_module.__file__).parent / "data_provider" / "measured.py"
FORBIDDEN = ("plan", "ems_runner", "ems_plan_view")


def _coordinator(with_record: bool = True):
    record = DayRecord(day=DAY, tz_key="Europe/Amsterdam")
    record.measured = [1.5] * 4 + [None] * 92
    record.ev = [1.2] * 4 + [None] * 92
    record.ev_expected = [True] * 96
    record.pv = [None] * 96
    days = {DAY: record} if with_record else {}

    def no_view():
        raise AssertionError("the measured value must not read a plan view")

    return SimpleNamespace(
        store=SimpleNamespace(days=days),
        display_plan_view=lambda: None,
        lp_plan_view=no_view,
    )


@pytest.fixture(autouse=True)
def _today():
    with patch(
        "custom_components.alpha_ems_manager.sensor_provider.dt_util.now"
    ) as now:
        now.return_value.date.return_value = DAY
        yield


def _descriptions():
    return {
        d.key: d
        for d in (
            *sensor_module.EXPECTATION_TOTAL_SENSORS,
            *sensor_module.EXPECTATION_SENSORS,
        )
    }


def test_readings_come_from_the_day_store() -> None:
    readings = measured_load_today(_coordinator())
    assert readings["total"].value == pytest.approx(6.0)
    assert readings["ev"].value == pytest.approx(4.8)
    assert readings["base"].value == pytest.approx(1.2)
    for item in readings.values():
        assert item.kind is Kind.MEASURED and item.reason is None
        assert item.unit == "kWh" and item.source == "day_store"


def test_sensors_have_a_value_without_a_plan_view() -> None:
    coordinator = _coordinator()
    assert coordinator.display_plan_view() is None
    assert sensor_module._measured_so_far(coordinator) == 6.0
    assert sensor_module._base_load_so_far(coordinator) == 1.2
    attrs = sensor_module._measured_attributes(coordinator)
    assert attrs == {"includes_ev": True, "base_kwh": 1.2, "ev_kwh": 4.8}
    assert sensor_module._base_load_attributes(coordinator)["excludes"][0] == "ev"


def test_no_measured_data_gives_none_with_a_catalogue_reason() -> None:
    coordinator = _coordinator(with_record=False)
    for item in measured_load_today(coordinator).values():
        assert item.value is None
        assert item.reason in REASON_CODES
    assert sensor_module._measured_so_far(coordinator) is None
    assert sensor_module._base_load_so_far(coordinator) is None
    assert sensor_module._measured_attributes(coordinator) == {}
    assert sensor_module._base_load_attributes(coordinator) == {}


def test_import_boundary() -> None:
    tree = ast.parse(MODULE.read_text())
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported += [part for a in node.names for part in a.name.split(".")]
        elif isinstance(node, ast.ImportFrom):
            imported += (node.module or "").split(".")
            imported += [a.name for a in node.names]
    assert not [name for name in imported if name in FORBIDDEN]


@pytest.mark.parametrize(
    ("key", "name"),
    [
        (SENSOR_MEASURED_LOAD_SO_FAR, "Measured load so far"),
        (SENSOR_ACTUAL_LOAD_SO_FAR, "Base load so far"),
    ],
)
def test_sensor_identity_is_unchanged(key: str, name: str) -> None:
    description = _descriptions()[key]
    assert description.name == name
    assert description.native_unit_of_measurement == "kWh"
    assert description.device_class is SensorDeviceClass.ENERGY
    assert description.state_class is None
    assert description.key in ("measured_load_so_far", "actual_load_so_far")
