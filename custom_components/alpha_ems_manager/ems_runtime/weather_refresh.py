"""Scheduled weather refresh: startup, every 30 minutes, and on a state change.

Results stay in memory on ``coord.weather``; the last good quarter series is
also stored under ``weather["last_forecast"]`` of the learned state. No
forecast subscription is used. Every fetch goes through ``async_fetch_weather``,
which never raises, and ``async_refresh_weather`` never raises either.
"""

from __future__ import annotations

import dataclasses
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.util import dt as dt_util

from ..const import CONF_WEATHER_ENTITY, CONF_WEATHER_FALLBACK_ENTITY
from ..ems.forecast.weather import QuarterWeather
from ..ems.forecast.weather_daily import daily_to_quarters
from ..ems.forecast.weather_errors import push_issue
from ..ems.forecast.weather_fallback import StoredForecast, WeatherStatus
from ..ems.forecast.weather_hourly import hourly_to_quarters
from ..ems.forecast.weather_merge import merge_weather
from ..ems_bridge import MAX_STEPS, entry_options
from ..quarter import floor_to_quarter_utc
from ..weather_source import WeatherFetch, async_fetch_weather
from .learned import persist_learned

_LOGGER = logging.getLogger(__name__)

REFRESH_INTERVAL = timedelta(minutes=30)
DEBOUNCE_S = 60.0


@dataclass
class WeatherState:
    """The latest fetch per configured entity, and the chain status."""

    primary: WeatherFetch | None = None
    secondary: WeatherFetch | None = None
    #: Written by the issue that wires the weather into the LP.
    status: WeatherStatus | None = None


def _configured(coord: Any) -> tuple[str | None, str | None]:
    options = entry_options(coord)
    primary = options.get(CONF_WEATHER_ENTITY) or None
    secondary = options.get(CONF_WEATHER_FALLBACK_ENTITY) or None
    return primary, secondary


async def async_refresh_weather(coord: Any) -> None:
    """Fetch each configured entity and store the results; never raises.

    A fetch that returns no points keeps the earlier result in place.
    """
    try:
        primary, secondary = _configured(coord)
        now = dt_util.utcnow()
        fresh = False
        for slot, entity in (("primary", primary), ("secondary", secondary)):
            if not entity:
                continue
            fetch = await async_fetch_weather(coord.hass, entity, now)
            if fetch.points or getattr(coord.weather, slot) is None:
                setattr(coord.weather, slot, fetch)
            fresh = fresh or bool(fetch.points)
        if fresh:  # a failed refresh leaves the stored forecast untouched
            _persist_last_forecast(coord, now)
    except Exception:
        _LOGGER.debug("Weather refresh failed", exc_info=True)


def _persist_last_forecast(coord: Any, now: datetime) -> None:
    """Store the quarter series of the best usable fetch; skip an unchanged one."""
    fetch = next(
        (
            f
            for f in (coord.weather.primary, coord.weather.secondary)
            if f is not None and f.points
        ),
        None,
    )
    if fetch is None:
        return
    start = floor_to_quarter_utc(now, UTC)
    empty = hourly_to_quarters((), start, MAX_STEPS)
    if fetch.forecast_type == "hourly":
        hourly = hourly_to_quarters(fetch.points, start, MAX_STEPS)
        daily: tuple[QuarterWeather, ...] = empty
    else:
        hourly = empty
        daily = daily_to_quarters(
            fetch.points, start, MAX_STEPS, dt_util.get_default_time_zone()
        )
    merged = merge_weather(hourly, daily, now)
    temperatures = tuple(q.temperature_c for q in merged)
    if all(t is None for t in temperatures):
        return
    stored = StoredForecast(fetch.fetched_at, start, temperatures).to_dict()
    weather = coord.ems_learned.weather
    previous = weather.get("last_forecast")
    # ``issued_at`` moves with every fetch; only the series decides a change.
    if isinstance(previous, dict) and all(
        previous.get(key) == stored[key] for key in ("start", "temperature_c")
    ):
        return
    # Raw series up to the first gap, so a stored point keeps its quarter.
    raw: list[float] = []
    for temperature in temperatures:
        if temperature is None:
            break
        raw.append(temperature)
    issue = {
        "issued_at": stored["issued_at"],
        "start": stored["start"],
        "step_minutes": 15,
        "t_c": raw,
    }
    coord.ems_learned = dataclasses.replace(
        coord.ems_learned,
        weather=push_issue({**weather, "last_forecast": stored}, issue),
    )
    persist_learned(coord)


def start_weather_refresh(coord: Any) -> None:
    """Register the 30-minute interval, the debounced listener and the startup run.

    Everything unsubscribes through ``coord.entry.async_on_unload``. With no
    weather entity configured nothing is registered.
    """
    hass: HomeAssistant = coord.hass
    entities = [e for e in dict.fromkeys(_configured(coord)) if e]
    if not entities:
        return

    pending: CALLBACK_TYPE | None = None

    async def _refresh(_now: datetime | None = None) -> None:
        await async_refresh_weather(coord)

    async def _debounced(_now: datetime) -> None:
        nonlocal pending
        pending = None
        await async_refresh_weather(coord)

    @callback
    def _on_change(_event: Event) -> None:
        nonlocal pending
        if pending is not None:
            pending()
        pending = async_call_later(hass, DEBOUNCE_S, _debounced)

    @callback
    def _cancel_pending() -> None:
        nonlocal pending
        if pending is not None:
            pending()
            pending = None

    async def _startup(_hass: HomeAssistant) -> None:
        await async_refresh_weather(coord)

    coord.entry.async_on_unload(
        async_track_time_interval(hass, _refresh, REFRESH_INTERVAL)
    )
    coord.entry.async_on_unload(
        async_track_state_change_event(hass, entities, _on_change)
    )
    coord.entry.async_on_unload(_cancel_pending)
    coord.entry.async_on_unload(async_at_started(hass, _startup))
