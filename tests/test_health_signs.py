"""Sign check inputs: PV and house load sample windows, one sample per run."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.ems.health import run_checks
from custom_components.alpha_ems_manager.ems.health.checks_inputs import SENSORS_KEY
from custom_components.alpha_ems_manager.ems_runtime.health_collect import (
    SAMPLE_WINDOW,
    build_registry,
    collect_inputs,
)

from .conftest import BATTERY_POWER, BATTERY_SOC, GRID_POWER, HOUSE_LOAD, PV_POWER

_W = {"unit_of_measurement": "W"}


def _fresh(coordinator):
    """Drop samples the setup run already took, so tests count from zero."""
    coordinator._health_power_samples = {}
    return coordinator


def _sensors(coordinator):
    return {s.role: s for s in collect_inputs(coordinator).values[SENSORS_KEY]}


def _sign_problems(coordinator):
    return [
        r
        for r in run_checks(collect_inputs(coordinator), build_registry())
        if r.fix_key == "health.sign_swapped"
    ]


async def test_expected_sign_only_for_pv_and_house_load(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    for entity in (HOUSE_LOAD, PV_POWER, BATTERY_POWER, GRID_POWER, BATTERY_SOC):
        hass.states.async_set(entity, "100", _W)
    sensors = _sensors(_fresh(setup_integration.runtime_data))
    assert sensors["solar power"].expected_sign == 1
    assert sensors["house load"].expected_sign == 1
    for role in ("battery power", "grid power", "battery charge"):
        assert sensors[role].expected_sign is None
        assert sensors[role].samples == ()


@pytest.mark.parametrize(
    ("entity", "role"), [(PV_POWER, "solar power"), (HOUSE_LOAD, "house load")]
)
async def test_negative_samples_give_a_sign_problem(
    hass: HomeAssistant, setup_integration: MockConfigEntry, entity: str, role: str
) -> None:
    coordinator = _fresh(setup_integration.runtime_data)
    hass.states.async_set(entity, "-200", _W)
    for _ in range(4):
        collect_inputs(coordinator)
    results = [r for r in _sign_problems(coordinator) if r.params["role"] == role]
    assert len(results) == 1  # 4 calls + the check's own call


async def test_positive_samples_give_no_sign_problem(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = _fresh(setup_integration.runtime_data)
    hass.states.async_set(PV_POWER, "200", _W)
    hass.states.async_set(HOUSE_LOAD, "200", _W)
    for _ in range(8):
        collect_inputs(coordinator)
    assert _sign_problems(coordinator) == []


async def test_fewer_than_five_samples_give_no_result(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = _fresh(setup_integration.runtime_data)
    hass.states.async_set(PV_POWER, "-200", _W)
    for _ in range(3):
        collect_inputs(coordinator)
    assert _sign_problems(coordinator) == []  # the check's call is the 4th sample


async def test_one_sample_per_collect_call(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = _fresh(setup_integration.runtime_data)
    hass.states.async_set(PV_POWER, "150", _W)
    for n in range(1, 6):
        assert len(_sensors(coordinator)["solar power"].samples) == n


async def test_buffer_is_bounded_and_skips_unavailable(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = _fresh(setup_integration.runtime_data)
    hass.states.async_set(PV_POWER, "unavailable", _W)
    assert _sensors(coordinator)["solar power"].samples == ()
    hass.states.async_set(PV_POWER, "unknown", _W)
    assert _sensors(coordinator)["solar power"].samples == ()
    hass.states.async_set(PV_POWER, "1", {"unit_of_measurement": "kW"})
    for _ in range(SAMPLE_WINDOW + 5):
        sensors = _sensors(coordinator)
    samples = sensors["solar power"].samples
    assert len(samples) == SAMPLE_WINDOW
    assert set(samples) == {1000.0}
