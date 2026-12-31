"""Forecast error trend sensor: the window attributes name their real days."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

from freezegun import freeze_time
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager.ems.forecast.error_trend import ErrorTrend
from custom_components.alpha_ems_manager.ems.forecast.score import ForecastScore
from custom_components.alpha_ems_manager.sensor import (
    FORECAST_ERROR_TREND_SENSORS,
    AlphaEmsSensor,
)

DESC = {d.key: d for d in FORECAST_ERROR_TREND_SENSORS}["forecast_error_trend_load"]


def _sensor(stored_days: int) -> AlphaEmsSensor:
    trend = ErrorTrend()
    today = dt_util.now().date()
    for back in range(stored_days):
        trend.record(
            "load",
            "a",
            today - timedelta(days=back),
            ForecastScore(1.0, 2.0, 0.0, 0.0, 0.0, 1.0, 96),
        )
    trend.set_active("load", "a")
    coordinator = SimpleNamespace(
        forecast_error_trend=trend,
        hass=SimpleNamespace(data={}),
        last_update_success=True,
        entry=SimpleNamespace(entry_id="e1", title="t"),
    )
    return AlphaEmsSensor(coordinator, DESC)


@freeze_time("2026-03-18 12:00:00+00:00")
def test_two_stored_days_show_days_2_in_7d_and_30d() -> None:
    fc = _sensor(2).extra_state_attributes["forecasters"]["a"]
    for key in ("7d", "30d"):
        assert fc[key]["days"] == 2
        assert fc[key]["span_days"] == 2
        assert fc[key]["samples"] == 192
        assert fc[key]["mae_kwh"] == 1.0  # existing keys unchanged
        assert fc[key]["days_excluded_other_basis"] == 0
        assert set(fc[key]) == {
            "mae_kwh",
            "bias_pct",
            "samples",
            "days",
            "span_days",
            "days_excluded_other_basis",
        }


@freeze_time("2026-03-18 12:00:00+00:00")
def test_ten_stored_days_show_7_and_10() -> None:
    fc = _sensor(10).extra_state_attributes["forecasters"]["a"]
    assert fc["7d"]["days"] == 7
    assert fc["30d"]["days"] == 10
    assert fc["24h"]["days"] == 1


@freeze_time("2026-03-18 12:00:00+00:00")
def test_other_basis_days_are_counted_in_the_window_attributes() -> None:
    sensor = _sensor(0)
    today = dt_util.now().date()
    trend = sensor.coordinator.forecast_error_trend
    score = ForecastScore(1.0, 2.0, 0.0, 0.0, 0.0, 1.0, 96)
    trend.record("load", "a", today - timedelta(days=2), score)
    trend.record("load", "a", today, score, basis="flex_v2")
    fc = sensor.extra_state_attributes["forecasters"]["a"]
    assert fc["7d"]["days"] == 1 and fc["7d"]["days_excluded_other_basis"] == 1
