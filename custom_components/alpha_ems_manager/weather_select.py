"""Inputs of ``select_weather`` from the runtime weather state (reads only)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from homeassistant.util import dt as dt_util

from .ems.forecast.weather import QuarterWeather
from .ems.forecast.weather_daily import daily_to_quarters
from .ems.forecast.weather_fallback import (
    SourceForecast,
    StoredForecast,
    build_seasonal_profile,
)
from .ems.forecast.weather_hourly import hourly_to_quarters
from .ems.forecast.weather_merge import MergedQuarter, merge_weather
from .ems.forecast.weather_obs import ObsBuffer
from .ems_bridge import MAX_STEPS
from .quarter import floor_to_quarter_utc
from .weather_source import WeatherFetch


def merged_quarters(
    fetch: WeatherFetch, start: datetime, now: datetime
) -> tuple[MergedQuarter, ...]:
    """One fetch as a merged quarter series of ``MAX_STEPS`` from ``start``."""
    empty = hourly_to_quarters((), start, MAX_STEPS)
    if fetch.forecast_type == "hourly":
        hourly = hourly_to_quarters(fetch.points, start, MAX_STEPS)
        daily: tuple[QuarterWeather, ...] = empty
    else:
        hourly = empty
        daily = daily_to_quarters(
            fetch.points, start, MAX_STEPS, dt_util.get_default_time_zone()
        )
    return merge_weather(hourly, daily, now)


def select_inputs(coord: Any, weather: Any, now: datetime) -> dict[str, Any]:
    """The ``select_weather`` arguments from the in-memory fetches and learned state.

    Reads only: ``weather.primary`` and ``weather.secondary`` become source
    forecasts, ``last_forecast`` is the stored one and the seasonal profile
    comes from the recorded outdoor samples.
    """
    start = floor_to_quarter_utc(now, UTC)
    sources: dict[str, SourceForecast | None] = {}
    for slot in ("primary", "secondary"):
        fetch = getattr(weather, slot, None)
        sources[slot] = (
            SourceForecast(
                slot,
                fetch.fetched_at,
                fetch.forecast_type == "hourly",
                merged_quarters(fetch, start, now),
            )
            if fetch is not None and fetch.points
            else None
        )
    learned = coord.ems_learned.weather
    tz = dt_util.get_default_time_zone()
    return {
        **sources,
        "stored": StoredForecast.from_dict(learned.get("last_forecast")),
        "profile": build_seasonal_profile(
            ObsBuffer.from_state(learned.get("obs")).hourly(), tz
        ),
        "tz": tz,
    }
