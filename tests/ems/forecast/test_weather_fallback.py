"""Tests for ``ems.forecast.weather_fallback.select_weather``."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.forecast.weather_fallback import (
    SourceForecast,
    select_weather,
)
from custom_components.alpha_ems_manager.ems.forecast.weather_merge import (
    MergedQuarter,
)

NOW = datetime(2026, 1, 5, 10, 7, tzinfo=UTC)
FIRST = datetime(2026, 1, 5, 10, 15, tzinfo=UTC)
STEP = timedelta(minutes=15)
N = 10
SOURCES = {"primary", "secondary", "stored", "seasonal", "current"}


def _quarters(
    value: float, steps: int = N, missing: tuple[int, ...] = (), start=FIRST
) -> tuple[MergedQuarter, ...]:
    return tuple(
        MergedQuarter(
            time=start + i * STEP,
            temperature_c=None if i in missing else value,
            humidity_pct=None,
            cloud_pct=None,
            source="hourly",
            lead_h=0.0,
        )
        for i in range(steps)
    )


def _src(
    name="a",
    value=10.0,
    age_h=1.0,
    hourly=True,
    steps=N,
    missing: tuple[int, ...] = (),
    start=FIRST,
) -> SourceForecast:
    return SourceForecast(
        name=name,
        fetched_at=NOW - timedelta(hours=age_h),
        has_hourly=hourly,
        quarters=_quarters(value, steps, missing, start),
    )


def test_primary_fresh():
    res = select_weather(NOW, N, _src(value=10.0), _src(value=20.0), 15.0)
    assert res.status.step == 1 and res.status.source == "primary"
    assert res.status.partial is False and res.status.points == N
    assert res.temperature_c == (10.0,) * N
    assert res.status.age_h == pytest.approx(1.0)


def test_second_source_used():
    res = select_weather(NOW, N, _src(age_h=4.0), _src(value=20.0), None)
    assert (res.status.step, res.status.source) == (2, "secondary")
    assert res.temperature_c == (20.0,) * N


def test_daily_age_limit():
    assert select_weather(NOW, N, _src(age_h=13, hourly=False), None, None) is None
    res = select_weather(NOW, N, _src(age_h=11, hourly=False), None, None)
    assert res.status.source == "primary"


def test_age_exactly_on_limit():
    assert select_weather(NOW, N, _src(age_h=3.0), None, None).status.step == 1
    assert select_weather(NOW, N, _src(age_h=3.01), None, None) is None
    assert (
        select_weather(NOW, N, _src(age_h=12.0, hourly=False), None, None).status.step
        == 1
    )
    assert select_weather(NOW, N, _src(age_h=12.01, hourly=False), None, None) is None


def test_unusable_primary_falls_to_complete_secondary():
    res = select_weather(NOW, N, _src(missing=(0, 1, 2)), _src(value=20.0), None)
    assert (res.status.step, res.status.source) == (2, "secondary")
    assert res.status.partial is False and res.status.points == N


def test_partial_fill_status():
    res = select_weather(NOW, N, _src(missing=(3,)), _src(value=20.0), None)
    assert (res.status.step, res.status.partial) == (1, True)
    assert res.status.points == N - 1
    assert res.temperature_c[3] == 20.0 and res.temperature_c[0] == 10.0


def test_mixed_fill_with_current():
    res = select_weather(NOW, N, _src(missing=(0, 1, 2)), _src(age_h=5.0), 15.0)
    assert (res.status.step, res.status.partial) == (1, True)
    assert res.temperature_c[:3] == (15.0,) * 3
    assert res.temperature_c[3:] == (10.0,) * 7
    assert res.status.points == 7


def test_current_temperature_last_resort():
    res = select_weather(NOW, N, _src(age_h=9.0), None, 15.0)
    assert (res.status.step, res.status.source) == (5, "current")
    assert res.status.age_h is None and res.status.partial is False
    assert res.status.points == N
    assert res.temperature_c == (15.0,) * N


def test_partial_values_without_current_returns_none():
    assert select_weather(NOW, N, _src(missing=(0,)), None, None) is None


def test_nothing_returns_none():
    assert select_weather(NOW, N, None, None, None) is None


def test_lead_h_values():
    res = select_weather(NOW, 3, _src(), None, None)
    assert res.lead_h == pytest.approx((0.13333, 0.38333, 0.63333), abs=1e-4)
    res = select_weather(NOW, 3, None, None, 15.0)
    assert res.lead_h == pytest.approx((0.13333, 0.38333, 0.63333), abs=1e-4)
    on_boundary = datetime(2026, 1, 5, 10, 15, tzinfo=UTC)
    res = select_weather(on_boundary, 3, None, None, 15.0)
    assert res.lead_h == pytest.approx((0.0, 0.25, 0.5))


def test_alignment_by_timestamp_and_short_source():
    late = _src(value=10.0, steps=8, start=FIRST + 2 * STEP)
    early = _src(value=20.0, steps=2)
    # t0 is the earliest quarter of the fresh sources (FIRST, from ``early``)
    res = select_weather(NOW, N, late, early, 5.0)
    assert res.status.source == "primary" and res.status.partial is True
    assert res.temperature_c[:2] == (20.0, 20.0)
    assert res.temperature_c[2:] == (10.0,) * 8
    assert res.status.points == 8
    short = select_weather(NOW, N, _src(steps=3), None, 5.0)
    assert short.temperature_c == (10.0,) * 3 + (5.0,) * 7


def test_output_complete():
    cases = [
        (_src(), _src(), 1.0),
        (_src(missing=(1, 5)), None, 2.0),
        (None, _src(steps=4), 3.0),
        (None, None, 4.0),
    ]
    for primary, secondary, current in cases:
        res = select_weather(NOW, N, primary, secondary, current)
        assert len(res.temperature_c) == len(res.lead_h) == N
        assert all(isinstance(t, float) for t in res.temperature_c)


def test_status_source_closed_set():
    cases = [
        (_src(), _src(), None),
        (_src(age_h=4.0), _src(), None),
        (_src(missing=(0, 1, 2)), _src(), None),
        (_src(missing=(3,)), _src(), None),
        (_src(missing=(0, 1, 2)), _src(age_h=9.0), 15.0),
        (None, None, 15.0),
    ]
    for primary, secondary, current in cases:
        status = select_weather(NOW, N, primary, secondary, current).status
        assert status.source in SOURCES and 1 <= status.step <= 5


def test_rejects_naive_now_and_bad_steps():
    with pytest.raises(ValueError, match=r"steps|timezone"):
        select_weather(datetime(2026, 1, 5, 10, 7), N, None, None, 1.0)
    with pytest.raises(ValueError, match=r"steps|timezone"):
        select_weather(NOW, 0, None, None, 1.0)
