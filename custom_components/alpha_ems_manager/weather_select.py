"""Inputs of ``select_weather`` from the runtime weather state (reads only)."""

from __future__ import annotations

from collections.abc import Mapping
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
from .ems.forecast.weather_sigma import sigma_table_from_learned
from .ems_bridge import MAX_STEPS
from .quarter import floor_to_quarter_utc
from .weather_source import WeatherFetch


def merged_quarters(
    fetch: WeatherFetch,
    start: datetime,
    now: datetime,
    bias_table: Mapping | None = None,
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
    return merge_weather(hourly, daily, now, bias_table=bias_table)


def select_inputs(coord: Any, weather: Any, now: datetime) -> dict[str, Any]:
    """The ``select_weather`` arguments from the in-memory fetches and learned state.

    Reads only: ``weather.primary`` and ``weather.secondary`` become source
    forecasts, ``last_forecast`` is the stored one and the seasonal profile
    comes from the recorded outdoor samples.
    """
    start = floor_to_quarter_utc(now, UTC)
    learned = coord.ems_learned.weather
    # The stored forecast stays raw (see weather_refresh); only the selection
    # input is bias-corrected.
    bias_table = learned.get("error_table")
    sources: dict[str, SourceForecast | None] = {}
    for slot in ("primary", "secondary"):
        fetch = getattr(weather, slot, None)
        sources[slot] = (
            SourceForecast(
                slot,
                fetch.fetched_at,
                fetch.forecast_type == "hourly",
                merged_quarters(fetch, start, now, bias_table),
            )
            if fetch is not None and fetch.points
            else None
        )
    tz = dt_util.get_default_time_zone()
    return {
        **sources,
        "stored": StoredForecast.from_dict(learned.get("last_forecast")),
        "profile": build_seasonal_profile(
            ObsBuffer.from_state(learned.get("obs")).hourly(), tz
        ),
        "tz": tz,
    }


def learned_sigma_table(coord: Any) -> tuple[tuple[float, float], ...] | None:
    """The learned sigma table for the band builders, converted once.

    ``None`` without learned state or weather data, so the default sigma
    table stays in force. Pass it as ``table=`` to ``temperature_series`` and
    as ``sigma_table=`` to ``weather_load_series``.
    """
    weather = getattr(getattr(coord, "ems_learned", None), "weather", None)
    if not isinstance(weather, dict):
        return None
    return sigma_table_from_learned(weather.get("error_table"))
