"""Tests for ``ems.forecast.weather_daily.daily_to_quarters``."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.forecast.weather import WeatherPoint
from custom_components.alpha_ems_manager.ems.forecast.weather_daily import (
    DEFAULT_DIURNAL_RANGE_K,
    daily_to_quarters,
)

AMS = ZoneInfo("Europe/Amsterdam")


def _point(day: datetime, high: float, low: float | None) -> WeatherPoint:
    return WeatherPoint(day.astimezone(UTC), high, low, None, None, None)


def _local(year, month, day, hour=0, minute=0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=AMS).astimezone(UTC)


def _run(points, start, steps):
    return daily_to_quarters(points, start, steps, AMS)


def test_min_before_max_profile():
    start = _local(2026, 6, 10)
    out = _run([_point(_local(2026, 6, 10, 12), 20.0, 8.0)], start, 96)
    local = {q.time.astimezone(AMS).strftime("%H:%M"): q.temperature_c for q in out}
    assert local["05:30"] == pytest.approx(8.0)
    assert local["15:00"] == pytest.approx(20.0)
    values = [q.temperature_c for q in out]
    assert min(values) == pytest.approx(8.0)
    assert max(values) == pytest.approx(20.0)


def test_day_boundary_continuous():
    start = _local(2026, 6, 10)
    points = [
        _point(_local(2026, 6, 10, 12), 20.0, 8.0),
        _point(_local(2026, 6, 11, 12), 14.0, 4.0),
    ]
    out = _run(points, start, 192)
    temps = [q.temperature_c for q in out]
    assert all(t is not None for t in temps[16:-30])
    for a, b in pairwise(temps):
        if a is not None and b is not None:
            assert abs(a - b) < 1.0


def test_missing_templow_default():
    start = _local(2026, 6, 10)
    out = _run([_point(_local(2026, 6, 10, 12), 20.0, None)], start, 96)
    local = {q.time.astimezone(AMS).strftime("%H:%M"): q.temperature_c for q in out}
    assert local["05:30"] == pytest.approx(20.0 - DEFAULT_DIURNAL_RANGE_K)


def test_daily_optional_fields_none():
    out = _run([_point(_local(2026, 6, 10, 12), 20.0, 8.0)], _local(2026, 6, 10), 8)
    assert len(out) == 8
    for q in out:
        assert q.humidity_pct is None
        assert q.cloud_pct is None
        assert q.precip_mm is None


def test_daily_dst_day():
    # 2026-03-29 has 23 local hours (spring forward), 2026-10-25 has 25.
    for day, hours in ((29, 23),):
        start = _local(2026, 3, day)
        out = _run([_point(_local(2026, 3, day, 12), 12.0, 3.0)], start, hours * 4)
        times = [q.time for q in out]
        assert len(set(times)) == len(times)
        assert all(b - a == timedelta(minutes=15) for a, b in pairwise(times))
        local = [t.astimezone(AMS).replace(tzinfo=None) for t in times]
        assert len(set(local)) == len(local)
        assert local[0].hour == 0 and local[-1].hour == 23
        peak = max(out, key=lambda q: q.temperature_c)
        assert peak.time.astimezone(AMS).strftime("%H:%M") == "15:00"
    start = _local(2026, 10, 25)
    out = _run([_point(_local(2026, 10, 25, 12), 12.0, 3.0)], start, 100)
    local_times = [q.time.astimezone(AMS) for q in out]
    assert len({q.time for q in out}) == 100
    by_local = {q.time.astimezone(AMS).strftime("%H:%M"): q for q in out}
    assert by_local["05:30"].temperature_c == pytest.approx(3.0)
    assert by_local["15:00"].temperature_c == pytest.approx(12.0)
    assert local_times[0].day == 25


def test_no_data_returns_none():
    out = _run([], _local(2026, 6, 10), 4)
    assert all(q.temperature_c is None for q in out)


def test_far_dates_stay_none():
    out = _run([_point(_local(2026, 6, 10, 12), 20.0, 8.0)], _local(2026, 6, 14), 4)
    assert all(q.temperature_c is None for q in out)
