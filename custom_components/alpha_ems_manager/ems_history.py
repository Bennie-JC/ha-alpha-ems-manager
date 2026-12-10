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
from .ems.forecast.pv import DEFAULT_RHO, ArrayCorrection, PvForecaster
from .ems.forecast.types import ForecastSeries, History
from .storage import DayRecord, interval_start_utc

#: Today plus tomorrow at the widest (a fall-back day has 100 quarters).
ISSUED_CAP = 192
#: The one synthetic PV array: the coordinator only has the all-site total.
PV_ARRAY = "total"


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


def _pv_day_values(forecast: Any) -> list[float | None] | None:
    if forecast is None or not getattr(forecast, "available", True):
        return None
    return list(getattr(forecast, "intervals", ()) or ())


def issued_pv_by_quarter(view: Any, tz: Any) -> dict[datetime, float]:
    """Return the legacy PV P50 per quarter start (UTC), today and tomorrow."""
    issued: dict[datetime, float] = {}
    for forecast in (
        view.pv_forecasts.get(view.today),
        view.pv_forecasts.get(view.tomorrow),
    ):
        values = _pv_day_values(forecast)
        if values is None:
            continue
        for index, value in enumerate(values):
            if value is None:
                continue
            issued[interval_start_utc(forecast.target_day, index, tz)] = float(value)
    while len(issued) > ISSUED_CAP:
        del issued[min(issued)]
    return issued


def pv_series_with_bands(
    legacy_pv: ForecastSeries, view: Any, now: datetime
) -> ForecastSeries:
    """Return ``legacy_pv`` (the P50) with the Solcast P10/P90 bands attached.

    A band value that is missing, of a day whose band length does not match its
    interval count, or on the wrong side of the P50, collapses to the P50.
    """
    steps = len(legacy_pv.p50)
    p10: list[float] = []
    p90: list[float] = []
    for day in (view.today, view.tomorrow):
        if len(p10) >= steps:
            break
        forecast = view.pv_forecasts.get(day)
        count = getattr(forecast, "interval_count", 0)
        values = _pv_day_values(forecast)
        if values is None or len(values) != count:
            break
        lows = tuple(getattr(forecast, "p10", ()) or ())
        highs = tuple(getattr(forecast, "p90", ()) or ())
        for index in range(count):
            at = len(p10)
            if at >= steps:
                break
            mid = legacy_pv.p50[at]
            low = lows[index] if len(lows) == count else None
            high = highs[index] if len(highs) == count else None
            low = mid if low is None or not math.isfinite(low) else low
            high = mid if high is None or not math.isfinite(high) else high
            p10.append(max(0.0, min(low, mid)))
            p90.append(max(high, mid))
    # Anything the days did not cover keeps the flat P50.
    p10.extend(legacy_pv.p50[len(p10) :])
    p90.extend(legacy_pv.p50[len(p90) :])
    return replace(legacy_pv, p10=tuple(p10), p90=tuple(p90))


class _LocalClock:
    """Hands the correction the local clock its buckets are keyed on."""

    def __init__(self, correction: ArrayCorrection, tz: Any) -> None:
        self._correction = correction
        self._tz = tz

    def factor(self, array: str, ts: datetime) -> float:
        return self._correction.factor(array, ts.astimezone(self._tz))


def corrected_pv_series(
    state: dict[str, Any],
    legacy_pv: ForecastSeries,
    view: Any,
    now: datetime,
    tz: Any,
) -> ForecastSeries | None:
    """Return the learned-corrected PV series, or ``None`` to use the legacy one.

    ``None`` when nothing has been learned yet or the result is malformed.
    Exceptions of the correction propagate; the caller decides how to log them.
    """
    if not state or not state.get("factors"):
        return None
    steps = len(legacy_pv.p50)
    banded = pv_series_with_bands(legacy_pv, view, now)
    clock = _LocalClock(ArrayCorrection.from_dict(state), tz)
    series = PvForecaster.combine(
        {PV_ARRAY: banded},
        clock,  # type: ignore[arg-type]
        DEFAULT_RHO,
    )
    for values in (series.p10, series.p50, series.p90):
        if len(values) != steps or not all(
            math.isfinite(v) and v >= 0.0 for v in values
        ):
            return None
    return series


def teach_pv_quarter(
    state: dict[str, Any], local_ts: datetime, actual_kwh: float, issued_kwh: float
) -> dict[str, Any]:
    """Return the PV correction state after one realised quarter.

    Earlier local days still pending are closed first, so a day is closed when
    the first quarter of a later day arrives (also after a restart).
    """
    correction = ArrayCorrection.from_dict(state) if state else ArrayCorrection()
    today = local_ts.date()
    pending = {date.fromisoformat(item[2]) for item in correction.to_dict()["pending"]}
    for day in sorted(d for d in pending if d < today):
        correction.close_day(day)
    correction.update(PV_ARRAY, local_ts, actual_kwh, issued_kwh)
    return correction.to_dict()
