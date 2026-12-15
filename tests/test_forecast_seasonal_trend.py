"""The short-window forecast blend follows a seasonal trend.

Synthetic series only. The blend uses 7/14/28-day windows so a steadily rising
load is not under-forecast by long look-backs.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from custom_components.alpha_ems_manager import forecast as forecast_module
from custom_components.alpha_ems_manager.const import (
    FORECAST_MODEL_VERSION,
    FORECAST_WINDOW_WEIGHTS,
    FORECAST_WINDOWS,
    MAX_HISTORY_DAYS,
)
from custom_components.alpha_ems_manager.forecast import build_forecast

from .synthetic import TZ, flat_day

END = date(2026, 8, 17)  # a Monday, the day after the series ends
OLD_WINDOWS = (7, 30, 90, 180, 365)
OLD_WEIGHTS = {7: 0.35, 30: 0.27, 90: 0.20, 180: 0.12, 365: 0.06}


def _trend_kwh(index: int) -> float:
    """+0.5 % per day on a 10 kWh start, weekends 30 % lower."""
    day = END - timedelta(days=120 - index)
    base = 10.0 * (1 + 0.005 * index)
    return base * (0.7 if day.weekday() >= 5 else 1.0)


def _trend_days() -> dict[date, float]:
    return {END - timedelta(days=120 - i): _trend_kwh(i) for i in range(120)}


def _total(records, target: date) -> float:
    forecast = build_forecast(records, target, target, TZ)
    assert forecast.available
    assert forecast.total_kwh is not None
    return forecast.total_kwh


def _rollforward_bias() -> float:
    """Mean relative error of day-ahead forecasts over the last 30 days."""
    series = _trend_days()
    errors = []
    for offset in range(30):
        target = END - timedelta(days=30 - offset)
        records = [flat_day(d, v) for d, v in series.items() if d < target]
        # reference == target: windows are measured back from the target day.
        errors.append((_total(records, target) - series[target]) / series[target])
    return sum(errors) / len(errors)


def test_model_version_and_windows_are_pinned() -> None:
    assert FORECAST_MODEL_VERSION == 3
    assert FORECAST_WINDOWS == (7, 14, 28)
    assert FORECAST_WINDOW_WEIGHTS == {7: 0.20, 14: 0.35, 28: 0.45}
    assert set(FORECAST_WINDOW_WEIGHTS) == set(FORECAST_WINDOWS)
    assert sum(FORECAST_WINDOW_WEIGHTS.values()) == pytest.approx(1.0)
    assert MAX_HISTORY_DAYS == 365


def test_trend_series_is_under_forecast_by_the_old_weights(monkeypatch) -> None:
    """Calibration: the series really does expose the old lag."""
    monkeypatch.setattr(forecast_module, "FORECAST_WINDOWS", OLD_WINDOWS)
    monkeypatch.setattr(forecast_module, "FORECAST_WINDOW_WEIGHTS", OLD_WEIGHTS)

    assert abs(_rollforward_bias()) >= 0.05


def test_trend_series_bias_is_small_with_the_new_weights() -> None:
    assert abs(_rollforward_bias()) < 0.05


def test_flat_series_is_unbiased_and_keeps_the_weekday_weekend_split() -> None:
    records = []
    for offset in range(1, 61):
        day = END - timedelta(days=offset)
        records.append(flat_day(day, 7.0 if day.weekday() >= 5 else 10.0))

    monday = END
    saturday = END + timedelta(days=5)
    assert _total(records, monday) == pytest.approx(10.0, rel=0.01)
    assert _total(records, saturday) == pytest.approx(7.0, rel=0.01)


@pytest.mark.parametrize("factor", [0.3, 1.8])
@pytest.mark.parametrize(
    ("lag", "bound"),
    [(0, 0.55), (7, 0.35)],
    ids=["latest-week", "week-ended-7-days-ago"],
)
def test_an_outlier_week_has_bounded_leverage(factor, lag, bound) -> None:
    records = [
        flat_day(
            END - timedelta(days=offset),
            10.0 * (factor if lag < offset <= lag + 7 else 1.0),
        )
        for offset in range(1, 61)
    ]
    shift = abs(_total(records, END) - 10.0) / 10.0

    assert shift < bound * abs(1 - factor)


@pytest.mark.parametrize("days", [3, 10, 20])
def test_short_history_still_forecasts(days) -> None:
    records = [flat_day(END - timedelta(days=o), 12.0) for o in range(1, days + 1)]

    forecast = build_forecast(records, END, END, TZ)

    assert forecast.available
    assert forecast.total_kwh == pytest.approx(12.0, rel=1e-3)


def test_thin_weekend_data_falls_back_to_all_day_means() -> None:
    """Seven days hold only two weekend days; the target must still resolve."""
    records = [flat_day(END - timedelta(days=o), 12.0) for o in range(1, 8)]
    saturday = END + timedelta(days=5)

    forecast = build_forecast(records, END, saturday, TZ)

    assert forecast.available
    assert forecast.total_kwh == pytest.approx(12.0, rel=1e-3)


def test_no_history_has_no_forecast() -> None:
    assert not build_forecast([], END, END, TZ).available
