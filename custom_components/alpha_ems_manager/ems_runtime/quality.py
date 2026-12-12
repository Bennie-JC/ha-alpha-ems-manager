"""Forecast quality per closed local day, stored for the insight diagnostics."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any

from ..ems.forecast.device_roles import resolve_device_roles
from ..ems.forecast.signature import SignatureModel
from ..ems.forecast.types import STEP_MINUTES, ForecastSeries, History
from ..ems.forecast.weather_errors import _forecast_hours, _hour_floor
from ..ems.forecast.weather_obs import ObsBuffer
from ..ems.insight.quality import (
    load_r2,
    quality_report,
    temperature_mae_by_lead,
)
from ..ems_bridge import entry_options
from ..ems_history import flex_roles, history_from_days
from ..storage import DayRecord, interval_start_utc
from ..storage_reader import learned_days
from .load_models import load_days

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


def temperature_pairs(
    issues: list[Any], obs: dict[int, float], now_ts: float
) -> list[tuple[int, float, float]]:
    """Completed ``(lead_h, forecast_c, actual_c)`` pairs from all stored issues.

    An hour counts once its observation hour is complete; issues that are
    malformed and hours without an observation are skipped.
    """
    pairs: list[tuple[int, float, float]] = []
    for issue in issues:
        try:
            issue_ts = _hour_floor(
                datetime.fromisoformat(issue["issued_at"]).timestamp()
            )
            hours = _forecast_hours(issue)
        except (KeyError, TypeError, ValueError):
            continue
        for valid_ts, forecast in hours.items():
            actual = obs.get(valid_ts)
            if actual is None or valid_ts < issue_ts or valid_ts + 3600 > now_ts:
                continue
            pairs.append(((valid_ts - issue_ts) // 3600, forecast, actual))
    return pairs


def store_weather_quality(coord: Any, now: datetime, tz: Any) -> None:
    """Store the weather quality block under ``insight_reports``; never raises.

    The temperature MAE per lead comes from the raw forecast issues against the
    observed hourly temperatures. The load R2 compares the evidence-gated
    signature model with a weather-free mean on the same daily base-load rows.
    No holdout is exposed for the load fit, so the basis is always
    ``in_sample`` (an upper estimate). Without any temperature pair nothing is
    stored.
    """
    try:
        weather = coord.ems_learned.weather
        buf = ObsBuffer.from_state(weather.get("obs"))
        obs = {
            int(hour.timestamp()): value
            for hour, value in buf.hourly()
            if value is not None
        }
        issues = weather.get("issues")
        pairs = temperature_pairs(
            issues if isinstance(issues, list) else [], obs, now.timestamp()
        )
        if not pairs:
            coord.insight_reports.pop("weather_quality", None)
            return
        with_r2 = without_r2 = None
        records = learned_days(coord, before=now.astimezone(tz).date())
        flex = flex_roles(resolve_device_roles(entry_options(coord)))
        rows = [
            (d.row.mean_temp_c, d.base_kwh)
            for d in load_days(records, buf, now, tz, flex)
            if d.base_kwh is not None and d.row.mean_temp_c is not None
        ]
        if len(rows) >= 2:
            model = SignatureModel()
            for i, (temp, kwh) in enumerate(rows):
                model.update(date.fromordinal(i + 1), temp, kwh)
            actual = [kwh for _, kwh in rows]
            mean = sum(actual) / len(actual)
            with_r2 = load_r2(actual, [model.predict(t) for t, _ in rows])
            without_r2 = load_r2(actual, [mean] * len(actual))
        coord.insight_reports["weather_quality"] = {
            "mae_by_lead": temperature_mae_by_lead(pairs),
            "load_r2_with_weather": with_r2,
            "load_r2_without_weather": without_r2,
            "r2_basis": "in_sample",
            "n": len(pairs),
        }
    except Exception as err:
        _LOGGER.warning(
            "Weather quality report failed (%s: %s)", type(err).__name__, err
        )
