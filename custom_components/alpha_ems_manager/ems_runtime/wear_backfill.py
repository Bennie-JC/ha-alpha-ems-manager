"""One-time seeding of the wear exposure history from measured battery counters.

Reads the hourly ``sum`` statistics of the battery charge and discharge energy
counters from the recorder (read only) and seeds ``WearExposureState`` with
measured days. Runs once: the marker lives inside the stored document.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from homeassistant.util import dt as dt_util

from ..const import (
    CONF_BATTERY_CHARGE_ENERGY_ENTITY,
    CONF_BATTERY_DISCHARGE_ENERGY_ENTITY,
)
from ..ems.insight.wear_exposure import backfill_days
from ..ems_runner import ev_options
from ..year_stats import _points, read_hourly_statistics

_LOGGER = logging.getLogger(__name__)

BACKFILL_DAYS = 128
_HOUR = timedelta(hours=1)
_UNIT_FACTORS = {"kwh": 1.0, "wh": 0.001}


def _factor(hass: Any, entity: str) -> float | None:
    state = hass.states.get(entity)
    unit = (getattr(state, "attributes", None) or {}).get("unit_of_measurement")
    factor = _UNIT_FACTORS.get(str(unit).strip().lower()) if unit else None
    if factor is None:
        _LOGGER.warning("Wear backfill skips a counter: unsupported unit %r", unit)
    return factor


def _hourly_deltas(rows: Any, factor: float) -> dict[datetime, float]:
    """kWh per hour from consecutive hourly sums; a reset counts as 0."""
    out: dict[datetime, float] = {}
    previous: tuple[datetime, float] | None = None
    for start, total in sorted(_points(rows)):
        if previous is not None and start - previous[0] == _HOUR:
            out[start] = max(0.0, (total - previous[1]) * factor)
        previous = (start, total)
    return out


def daily_throughput(
    series: list[dict[datetime, float]], today: Any
) -> dict[str, tuple[float, int]]:
    """Per local day: throughput kWh and hours where every counter had data."""
    hours = set.intersection(*(set(s) for s in series)) if series else set()
    days: dict[str, tuple[float, int]] = {}
    for start in sorted(hours):
        local = dt_util.as_local(start).date()
        if local >= today:
            continue  # today is still being recorded live
        kwh, count = days.get(local.isoformat(), (0.0, 0))
        days[local.isoformat()] = (kwh + sum(s[start] for s in series), count + 1)
    return days


async def async_backfill_wear_exposure(coord: Any, now: datetime | None = None) -> None:
    """Seed measured days once; never raises (except cancellation)."""
    try:
        state = getattr(coord, "wear_exposure", None)
        if state is None or state.backfill_marker is not None:
            return
        options = ev_options(coord)
        entities = [
            e
            for e in (
                options.get(CONF_BATTERY_CHARGE_ENERGY_ENTITY),
                options.get(CONF_BATTERY_DISCHARGE_ENERGY_ENTITY),
            )
            if e
        ]
        if not entities:
            return
        factors = {e: _factor(coord.hass, e) for e in entities}
        usable = [e for e in entities if factors[e] is not None]
        if not usable:
            return
        from homeassistant.components.recorder import get_instance

        end = now or datetime.now(UTC)
        today = dt_util.as_local(end).date()
        start = dt_util.as_utc(
            dt_util.start_of_local_day(today - timedelta(days=BACKFILL_DAYS + 1))
        )
        rows = await get_instance(coord.hass).async_add_executor_job(
            read_hourly_statistics, coord.hass, set(usable), start, end, {"sum"}
        )
        if state.backfill_marker is not None:
            return
        series = [
            _hourly_deltas((rows or {}).get(e), factors[e])  # type: ignore[arg-type]
            for e in usable
        ]
        daily = daily_throughput(series, today)
        if not daily:
            return
        capacity = getattr(getattr(coord, "config", None), "battery_capacity_kwh", None)
        backfill_days(state, daily, capacity)
        store = getattr(coord, "runtime_store", None)
        if store is not None:
            store.set_section("wear_exposure", state.to_dict())
    except asyncio.CancelledError:
        raise
    except Exception as err:
        _LOGGER.warning("EMS wear backfill skipped (%s: %s)", type(err).__name__, err)
