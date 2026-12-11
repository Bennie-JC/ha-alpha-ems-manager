"""The scheduled weather refresh: startup, interval and debounced state change."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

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
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems.forecast.weather import WeatherPoint
from custom_components.alpha_ems_manager.ems.forecast.weather_fallback import (
    StoredForecast,
)
from custom_components.alpha_ems_manager.ems_bridge import MAX_STEPS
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


def _hourly_points(count=6):
    base = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    return tuple(
        WeatherPoint(
            time=base + timedelta(hours=i),
            temperature_c=10.0 + i,
            temperature_low_c=None,
            humidity_pct=None,
            cloud_pct=None,
            precip_mm=None,
        )
        for i in range(-1, count)
    )


def _persist_rig(hass, learned=None):
    coord = _rig(hass, {CONF_WEATHER_ENTITY: ENT})
    coord.ems_learned = learned or LearnedState(weather={"obs": {"keep": 1}})
    coord.ems_store = MagicMock()
    return coord


def _hourly_fetcher(points=None):
    pts = points if points is not None else _hourly_points()
    mock = AsyncMock(
        side_effect=lambda hass, entity, now: WeatherFetch(
            entity, "hourly", dt_util.utcnow(), pts, None
        )
    )
    return patch.object(weather_refresh, "async_fetch_weather", mock), mock


async def test_refresh_persists_last_forecast(hass: HomeAssistant):
    coord = _persist_rig(hass)
    patcher, _ = _hourly_fetcher()
    with (
        patch.object(
            weather_refresh, "persist_learned", wraps=weather_refresh.persist_learned
        ) as persist,
        patcher,
    ):
        await async_refresh_weather(coord)
    persist.assert_called_once_with(coord)
    coord.ems_store.async_save.assert_called_once_with(coord.ems_learned)
    stored = StoredForecast.from_dict(coord.ems_learned.weather["last_forecast"])
    assert stored is not None
    assert len(stored.temperature_c) == MAX_STEPS
    assert stored.temperature_c[0] is not None


async def test_failed_refresh_keeps_stored(hass: HomeAssistant):
    coord = _persist_rig(hass)
    patcher, mock = _hourly_fetcher()
    with patcher:
        await async_refresh_weather(coord)
    before = coord.ems_learned
    coord.ems_store.reset_mock()
    mock.side_effect = lambda h, e, n: _fetch(e, points=(), error="timeout")
    with patcher:
        await async_refresh_weather(coord)
    mock.side_effect = RuntimeError("boom")
    with patcher:
        await async_refresh_weather(coord)
    assert coord.ems_learned is before
    coord.ems_store.async_save.assert_not_called()


async def test_identical_forecast_not_saved(hass: HomeAssistant):
    coord = _persist_rig(hass)
    patcher, _ = _hourly_fetcher()
    with patcher:
        await async_refresh_weather(coord)
        first = coord.ems_learned
        coord.ems_store.reset_mock()
        await async_refresh_weather(coord)
    assert coord.ems_learned is first
    coord.ems_store.async_save.assert_not_called()


async def test_other_weather_keys_preserved(hass: HomeAssistant):
    coord = _persist_rig(hass)
    patcher, _ = _hourly_fetcher()
    with patcher:
        await async_refresh_weather(coord)
    assert coord.ems_learned.weather["obs"] == {"keep": 1}
    assert "last_forecast" in coord.ems_learned.weather


async def test_refresh_pushes_raw_issue(hass: HomeAssistant):
    coord = _persist_rig(hass)
    patcher, _ = _hourly_fetcher()
    with (
        patch.object(
            weather_refresh, "persist_learned", wraps=weather_refresh.persist_learned
        ) as persist,
        patcher,
    ):
        await async_refresh_weather(coord)
    persist.assert_called_once_with(coord)
    coord.ems_store.async_save.assert_called_once_with(coord.ems_learned)
    issues = coord.ems_learned.weather["issues"]
    assert len(issues) == 1
    stored = coord.ems_learned.weather["last_forecast"]
    assert issues[0]["issued_at"] == stored["issued_at"]
    assert issues[0]["start"] == stored["start"]
    assert issues[0]["step_minutes"] == 15
    assert 0 < len(issues[0]["t_c"]) <= 400
    assert issues[0]["t_c"][0] == stored["temperature_c"][0]


async def test_identical_forecast_pushes_no_second_issue(hass: HomeAssistant):
    coord = _persist_rig(hass)
    patcher, _ = _hourly_fetcher()
    with patcher:
        await async_refresh_weather(coord)
        await async_refresh_weather(coord)
    assert len(coord.ems_learned.weather["issues"]) == 1
