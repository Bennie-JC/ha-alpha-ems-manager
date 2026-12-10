"""Read-only weather forecast boundary.

Calls the response-only ``weather.get_forecasts`` action, hourly first and daily
as the fallback, and hands the items to the pure parser in
:mod:`ems.forecast.weather`. The domain and the action are literals from
``const``; no function here takes either as an argument. Any failure becomes a
fact on the result, never an exception.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.core import HomeAssistant

from .const import WEATHER_DOMAIN, WEATHER_SERVICE_GET_FORECASTS
from .ems.forecast.weather import WeatherPoint, parse_forecast_items

_LOGGER = logging.getLogger(__name__)

FETCH_TIMEOUT_S: float = 20.0

# WeatherEntityFeature.FORECAST_DAILY = 1, FORECAST_HOURLY = 2; hourly first.
_FORECAST_FEATURES = (("hourly", 2), ("daily", 1))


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
    """Fetch the forecast of one weather entity: every advertised series.

    Hourly is requested first, then daily. The result carries the hourly points
    when there are any, else the daily ones (``forecast_type`` names the series).

    Series the entity does not advertise (``supported_features``) are skipped;
    skipping one is not an error, skipping both gives ``no_forecast_features``
    without a service call. One ``FETCH_TIMEOUT_S`` bounds all calls together.
    On expiry the result has ``error="timeout"`` and keeps the points already
    collected, so a caller must read ``points`` even when ``error`` is set.
    """
    state = hass.states.get(entity_id)
    if state is None:
        return WeatherFetch(entity_id, None, now, (), "unavailable")
    features = state.attributes.get("supported_features", 0)
    features = features if isinstance(features, int) else 0
    types = [t for t, bit in _FORECAST_FEATURES if features & bit]
    if not types:
        return WeatherFetch(entity_id, None, now, (), "no_forecast_features")

    error: str | None = None
    collected: tuple[WeatherPoint, ...] = ()
    collected_type: str | None = None
    try:
        async with asyncio.timeout(FETCH_TIMEOUT_S):
            for forecast_type in types:
                try:
                    response = await _get_forecasts(hass, entity_id, forecast_type)
                    items = response[entity_id]["forecast"]
                    unit = state.attributes.get("temperature_unit")
                    points = parse_forecast_items(
                        items,
                        forecast_type,
                        now,
                        unit if isinstance(unit, str) else "°C",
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
                if not points:
                    error = error or "NoUsablePoints"
                    continue
                if not collected:
                    collected, collected_type = points, forecast_type
    except TimeoutError:
        return WeatherFetch(entity_id, collected_type, now, collected, "timeout")
    return WeatherFetch(
        entity_id, collected_type, now, collected, None if collected else error
    )
