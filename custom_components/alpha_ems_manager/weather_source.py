"""Read-only weather forecast boundary.

Calls the response-only ``weather.get_forecasts`` action, hourly first and daily
as the fallback, and hands the items to the pure parser in
:mod:`ems.forecast.weather`. The domain and the action are literals from
``const``; no function here takes either as an argument. Any failure becomes a
fact on the result, never an exception.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.core import HomeAssistant

from .const import WEATHER_DOMAIN, WEATHER_SERVICE_GET_FORECASTS
from .ems.forecast.weather import WeatherPoint, parse_forecast_items

_LOGGER = logging.getLogger(__name__)

_FORECAST_TYPES = ("hourly", "daily")


@dataclass(frozen=True, slots=True)
class WeatherFetch:
    """What one fetch produced."""

    entity: str
    forecast_type: str | None
    fetched_at: datetime
    points: tuple[WeatherPoint, ...]
    error: str | None


async def _get_forecasts(
    hass: HomeAssistant, entity_id: str, forecast_type: str
) -> Any:
    return await hass.services.async_call(
        WEATHER_DOMAIN,
        WEATHER_SERVICE_GET_FORECASTS,
        {"type": forecast_type, "entity_id": entity_id},
        blocking=True,
        return_response=True,
    )


async def async_fetch_weather(
    hass: HomeAssistant, entity_id: str, now: datetime
) -> WeatherFetch:
    """Fetch the forecast of one weather entity; hourly, else daily."""
    error: str | None = None
    for forecast_type in _FORECAST_TYPES:
        try:
            response = await _get_forecasts(hass, entity_id, forecast_type)
            items = response[entity_id]["forecast"]
            state = hass.states.get(entity_id)
            unit = state.attributes.get("temperature_unit") if state else None
            points = parse_forecast_items(
                items, forecast_type, now, unit if isinstance(unit, str) else "°C"
            )
        except Exception as exc:
            _LOGGER.debug(
                "Weather %s forecast of %s unavailable",
                forecast_type,
                entity_id,
                exc_info=True,
            )
            error = type(exc).__name__
            continue
        if points:
            return WeatherFetch(entity_id, forecast_type, now, points, None)
        error = "NoUsablePoints"
    return WeatherFetch(entity_id, None, now, (), error)
