"""Units fed to the units-and-signs health check (synthetic states only)."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.ems.health import (
    SEVERITY_OK,
    SEVERITY_PROBLEM,
    run_checks,
)
from custom_components.alpha_ems_manager.ems_runtime.health_collect import (
    build_registry,
    collect_inputs,
)
from custom_components.alpha_ems_manager.normalization import power_units_for

from .conftest import BATTERY_SOC, HOUSE_LOAD


def _units_results(coordinator):
    return [
        r
        for r in run_checks(collect_inputs(coordinator), build_registry())
        if r.check_id == "units_and_signs"
    ]


def test_the_registry_holds_the_units_check() -> None:
    assert "units_and_signs" in {
        c.check_id for checks in build_registry().values() for c in checks
    }


def test_power_units_for_follows_an_accepted_unit_and_else_is_canonical() -> None:
    for unit in ("W", "kW", "MW", "KW", "w"):
        assert power_units_for(unit) == (unit,)
    for unit in ("kWh", "", None, "%"):
        assert power_units_for(unit) == ("W", "kW", "MW")


@pytest.mark.parametrize("unit", ["W", "kW", "MW", "KW", "w"])
async def test_an_accepted_power_unit_is_ok(
    hass: HomeAssistant, setup_integration: MockConfigEntry, unit: str
) -> None:
    hass.states.async_set(HOUSE_LOAD, "2", {"unit_of_measurement": unit})
    results = _units_results(setup_integration.runtime_data)
    assert [r.severity for r in results] == [SEVERITY_OK]


@pytest.mark.parametrize("attrs", [{"unit_of_measurement": "kWh"}, {}])
async def test_a_wrong_or_missing_power_unit_is_a_problem(
    hass: HomeAssistant, setup_integration: MockConfigEntry, attrs: dict
) -> None:
    hass.states.async_set(HOUSE_LOAD, "2", attrs)
    results = _units_results(setup_integration.runtime_data)
    assert [r.severity for r in results] == [SEVERITY_PROBLEM]
    assert results[0].fix_key == "health.unit_wrong"
    assert results[0].params["role"] == "house load"
    assert results[0].params["unit"] == attrs.get("unit_of_measurement", "")


async def test_battery_charge_must_be_a_percentage(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.states.async_set(BATTERY_SOC, "55", {"unit_of_measurement": "W"})
    results = _units_results(setup_integration.runtime_data)
    assert [r.severity for r in results] == [SEVERITY_PROBLEM]
    assert results[0].params["role"] == "battery charge"


@pytest.mark.parametrize("state", ["unavailable", None])
async def test_a_missing_or_unavailable_sensor_gives_no_units_problem(
    hass: HomeAssistant, setup_integration: MockConfigEntry, state: str | None
) -> None:
    if state is None:
        hass.states.async_remove(HOUSE_LOAD)
    else:
        hass.states.async_set(HOUSE_LOAD, state, {})
    results = _units_results(setup_integration.runtime_data)
    assert [r.severity for r in results] == [SEVERITY_OK]
