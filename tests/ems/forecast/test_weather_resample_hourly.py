"""Tests for ``hourly_to_quarters``."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.forecast.weather import WeatherPoint
from custom_components.alpha_ems_manager.ems.forecast.weather_hourly import (
    hourly_to_quarters,
)

T0 = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)


def _pt(hours, temp=10.0, hum=50.0, cloud=20.0, precip=None, base=T0):
    return WeatherPoint(base + timedelta(hours=hours), temp, None, hum, cloud, precip)


def test_linear_midpoint():
    out = hourly_to_quarters(
        [_pt(0, 10.0), _pt(1, 12.0)], T0 + timedelta(minutes=30), 1
    )
    assert out[0].temperature_c == pytest.approx(11.0)
    assert out[0].humidity_pct == pytest.approx(50.0)


def test_precip_distributed_equally():
    pts = [_pt(0, precip=2.0), _pt(1, precip=4.0), _pt(2, precip=0.0)]
    out = hourly_to_quarters(pts, T0, 8)
    assert [q.precip_mm for q in out[:4]] == [0.5] * 4
    assert sum(q.precip_mm for q in out[:4]) == pytest.approx(2.0)
    assert sum(q.precip_mm for q in out[4:8]) == pytest.approx(4.0)


def test_dst_day_quarter_counts():
    tz = ZoneInfo("Europe/Amsterdam")
    for day, expected in (
        (datetime(2026, 3, 29, tzinfo=tz), 92),
        (datetime(2026, 10, 25, tzinfo=tz), 100),
    ):
        nxt = (day + timedelta(days=1)).replace(hour=0)
        start_ts = day.astimezone(UTC)
        pts = [_pt(h, base=start_ts - timedelta(hours=1)) for h in range(30)]
        out = hourly_to_quarters(pts, day, 100)
        assert len(out) == 100
        count = sum(1 for q in out if q.time < nxt.astimezone(UTC))
        assert count == expected
        assert all(q.temperature_c is not None for q in out)


def test_optional_fields_stay_none():
    pts = [_pt(0, hum=None), _pt(1, hum=60.0)]
    out = hourly_to_quarters(pts, T0 + timedelta(minutes=30), 1)
    assert out[0].humidity_pct is None
    assert out[0].temperature_c == pytest.approx(10.0)
    assert out[0].precip_mm is None


def test_gap_rule():
    pts = [_pt(0, 0.0), _pt(1, 4.0), _pt(4, 10.0), _pt(5, 10.0)]
    out = hourly_to_quarters(pts, T0 + timedelta(minutes=30), 1)
    assert out[0].temperature_c == pytest.approx(2.0)
    inside = hourly_to_quarters(pts, T0 + timedelta(hours=2), 1)
    assert inside[0].temperature_c is None


def test_no_extrapolation_and_naive_start():
    pts = [_pt(0), _pt(1)]
    out = hourly_to_quarters(pts, T0 - timedelta(minutes=15), 1)
    assert out[0].temperature_c is None and out[0].precip_mm is None
    after = hourly_to_quarters(pts, T0 + timedelta(minutes=75), 1)
    assert after[0].temperature_c is None
    with pytest.raises(ValueError, match="timezone-aware"):
        hourly_to_quarters(pts, datetime(2026, 6, 1), 1)
