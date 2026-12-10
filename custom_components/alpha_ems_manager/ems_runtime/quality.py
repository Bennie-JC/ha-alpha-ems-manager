"""Forecast quality per closed local day, stored for the insight diagnostics."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any

from ..ems.forecast.types import STEP_MINUTES, ForecastSeries, History
from ..ems.insight.quality import quality_report
from ..ems_history import history_from_days
from ..storage import DayRecord, interval_start_utc

_LOGGER = logging.getLogger(__name__)


def series_from_issued(issued: dict[datetime, float]) -> list[ForecastSeries]:
    """One one-quarter series per issued value (lead 0, degenerate bands)."""
    return [
        ForecastSeries(
            issued_at=start,
            start=start,
            step_minutes=STEP_MINUTES,
            p10=(value,),
            p50=(value,),
            p90=(value,),
        )
        for start, value in sorted(issued.items())
    ]


def pv_history(record: DayRecord, tz: Any) -> History:
    """Finalised PV quarters of one day as ``(aware start, kWh)``."""
    samples: History = []
    for index in range(record.interval_count):
        value = record.pv_at(index)
        if value is not None:
            samples.append((interval_start_utc(record.day, index, tz), value))
    samples.sort(key=lambda sample: sample[0])
    return samples


def _store(
    coord: Any,
    key: str,
    issued: dict[datetime, float] | None,
    actuals: History,
) -> None:
    if not issued or not actuals:
        return
    coord.insight_reports[key] = quality_report(series_from_issued(issued), actuals)


def on_ingest(coord: Any, newest_day: date, tz: Any) -> date | None:
    """Detect a local day close from the newest finalised day; never raises.

    Returns the day that just closed, else ``None``.
    """
    previous = coord._insight_day
    if previous is None or newest_day > previous:
        coord._insight_day = newest_day
    if previous is None or newest_day <= previous:
        return None
    try:
        record = coord.store.days.get(previous)
        if record is None:
            return previous
        load = history_from_days([record], previous + timedelta(days=1), tz)
        _store(coord, "quality", getattr(coord, "_ems_issued_load", None), load)
        # Only when the PV issued buffer exists; never guessed.
        _store(
            coord,
            "quality_pv",
            getattr(coord, "_ems_issued_pv", None),
            pv_history(record, tz),
        )
    except Exception as err:
        _LOGGER.warning(
            "Forecast quality report for %s failed (%s: %s)",
            previous,
            type(err).__name__,
            err,
        )
    return previous
