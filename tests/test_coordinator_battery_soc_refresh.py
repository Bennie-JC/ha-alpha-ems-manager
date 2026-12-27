"""A real change of the battery SoC entity refreshes the plan (debounced).

Before, only the quarter tick, the watchdog and a few other triggers refreshed
the coordinator, so ``usable_battery_energy`` stayed stale while the SoC moved.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import timedelta
from unittest.mock import AsyncMock, PropertyMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

from .conftest import BATTERY_SOC, set_sensor
from .forecast_helpers import NORMAL, frozen, local
from .test_battery_entities import USABLE_ENERGY, drive

PAST_COOLDOWN = timedelta(
    seconds=coordinator_module._BATTERY_SOC_REFRESH_COOLDOWN_S + 5
)


@contextmanager
def _mock_refresh(coordinator):
    """Swap the debouncer's target (a read-only-deletable property) for a mock."""
    debouncer = coordinator._battery_soc_refresh_debouncer
    original = debouncer.function
    mock = AsyncMock()
    debouncer.function = mock
    try:
        yield mock
    finally:
        debouncer.function = original


async def _fire_past_cooldown(hass: HomeAssistant) -> None:
    async_fire_time_changed(hass, dt_util.utcnow() + PAST_COOLDOWN)
    await hass.async_block_till_done()


def _soc(hass: HomeAssistant, value: object) -> None:
    set_sensor(hass, BATTERY_SOC, value, "%", "battery")


@pytest.mark.usefixtures("setup_integration")
async def test_a_burst_of_soc_changes_gives_one_refresh(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-1: debounced through the dedicated debouncer, one call per burst."""
    coordinator = setup_integration.runtime_data
    with _mock_refresh(coordinator) as refresh:
        for value in (56, 57, 58.5):
            _soc(hass, value)
            await hass.async_block_till_done()
        refresh.assert_not_called()
        await _fire_past_cooldown(hass)
        assert refresh.await_count == 1


@pytest.mark.usefixtures("setup_integration")
@pytest.mark.parametrize("new_state", ["unavailable", "unknown", "55"])
async def test_unreadable_or_unchanged_soc_schedules_nothing(
    hass: HomeAssistant, setup_integration: MockConfigEntry, new_state: str
) -> None:
    """AC-2: unavailable, unknown and an unchanged value do not refresh."""
    coordinator = setup_integration.runtime_data
    with _mock_refresh(coordinator) as refresh:
        _soc(hass, new_state)
        await hass.async_block_till_done()
        await _fire_past_cooldown(hass)
        refresh.assert_not_called()


@pytest.mark.usefixtures("setup_integration")
async def test_a_removed_soc_state_schedules_nothing(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-2: a ``None`` new state (entity removed) does not refresh."""
    coordinator = setup_integration.runtime_data
    with _mock_refresh(coordinator) as refresh:
        hass.states.async_remove(BATTERY_SOC)
        await hass.async_block_till_done()
        await _fire_past_cooldown(hass)
        refresh.assert_not_called()


@pytest.mark.usefixtures("setup_integration")
async def test_no_soc_entity_means_no_watch(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-2: without ``battery_soc_entity`` nothing is subscribed."""
    coordinator = setup_integration.runtime_data
    coordinator.config = coordinator.config.__class__(
        **{
            **{
                n: getattr(coordinator.config, n)
                for n in coordinator.config.__dataclass_fields__
            },
            "battery_soc_entity": None,
        }
    )
    with patch.object(coordinator_module, "async_track_state_change_event") as track:
        coordinator._start_battery_soc_watch()
    track.assert_not_called()


@pytest.mark.usefixtures("setup_integration")
async def test_unload_cancels_watch_and_pending_debounce(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-3: nothing fires after unload, not even a debounce already scheduled."""
    coordinator = setup_integration.runtime_data
    with _mock_refresh(coordinator) as refresh:
        _soc(hass, 60)  # scheduled before the unload
        await hass.async_block_till_done()
        assert await hass.config_entries.async_unload(setup_integration.entry_id)
        await hass.async_block_till_done()
        _soc(hass, 61)  # after the unload
        await hass.async_block_till_done()
        await _fire_past_cooldown(hass)
        refresh.assert_not_called()


@pytest.mark.usefixtures("setup_integration")
async def test_the_usable_energy_sensor_follows_the_soc_without_a_tick(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """AC-4 and AC-5: through the real call site, also after a gated restart."""
    coordinator = setup_integration.runtime_data
    gate = PropertyMock(return_value="closed")
    with patch.object(AlphaEmsCoordinator, "reserve_gate_state", gate):
        await drive(coordinator)
        assert coordinator.battery_plan is None
    # The gate opens with the next refresh; the sensor follows the 55 % plan.
    await drive(coordinator)
    before = hass.states.get(USABLE_ENERGY)
    assert before.attributes["battery_soc_percent"] == 55.0
    assert float(before.state) == 3.23

    _soc(hass, 49.0)
    await hass.async_block_till_done()
    # Fire the debounce while the clock stands where ``drive`` put it, so the
    # refresh sees the same forecast as the 55 % baseline.
    with frozen(local(NORMAL, 12, 5)):
        await _fire_past_cooldown(hass)

    after = hass.states.get(USABLE_ENERGY)
    assert after.attributes["battery_soc_percent"] == 49.0
    assert after.attributes["stored_energy_kwh"] == 4.9
    # 10 kWh pack at 49 % above a 20 % floor: 2.66 kWh AC, 5.31 h at 0.5 kW.
    assert float(after.state) == 2.66
    assert after.attributes["coverage_hours"] == 5.31
