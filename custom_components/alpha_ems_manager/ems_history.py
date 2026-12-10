"""Pure helpers that feed realised load into the EMS-NG load learner.

No Home Assistant import: everything here takes plain values so it can be
tested without a running instance.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import replace
from datetime import date, datetime
from typing import Any

from .ems.forecast.load import BiasCorrectedLoadForecaster
from .ems.forecast.types import ForecastSeries, History
from .storage import DayRecord, interval_start_utc

#: Today plus tomorrow at the widest (a fall-back day has 100 quarters).
ISSUED_CAP = 192


def history_from_days(days: Iterable[DayRecord], before_day: date, tz: Any) -> History:
    """Return ``(aware start, baseline kWh)`` samples of finalised days.

    The baseline is the measured household energy with the flexible (EV) load
    removed. Days from ``before_day`` onwards are excluded and ``None`` values
    are skipped, never zero-filled. Sorted ascending by timestamp.
    """
    samples: list[tuple[datetime, float]] = []
    for record in days:
        if record.day >= before_day:
            continue
        for index in range(record.interval_count):
            value = record.baseline_at(index)
            if value is None:
                continue
            samples.append((interval_start_utc(record.day, index, tz), value))
    samples.sort(key=lambda sample: sample[0])
    return samples


class FixedSeriesForecaster:
    """A ``Forecaster`` that returns a given series and ignores history."""

    def __init__(self, series: ForecastSeries | None) -> None:
        self._series = series

    def forecast(
        self, history: History, issued_at: datetime, horizon_steps: int
    ) -> ForecastSeries:
        if self._series is None:
            raise ValueError("no series configured")
        return self._series


def issued_base_by_quarter(view: Any, tz: Any) -> dict[datetime, float]:
    """Return the legacy baseline per quarter start (UTC), today and tomorrow."""
    issued: dict[datetime, float] = {}
    for forecast in (view.baseline_today, view.forecast_tomorrow):
        if forecast is None:
            continue
        for index, value in enumerate(forecast.intervals):
            if value is None:
                continue
            issued[interval_start_utc(forecast.day, index, tz)] = float(value)
    while len(issued) > ISSUED_CAP:
        del issued[min(issued)]
    return issued


def learned_load_series(
    state: dict[str, Any],
    legacy: ForecastSeries,
    history: History,
    now: datetime,
    tz: Any,
    min_samples: int = 8,
) -> ForecastSeries | None:
    """Return the bias-corrected load series, or ``None`` to use the legacy one.

    ``None`` when the learned state is empty, no bucket reached ``min_samples``,
    or the result has the wrong length or a non-finite value. Exceptions of the
    learner propagate; the caller decides how to log them.
    """
    if not state:
        return None
    counts = state.get("count") or []
    if not counts or max(int(c) for c in counts) < min_samples:
        return None
    steps = len(legacy.p50)
    # Buckets are keyed on local time: hand the learner a local-time start.
    base = replace(legacy, start=legacy.start.astimezone(tz))
    forecaster = BiasCorrectedLoadForecaster.from_state(
        state, FixedSeriesForecaster(base), min_samples=min_samples
    )
    series = forecaster.forecast(history, now, steps)
    for values in (series.p10, series.p50, series.p90):
        if len(values) != steps or not all(math.isfinite(v) for v in values):
            return None
    return series
