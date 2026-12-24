"""House-load steps must not turn meter skew into a balance warning.

House load comes from the inverter's grid register and grid import from the P1
meter; they refresh a few seconds apart, so a house-load step leaves a short
residual that is not a fault. A failed, non-gross sample right after such a step
is attributed to ``load_transition`` and does not advance the debounce counter.
A sustained or gross imbalance still warns after the same number of checks.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

import custom_components.alpha_ems_manager.coordinator as coordinator_module
from custom_components.alpha_ems_manager.const import (
    BALANCE_BASE_ALLOWANCE_W,
    BALANCE_LOAD_STEP_W,
    BALANCE_REGIME_COMMAND_TRANSITION,
    BALANCE_REGIME_LOAD_TRANSITION,
    BALANCE_REGIME_STEADY_STATE,
    BALANCE_REGIMES,
    BALANCE_SUSTAINED_FAILURES,
)
from custom_components.alpha_ems_manager.energy_balance import (
    BalanceMonitor,
    evaluate_balance,
)
from custom_components.alpha_ems_manager.normalization import PowerFlows

from .conftest import (
    BATTERY_POWER,
    GRID_POWER,
    HOUSE_LOAD,
    PV_POWER,
    TEST_TIMEZONE,
    set_sensor,
)


def _flows(house: float, grid: float) -> PowerFlows:
    return PowerFlows(
        house_load_w=house,
        pv_w=0.0,
        battery_charge_w=0.0,
        battery_discharge_w=0.0,
        grid_import_w=grid,
        grid_export_w=0.0,
    )


def _sample(house: float, grid: float, **kwargs):
    sample = evaluate_balance(_flows(house, grid), **kwargs)
    assert sample is not None
    return sample


# -- unit: regime -------------------------------------------------------------


def test_the_regime_is_registered() -> None:
    assert BALANCE_REGIME_LOAD_TRANSITION in BALANCE_REGIMES


@pytest.mark.parametrize(
    ("delta", "expected"),
    [
        (None, BALANCE_REGIME_STEADY_STATE),
        (0.0, BALANCE_REGIME_STEADY_STATE),
        (BALANCE_LOAD_STEP_W, BALANCE_REGIME_STEADY_STATE),
        (-BALANCE_LOAD_STEP_W, BALANCE_REGIME_STEADY_STATE),
        (BALANCE_LOAD_STEP_W + 1, BALANCE_REGIME_LOAD_TRANSITION),
        (-(BALANCE_LOAD_STEP_W + 1), BALANCE_REGIME_LOAD_TRANSITION),
    ],
)
def test_the_load_step_threshold(delta, expected) -> None:
    sample = _sample(1000, 1000, house_load_delta_w_since_previous=delta)
    assert sample.regime == expected


def test_a_load_step_wins_over_a_coinciding_command_transition() -> None:
    step = BALANCE_LOAD_STEP_W + 50
    assert (
        _sample(
            1000,
            1000,
            seconds_since_dispatch_write=1.0,
            setpoint_delta_kw_since_previous=3.0,
            house_load_delta_w_since_previous=step,
        ).regime
        == BALANCE_REGIME_LOAD_TRANSITION
    )


def test_a_setpoint_write_without_a_load_step_stays_a_command_transition() -> None:
    for delta in (None, 10.0):
        sample = _sample(
            1000,
            1000,
            seconds_since_dispatch_write=1.0,
            setpoint_delta_kw_since_previous=3.0,
            house_load_delta_w_since_previous=delta,
        )
        assert sample.regime == BALANCE_REGIME_COMMAND_TRANSITION


def test_the_sample_dict_carries_the_load_delta() -> None:
    assert _sample(1000, 1000, house_load_delta_w_since_previous=312.46).as_dict()[
        "house_load_delta_w_since_previous"
    ] == pytest.approx(312.5)
    assert _sample(1000, 1000).as_dict()["house_load_delta_w_since_previous"] is None


# -- unit: monitor ------------------------------------------------------------


def _step_failure(**kwargs):
    # Residual -400 W against an allowance of about 80 W: failed, not gross.
    sample = _sample(1000, 600, house_load_delta_w_since_previous=400.0, **kwargs)
    assert not sample.within_tolerance
    assert not sample.gross_fault_suspected
    return sample


def test_a_non_gross_step_failure_leaves_the_counter_alone() -> None:
    monitor = BalanceMonitor()
    steady = _sample(1000, 600)
    monitor.record(steady)
    assert monitor.consecutive_failures == 1

    monitor.record(_step_failure())
    monitor.record(_step_failure())

    assert monitor.consecutive_failures == 1
    assert monitor.worst_consecutive_failures == 1
    assert monitor.load_transition_failures == 2
    assert monitor.failed_by_regime[BALANCE_REGIME_LOAD_TRANSITION] == 2
    assert monitor.failed_samples == 3
    assert monitor.as_dict()["load_transition_failures"] == 2

    monitor.record(_sample(1000, 1000))
    assert monitor.consecutive_failures == 0


def test_a_gross_step_failure_still_counts() -> None:
    monitor = BalanceMonitor()
    gross = _sample(8000, 0, house_load_delta_w_since_previous=7700.0)
    assert gross.gross_fault_suspected
    monitor.record(gross)
    assert monitor.consecutive_failures == 1
    assert monitor.load_transition_failures == 1


def test_a_non_gross_step_failure_does_not_reset_a_run() -> None:
    monitor = BalanceMonitor()
    monitor.record(_sample(1000, 600))
    monitor.record(_sample(1000, 600))
    monitor.record(_step_failure())
    assert monitor.consecutive_failures == 2
    monitor.record(_sample(1000, 600))
    assert monitor.should_warn()


def test_the_allowance_constant_is_unchanged() -> None:
    assert BALANCE_BASE_ALLOWANCE_W == 40.0


# -- call site: the real coordinator._sample_balance --------------------------


def _warnings(logged) -> list[str]:
    texts = [call.args[0] % call.args[1:] for call in logged.call_args_list]
    return [text for text in texts if "energy-balance" in text]


@pytest.fixture
async def coordinator(hass, freezer, mock_config_entry):
    from .test_pv_independence import START

    await hass.config.async_set_time_zone(TEST_TIMEZONE)
    freezer.move_to(START)
    _publish(hass, 300, 305)
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    return mock_config_entry.runtime_data


def _publish(hass, house: float, grid: float) -> None:
    set_sensor(hass, HOUSE_LOAD, house, "W", "power")
    set_sensor(hass, PV_POWER, 0, "W", "power")
    set_sensor(hass, BATTERY_POWER, 0, "W", "power")
    set_sensor(hass, GRID_POWER, grid, "W", "power")


def _run(hass, coordinator, readings) -> list[str]:
    """Feed (house, grid) readings through ``_sample_balance``; return warnings."""
    with patch.object(coordinator_module._LOGGER, "warning") as logged:
        for house, grid in readings:
            _publish(hass, house, grid)
            coordinator._sample_balance()
    return _warnings(logged)


# House load climbs 400 W per sample while the grid meter lags one sample behind:
# every sample shows a -395 W residual that is below the gross threshold.
SKEWED_STEPS = [(700, 305), (1100, 705), (1500, 1105), (1500, 1505)]


@pytest.mark.parametrize("with_setpoint_change", [False, True])
async def test_a_skewed_load_step_emits_no_warning(
    hass, coordinator, with_setpoint_change
) -> None:
    _run(hass, coordinator, [(300, 305)])
    if with_setpoint_change:
        coordinator._setpoint_delta_kw = 3.0
    warnings = _run(hass, coordinator, SKEWED_STEPS)

    assert warnings == []
    assert coordinator.balance.load_transition_failures == 3
    assert coordinator.balance.consecutive_failures == 0


async def test_a_sustained_three_percent_offset_emits_no_warning(
    hass, coordinator
) -> None:
    _run(hass, coordinator, [(2000, 2060)])
    failed_before = coordinator.balance.failed_samples
    warnings = _run(hass, coordinator, [(2000, 2060)] * 12)

    assert warnings == []
    assert coordinator.balance.failed_samples == failed_before == 0


async def test_a_sustained_moderate_imbalance_warns_after_exactly_n_checks(
    hass, coordinator
) -> None:
    n = BALANCE_SUSTAINED_FAILURES
    assert _run(hass, coordinator, [(300, 470)] * (n - 1)) == []
    warnings = _run(hass, coordinator, [(300, 470)])
    assert len(warnings) == 1
    assert "moderate residual" in warnings[0]


async def test_a_sustained_gross_imbalance_warns_after_exactly_n_checks(
    hass, coordinator
) -> None:
    n = BALANCE_SUSTAINED_FAILURES
    _run(hass, coordinator, [(8000, 8000)])
    assert _run(hass, coordinator, [(8000, 0)] * (n - 1)) == []
    warnings = _run(hass, coordinator, [(8000, 0)])
    assert len(warnings) == 1
    assert "sign conventions" in warnings[0]


async def test_a_gross_residual_right_after_a_step_warns_after_n_checks(
    hass, coordinator
) -> None:
    n = BALANCE_SUSTAINED_FAILURES
    # The first failing sample is the load step itself (300 W -> 8000 W).
    assert _run(hass, coordinator, [(300, 305)]) == []
    assert _run(hass, coordinator, [(8000, 0)] * (n - 1)) == []
    assert coordinator.balance.load_transition_failures == 1
    warnings = _run(hass, coordinator, [(8000, 0)])
    assert len(warnings) == 1
    assert "sign conventions" in warnings[0]
    assert coordinator.balance.consecutive_failures == n


async def test_a_load_transition_failure_is_not_persisted(hass, coordinator) -> None:
    _run(hass, coordinator, [(300, 305)])
    before = coordinator.store.balance.to_dict()
    _run(hass, coordinator, [(700, 305)])
    assert coordinator.balance.load_transition_failures == 1
    assert coordinator.store.balance.to_dict() == before
