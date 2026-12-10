"""The read-only weather.get_forecasts boundary."""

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


def _hass(side_effect):
    hass = MagicMock()
    hass.services.async_call = AsyncMock(side_effect=side_effect)
    hass.states.get.return_value = SimpleNamespace(attributes={})
    return hass


async def test_call_arguments():
    hass = _hass(lambda *a, **k: {ENT: {"forecast": _items()}})
    result = await async_fetch_weather(hass, ENT, NOW)
    hass.services.async_call.assert_awaited_once_with(
        "weather",
        "get_forecasts",
        {"type": "hourly", "entity_id": ENT},
        blocking=True,
        return_response=True,
    )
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
