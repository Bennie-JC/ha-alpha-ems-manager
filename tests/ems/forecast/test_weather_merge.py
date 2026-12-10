"""Tests for ``ems.forecast.weather_merge.merge_weather``."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from itertools import pairwise

import pytest

from custom_components.alpha_ems_manager.ems.forecast.weather import QuarterWeather
from custom_components.alpha_ems_manager.ems.forecast.weather_merge import (
    CROSSFADE_QUARTERS,
    merge_weather,
)

NOW = datetime(2026, 1, 5, 12, 0, tzinfo=UTC)
STEP = timedelta(minutes=15)


def _series(
    steps: int, temp: float | None, valid: int | None = None
) -> list[QuarterWeather]:
    """``steps`` quarters; only the first ``valid`` have a value (None = all)."""
    count = steps if valid is None else valid
    return [
        QuarterWeather(
            NOW + i * STEP,
            temp if i < count else None,
            50.0 if i < count and temp is not None else None,
            30.0 if i < count and temp is not None else None,
            None,
        )
        for i in range(steps)
    ]


def test_hourly_then_daily():
    n = 7 * 96
    out = merge_weather(_series(n, 20.0, 48 * 4), _series(n, 10.0), NOW)
    assert out[0].source == "hourly"
    assert out[-1].source == "daily"
    assert all(q.temperature_c is not None for q in out)
    assert out[48 * 4 + 5].humidity_pct is None


def test_daily_only():
    out = merge_weather(_series(96, None), _series(96, 10.0), NOW)
    assert {q.source for q in out} == {"daily"}
    assert all(q.temperature_c == 10.0 for q in out)


def test_crossfade_smooth():
    n = 400
    out = merge_weather(_series(n, 20.0, 200), _series(n, 10.0), NOW)
    zone = [q.temperature_c for q in out if q.source == "blend"]
    assert len(zone) == CROSSFADE_QUARTERS
    assert all(a >= b for a, b in pairwise(zone))
    assert all(10.0 <= t <= 20.0 for t in zone)
    assert all(abs(a - b) < 10.0 for a, b in pairwise(zone))
    assert out[199].temperature_c == 10.0 and out[200].temperature_c == 10.0


def test_gaps_not_zero_filled():
    out = merge_weather(_series(20, None), _series(20, 10.0, 10), NOW)
    assert [q.source for q in out[10:]] == ["none"] * 10
    assert all(q.temperature_c is None for q in out[10:])


def test_lead_hours():
    out = merge_weather(_series(8, 1.0), _series(8, 2.0), NOW)
    assert out[0].lead_h == 0
    assert [q.lead_h for q in out] == [i * 0.25 for i in range(8)]
    past = [QuarterWeather(NOW - STEP, 1.0, None, None, None)]
    assert merge_weather(past, past, NOW)[0].lead_h == 0.0


def test_short_hourly_range():
    n = 7 * 96
    out = merge_weather(_series(n, 20.0, 48), _series(n, 10.0), NOW)
    assert all(q.temperature_c is not None for q in out)
    assert {q.source for q in out} <= {"hourly", "blend", "daily", "none"}


def test_hourly_shorter_than_crossfade():
    out = merge_weather(_series(40, 20.0, 17), _series(40, 10.0), NOW)  # L = 16
    assert out[0].source == "hourly" and out[0].temperature_c == 20.0
    assert out[1].source == "blend"
    assert out[8].temperature_c == pytest.approx(15.0)
    assert out[16].temperature_c == 10.0
    assert all(q.source == "daily" for q in out[17:])


def test_single_hourly_quarter():
    out = merge_weather(_series(5, 20.0, 1), _series(5, 10.0), NOW)
    assert out[0].source == "hourly" and out[0].temperature_c == 20.0
    assert all(q.source == "daily" for q in out[1:])


def test_blend_keeps_hourly_where_daily_missing():
    out = merge_weather(_series(10, 20.0, 5), _series(10, None), NOW)
    assert all(q.temperature_c == 20.0 for q in out[:5])
    assert all(q.source == "none" for q in out[5:])


def test_length_mismatch_raises():
    with pytest.raises(ValueError, match="same length"):
        merge_weather(_series(4, 1.0), _series(5, 1.0), NOW)


def test_now_must_be_aware():
    with pytest.raises(ValueError, match="timezone-aware"):
        merge_weather(_series(2, 1.0), _series(2, 1.0), datetime(2026, 1, 5, 12))
