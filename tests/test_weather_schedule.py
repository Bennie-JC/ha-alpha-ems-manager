"""The scheduled weather refresh: startup, interval and debounced state change."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.alpha_ems_manager.const import (
    CONF_WEATHER_ENTITY,
    CONF_WEATHER_FALLBACK_ENTITY,
)
from custom_components.alpha_ems_manager.ems_runtime import weather_refresh
from custom_components.alpha_ems_manager.ems_runtime.weather_refresh import (
    WeatherState,
    async_refresh_weather,
    start_weather_refresh,
)
from custom_components.alpha_ems_manager.weather_source import WeatherFetch

ENT = "weather.test_a"
ENT2 = "weather.test_b"


def _fetch(entity, points=(1,), error=None):
    return WeatherFetch(entity, "hourly", dt_util.utcnow(), tuple(points), error)


def _rig(hass, options):
    entry = MockConfigEntry(domain="alpha_ems_manager", data={}, options=options)
    entry.add_to_hass(hass)
    return SimpleNamespace(hass=hass, entry=entry, weather=WeatherState())


async def _advance(hass, delta):
    async_fire_time_changed(hass, dt_util.utcnow() + delta)
    await hass.async_block_till_done()


@pytest.fixture
def fetcher():
    mock = AsyncMock(side_effect=lambda hass, entity, now: _fetch(entity))
    with patch.object(weather_refresh, "async_fetch_weather", mock):
        yield mock


async def test_interval_refresh(hass: HomeAssistant, fetcher):
    hass.set_state(CoreState.running)
    coord = _rig(hass, {CONF_WEATHER_ENTITY: ENT})
    start_weather_refresh(coord)
    await hass.async_block_till_done()
    assert fetcher.await_count == 1
    start = dt_util.utcnow()
    for minutes in (30, 60):
        async_fire_time_changed(hass, start + timedelta(minutes=minutes))
        await hass.async_block_till_done()
    assert fetcher.await_count == 3
    assert coord.weather.primary.entity == ENT
    assert coord.weather.secondary is None


async def test_startup_refresh_after_started(hass: HomeAssistant, fetcher):
    hass.set_state(CoreState.not_running)
    coord = _rig(hass, {CONF_WEATHER_ENTITY: ENT})
    start_weather_refresh(coord)
    await hass.async_block_till_done()
    assert fetcher.await_count == 0
    hass.set_state(CoreState.running)
    hass.bus.async_fire("homeassistant_started")
    await hass.async_block_till_done()
    assert fetcher.await_count == 1
    hass.bus.async_fire("homeassistant_started")
    await hass.async_block_till_done()
    assert fetcher.await_count == 1


async def test_state_change_debounced(hass: HomeAssistant, fetcher):
    hass.set_state(CoreState.running)
    coord = _rig(hass, {CONF_WEATHER_ENTITY: ENT, CONF_WEATHER_FALLBACK_ENTITY: ENT2})
    start_weather_refresh(coord)
    await hass.async_block_till_done()
    fetcher.reset_mock()
    for value in ("sunny", "cloudy", "rainy"):
        hass.states.async_set(ENT, value)
        await hass.async_block_till_done()
    await _advance(hass, timedelta(seconds=59))
    assert fetcher.await_count == 0
    await _advance(hass, timedelta(seconds=61))
    assert fetcher.await_count == 2  # one refresh = primary + secondary
    assert [c.args[1] for c in fetcher.await_args_list] == [ENT, ENT2]


async def test_unload_cleans_listeners(hass: HomeAssistant, fetcher):
    hass.set_state(CoreState.running)
    coord = _rig(hass, {CONF_WEATHER_ENTITY: ENT})
    start_weather_refresh(coord)
    await hass.async_block_till_done()
    hass.states.async_set(ENT, "sunny")
    await hass.async_block_till_done()
    fetcher.reset_mock()
    await coord.entry._async_process_on_unload(hass)
    hass.states.async_set(ENT, "rainy")
    await hass.async_block_till_done()
    await _advance(hass, timedelta(minutes=31))
    assert fetcher.await_count == 0


async def test_no_entity_no_timer(hass: HomeAssistant, fetcher):
    hass.set_state(CoreState.running)
    coord = _rig(hass, {})
    with (
        patch.object(weather_refresh, "async_track_time_interval") as interval,
        patch.object(weather_refresh, "async_track_state_change_event") as listen,
        patch.object(weather_refresh, "async_at_started") as started,
    ):
        start_weather_refresh(coord)
    interval.assert_not_called()
    listen.assert_not_called()
    started.assert_not_called()
    assert fetcher.await_count == 0


async def test_failed_refresh_keeps_previous(hass: HomeAssistant, fetcher):
    coord = _rig(hass, {CONF_WEATHER_ENTITY: ENT})
    await async_refresh_weather(coord)
    good = coord.weather.primary
    assert good.points
    fetcher.side_effect = lambda h, e, n: _fetch(e, points=(), error="timeout")
    await async_refresh_weather(coord)
    assert coord.weather.primary is good
    fetcher.side_effect = RuntimeError("boom")
    await async_refresh_weather(coord)  # must not raise
    assert coord.weather.primary is good
