"""Pure weather types and parser for ``weather.get_forecasts`` items.

The parser turns the ``forecast`` list of a Home Assistant weather forecast
(keys ``datetime``, ``temperature``, ``templow``, ``humidity``,
``cloud_coverage``, ``precipitation``) into a sorted series of
``WeatherPoint``. It never raises on bad input: unusable items are skipped
and unusable optional fields become ``None``. No I/O, no clock access; the
caller passes ``now``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

TEMP_MIN_C = -60.0
TEMP_MAX_C = 60.0
_FAHRENHEIT = "°F"


@dataclass(frozen=True)
class WeatherPoint:
    """One parsed forecast item; ``time`` is timezone-aware UTC."""

    time: datetime
    temperature_c: float
    temperature_low_c: float | None
    humidity_pct: float | None
    cloud_pct: float | None
    precip_mm: float | None


@dataclass(frozen=True)
class QuarterWeather:
    """Weather resampled to one quarter-hour step (any field may be unknown)."""

    time: datetime
    temperature_c: float | None
    humidity_pct: float | None
    cloud_pct: float | None
    precip_mm: float | None


def _number(value: Any) -> float | None:
    """Return a finite float for int/float values only (no bool, no strings)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    result = float(value)
    return result if math.isfinite(result) else None


def _ranged(value: Any, low: float, high: float | None = None) -> float | None:
    number = _number(value)
    if number is None or number < low or (high is not None and number > high):
        return None
    return number


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    try:
        return parsed.astimezone(UTC)
    except (OverflowError, ValueError):
        return None


def _to_celsius(value: float, fahrenheit: bool) -> float:
    return (value - 32.0) * 5.0 / 9.0 if fahrenheit else value


def parse_forecast_items(
    items: Sequence[Mapping[str, Any]],
    forecast_type: str,
    now: datetime,
    temperature_unit: str = "°C",
) -> tuple[WeatherPoint, ...]:
    """Parse forecast items into a time-sorted tuple of ``WeatherPoint``.

    ``forecast_type`` is ``"hourly"`` or ``"daily"`` (case and surrounding
    whitespace ignored); anything else returns an empty tuple. Items need a
    timezone-aware ISO ``datetime`` and a finite numeric ``temperature``
    within -60..60 degrees Celsius, else they are skipped. Past items are
    dropped: hourly keeps ``time >= now`` floored to the hour, daily keeps
    ``time + 24 h > now``. Duplicate times keep the last item.
    """
    kind = forecast_type.strip().lower() if isinstance(forecast_type, str) else ""
    if kind not in ("hourly", "daily") or now.tzinfo is None:
        return ()
    now_utc = now.astimezone(UTC)
    hour_floor = now_utc.replace(minute=0, second=0, microsecond=0)
    fahrenheit = (
        isinstance(temperature_unit, str) and temperature_unit.strip() == _FAHRENHEIT
    )

    by_time: dict[datetime, WeatherPoint] = {}
    for item in items:
        if not isinstance(item, Mapping):
            continue
        when = _parse_time(item.get("datetime"))
        temperature = _number(item.get("temperature"))
        if when is None or temperature is None:
            continue
        if kind == "hourly":
            if when < hour_floor:
                continue
        elif when + timedelta(hours=24) <= now_utc:
            continue
        temperature = _to_celsius(temperature, fahrenheit)
        if not TEMP_MIN_C <= temperature <= TEMP_MAX_C:
            continue
        low = _number(item.get("templow"))
        by_time[when] = WeatherPoint(
            time=when,
            temperature_c=temperature,
            temperature_low_c=None if low is None else _to_celsius(low, fahrenheit),
            humidity_pct=_ranged(item.get("humidity"), 0.0, 100.0),
            cloud_pct=_ranged(item.get("cloud_coverage"), 0.0, 100.0),
            precip_mm=_ranged(item.get("precipitation"), 0.0),
        )
    return tuple(by_time[key] for key in sorted(by_time))
