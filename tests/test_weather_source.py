"""The read-only weather.get_forecasts boundary."""

import asyncio
import inspect
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from custom_components.alpha_ems_manager import weather_source
from custom_components.alpha_ems_manager.weather_source import async_fetch_weather

NOW = datetime(2026, 12, 10, 12, 30, tzinfo=UTC)
ENT = "weather.home"


def _items():
    return [
        {"datetime": "2026-12-10T13:00:00+00:00", "temperature": 5.0},
        {"datetime": "2026-12-10T14:00:00+00:00", "temperature": 6.0},
    ]


def _hass(side_effect, features=3):
    hass = MagicMock()
    hass.services.async_call = AsyncMock(side_effect=side_effect)
    hass.states.get.return_value = SimpleNamespace(
        attributes={"supported_features": features}
    )
    return hass


async def test_call_arguments():
    hass = _hass(lambda *a, **k: {ENT: {"forecast": _items()}})
    result = await async_fetch_weather(hass, ENT, NOW)
    hass.services.async_call.assert_any_await(
        "weather",
        "get_forecasts",
        {"type": "hourly", "entity_id": ENT},
        blocking=True,
        return_response=True,
    )
    assert _requested(hass) == ["hourly", "daily"]
    assert result.forecast_type == "hourly"
    assert len(result.points) == 2
    assert result.error is None


async def test_hourly_empty_falls_back():
    def respond(domain, service, data, **kwargs):
        forecast = [] if data["type"] == "hourly" else _items()
        return {ENT: {"forecast": forecast}}

    hass = _hass(respond)
    result = await async_fetch_weather(hass, ENT, NOW)
    assert result.forecast_type == "daily"
    assert len(result.points) == 2
    assert hass.services.async_call.await_count == 2


async def test_hourly_error_falls_back():
    def respond(domain, service, data, **kwargs):
        if data["type"] == "hourly":
            raise ValueError("no hourly")
        return {ENT: {"forecast": _items()}}

    result = await async_fetch_weather(_hass(respond), ENT, NOW)
    assert result.forecast_type == "daily"


async def test_service_error_returns_error_result():
    result = await async_fetch_weather(_hass(RuntimeError("boom")), ENT, NOW)
    assert result.error == "RuntimeError"
    assert result.points == ()
    assert result.forecast_type is None


async def test_extra_entities_ignored():
    response = {
        "weather.other": {"forecast": [{"datetime": "x", "temperature": 99}]},
        ENT: {"forecast": _items()},
    }
    result = await async_fetch_weather(_hass(lambda *a, **k: response), ENT, NOW)
    assert len(result.points) == 2


async def test_missing_entity_in_response_is_an_error():
    result = await async_fetch_weather(_hass(lambda *a, **k: {}), ENT, NOW)
    assert result.points == ()
    assert result.error == "KeyError"


def test_no_domain_or_action_parameter():
    for _name, fn in inspect.getmembers(weather_source, inspect.isfunction):
        params = set(inspect.signature(fn).parameters)
        assert not params & {"domain", "service", "action"}


def _hang_for(types):
    async def respond(domain, service, data, **kwargs):
        if data["type"] in types:
            await asyncio.Event().wait()
        return {ENT: {"forecast": _items()}}

    return respond


def _requested(hass):
    return [c.args[2]["type"] for c in hass.services.async_call.await_args_list]


async def test_timeout_error_result(monkeypatch):
    monkeypatch.setattr(weather_source, "FETCH_TIMEOUT_S", 0.05)
    result = await async_fetch_weather(_hass(_hang_for({"hourly", "daily"})), ENT, NOW)
    assert result.error == "timeout"
    assert result.points == ()


async def test_timeout_is_shared_across_calls(monkeypatch):
    # Both calls hang: one shared bound ends the whole fetch, not one per call.
    monkeypatch.setattr(weather_source, "FETCH_TIMEOUT_S", 0.2)
    hass = _hass(_hang_for({"hourly", "daily"}))
    loop = asyncio.get_running_loop()
    start = loop.time()
    result = await asyncio.wait_for(async_fetch_weather(hass, ENT, NOW), 5.0)
    assert loop.time() - start < 0.35
    assert result.error == "timeout"
    assert result.points == ()
    assert _requested(hass) == ["hourly"]


async def test_timeout_keeps_hourly_points(monkeypatch):
    monkeypatch.setattr(weather_source, "FETCH_TIMEOUT_S", 0.05)
    hass = _hass(_hang_for({"daily"}))
    result = await async_fetch_weather(hass, ENT, NOW)
    assert _requested(hass) == ["hourly", "daily"]
    assert result.error == "timeout"
    assert result.forecast_type == "hourly"
    assert len(result.points) == 2


async def test_hourly_skipped_without_feature():
    hass = _hass(lambda *a, **k: {ENT: {"forecast": _items()}}, features=1)
    result = await async_fetch_weather(hass, ENT, NOW)
    assert _requested(hass) == ["daily"]
    assert result.error is None
    assert len(result.points) == 2


async def test_daily_skipped_without_feature():
    hass = _hass(lambda *a, **k: {ENT: {"forecast": []}}, features=2)
    result = await async_fetch_weather(hass, ENT, NOW)
    assert _requested(hass) == ["hourly"]
    assert result.error == "NoUsablePoints"


async def test_no_features_no_call():
    hass = _hass(lambda *a, **k: {}, features=0)
    result = await async_fetch_weather(hass, ENT, NOW)
    hass.services.async_call.assert_not_awaited()
    assert result.points == ()
    assert result.error == "no_forecast_features"


async def test_missing_supported_features_attribute():
    hass = _hass(lambda *a, **k: {})
    hass.states.get.return_value = SimpleNamespace(attributes={})
    result = await async_fetch_weather(hass, ENT, NOW)
    hass.services.async_call.assert_not_awaited()
    assert result.error == "no_forecast_features"


async def test_point_count_excludes_past():
    items = [{"datetime": "2026-12-10T00:00:00+00:00", "temperature": 1.0}, *_items()]
    hass = _hass(lambda *a, **k: {ENT: {"forecast": items}})
    result = await async_fetch_weather(hass, ENT, NOW)
    assert len(result.points) == 2


async def test_missing_state():
    hass = _hass(lambda *a, **k: {})
    hass.states.get.return_value = None
    result = await async_fetch_weather(hass, ENT, NOW)
    hass.services.async_call.assert_not_awaited()
    assert result.error == "unavailable"
