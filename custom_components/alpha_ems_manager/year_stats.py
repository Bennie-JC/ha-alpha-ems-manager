"""Read the year's grid meter statistics from the recorder (HA-facing).

Only plain ``(start_utc, sum)`` tuples leave this module; the pure resolver in
``ems/tariffs/year_totals.py`` does the arithmetic. Any problem (no recorder,
no meter, a failing query) yields empty lists, so the caller falls back to the
ledger counters.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from homeassistant.core import HomeAssistant

from .ems.tariffs.year_totals import StatPoint

_LOGGER = logging.getLogger(__name__)


def _points(rows: Any) -> list[StatPoint]:
    """Map recorder rows to ``(start_utc, sum)``; rows without a sum are skipped."""
    points: list[StatPoint] = []
    for row in rows or ():
        start, total = row.get("start"), row.get("sum")
        if start is None or total is None:
            continue
        if not isinstance(start, datetime):
            start = datetime.fromtimestamp(float(start), UTC)
        points.append((start.astimezone(UTC), float(total)))
    return points


def read_hourly_statistics(
    hass: HomeAssistant,
    ids: set[str],
    start: datetime,
    end: datetime,
    types: set[str],
) -> Any:
    """Blocking hourly recorder read; call it through the recorder executor."""
    # Imported here: the recorder is only needed (and guaranteed) when loaded.
    from homeassistant.components.recorder.statistics import (
        statistics_during_period,
    )

    return statistics_during_period(hass, start, end, ids, "hour", None, types)


def _read(hass: HomeAssistant, ids: set[str], start: datetime, end: datetime) -> Any:
    return read_hourly_statistics(hass, ids, start, end, {"sum"})


async def async_read_year_points(
    hass: HomeAssistant,
    import_entity: str | None,
    export_entity: str | None,
    start_utc: datetime,
    end_utc: datetime,
) -> tuple[list[StatPoint], list[StatPoint]]:
    """Return the hourly sums of the import and export meter, or two empty lists."""
    if not import_entity or not export_entity:
        return [], []
    if "recorder" not in hass.config.components:
        return [], []
    try:
        from homeassistant.components.recorder import get_instance

        rows = await get_instance(hass).async_add_executor_job(
            _read, hass, {import_entity, export_entity}, start_utc, end_utc
        )
        return _points(rows.get(import_entity)), _points(rows.get(export_entity))
    except Exception:
        _LOGGER.debug("Reading the grid meter statistics failed", exc_info=True)
        return [], []
