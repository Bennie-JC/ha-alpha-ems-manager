"""Pure merge of hourly and daily quarter-hour weather into one series.

Hourly data is used while it lasts, then it is cross-faded linearly into the
daily profile over the last ``CROSSFADE_QUARTERS`` quarters of the leading
hourly run, and the daily profile takes over after it. Quarters without any
source stay ``None`` (never zero-filled). No I/O, no clock access.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from .weather import QuarterWeather

CROSSFADE_QUARTERS = 24  # 6 h; a heuristic blend length


@dataclass(frozen=True)
class MergedQuarter:
    """One merged quarter; ``source`` is hourly, blend, daily or none."""

    time: datetime
    temperature_c: float | None
    humidity_pct: float | None
    cloud_pct: float | None
    source: str
    lead_h: float


def merge_weather(
    hourly: Sequence[QuarterWeather],
    daily: Sequence[QuarterWeather],
    now: datetime,
    crossfade_quarters: int = CROSSFADE_QUARTERS,
) -> tuple[MergedQuarter, ...]:
    """Merge two equally long quarter series (same start and steps)."""
    if len(hourly) != len(daily):
        raise ValueError("hourly and daily must have the same length")
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")

    last = -1  # last index of the leading run with a hourly temperature
    for index, item in enumerate(hourly):
        if item.temperature_c is None:
            break
        last = index
    blend_len = max(0, min(crossfade_quarters, last))
    blend_start = last - blend_len

    merged: list[MergedQuarter] = []
    for index, day in enumerate(daily):
        lead_h = max(0.0, (day.time - now).total_seconds() / 3600)
        humidity: float | None = None
        cloud: float | None = None
        if index <= last:
            hour = hourly[index]
            humidity, cloud = hour.humidity_pct, hour.cloud_pct
            temperature = hour.temperature_c
            source = "hourly"
            if index > blend_start and day.temperature_c is not None:
                weight = (last - index) / blend_len
                temperature = weight * hour.temperature_c + (1 - weight) * (
                    day.temperature_c
                )
                source = "blend"
        elif day.temperature_c is not None:
            temperature, source = day.temperature_c, "daily"
        else:
            temperature, source = None, "none"
        merged.append(
            MergedQuarter(day.time, temperature, humidity, cloud, source, lead_h)
        )
    return tuple(merged)
