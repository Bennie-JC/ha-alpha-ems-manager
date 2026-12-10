"""Scheduled weather refresh: startup, every 30 minutes, and on a state change.

Results stay in memory on ``coord.weather``; nothing is persisted and no
forecast subscription is used. Every fetch goes through ``async_fetch_weather``,
which never raises, and ``async_refresh_weather`` never raises either.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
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
from ..ems.forecast.weather_fallback import WeatherStatus
from ..ems_bridge import entry_options
from ..weather_source import WeatherFetch, async_fetch_weather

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
        for slot, entity in (("primary", primary), ("secondary", secondary)):
            if not entity:
                continue
            fetch = await async_fetch_weather(coord.hass, entity, now)
            if fetch.points or getattr(coord.weather, slot) is None:
                setattr(coord.weather, slot, fetch)
    except Exception:
        _LOGGER.debug("Weather refresh failed", exc_info=True)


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
