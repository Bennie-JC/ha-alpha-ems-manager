"""Tests for ``ems.forecast.weather_fallback.select_weather``."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from custom_components.alpha_ems_manager.ems.forecast.weather_fallback import (
    SourceForecast,
    StoredForecast,
    build_seasonal_profile,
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


def _stored(age_h=6.0, value=7.0, steps=N, missing=()):
    return StoredForecast(
        issued_at=NOW - timedelta(hours=age_h),
        start=FIRST - timedelta(hours=age_h),
        temperature_c=tuple(
            None if i in missing else value for i in range(steps + int(age_h * 4) + 4)
        ),
    )


def test_stored_forecast_used():
    res = select_weather(NOW, N, None, None, 15.0, stored=_stored(6.0))
    assert (res.status.step, res.status.source) == (3, "stored")
    assert res.temperature_c == (7.0,) * N
    assert res.status.age_h == pytest.approx(6.0)
    assert res.status.partial is False


def test_stored_forecast_only_future_part():
    # Stored series ends after 4 future quarters; the rest falls through.
    stored = StoredForecast(
        issued_at=NOW - timedelta(hours=6),
        start=FIRST - timedelta(hours=1),
        temperature_c=(1.0,) * 8,
    )
    res = select_weather(NOW, N, None, None, 15.0, stored=stored)
    assert res.status.source == "stored" and res.status.partial is True
    assert res.temperature_c == (1.0,) * 4 + (15.0,) * (N - 4)


def test_stored_forecast_expired():
    res = select_weather(NOW, N, None, None, 15.0, stored=_stored(12.5))
    assert res.status.source == "current"
    assert res.temperature_c == (15.0,) * N


def test_stored_after_secondary_before_seasonal():
    profile = {(1, 10): 3.0, (1, 11): 3.0, (1, 12): 3.0}
    res = select_weather(
        NOW, N, None, _src(value=20.0), 15.0, stored=_stored(), profile=profile
    )
    assert res.status.source == "secondary"
    res = select_weather(NOW, N, None, None, 15.0, stored=_stored(), profile=profile)
    assert res.status.source == "stored"
    res = select_weather(NOW, N, None, None, 15.0, profile=profile)
    assert (res.status.step, res.status.source) == (4, "seasonal")
    assert res.temperature_c == (3.0,) * N and res.status.age_h is None


def test_seasonal_missing_key_falls_down_chain():
    res = select_weather(NOW, N, None, None, 15.0, profile={(1, 10): 3.0})
    assert res.status.source == "seasonal" and res.status.partial is True
    assert res.temperature_c == (3.0,) * 3 + (15.0,) * (N - 3)
    res = select_weather(NOW, N, None, None, 15.0, profile={(7, 3): 3.0})
    assert res.status.source == "current"


def test_seasonal_uses_local_hour():
    tz = timezone(timedelta(hours=1))
    res = select_weather(NOW, N, None, None, 15.0, profile={(1, 11): 4.0}, tz=tz)
    assert res.status.source == "seasonal" and res.temperature_c[0] == 4.0


def _obs(days, month=1, hour_values=None):
    base = datetime(2026, month, 1, tzinfo=UTC)
    return [
        (base + timedelta(days=d, hours=h), 10.0 + h)
        for d in range(days)
        for h in range(24)
    ]


def test_seasonal_profile_requires_14_days():
    assert build_seasonal_profile(_obs(13), UTC) is None
    assert build_seasonal_profile(_obs(14), UTC) is not None
    assert build_seasonal_profile(_obs(5), UTC, min_days=5) is not None
    gaps = [(t, None) for t, _ in _obs(20)]
    assert build_seasonal_profile(gaps, UTC) is None


def test_seasonal_profile_month_hour():
    obs = _obs(10, month=1) + _obs(10, month=7)
    obs = [(t, v + (20 if t.month == 7 else 0)) for t, v in obs]
    prof = build_seasonal_profile(obs, UTC)
    assert prof[(1, 5)] == pytest.approx(15.0)
    assert prof[(7, 5)] == pytest.approx(35.0)
    local = build_seasonal_profile(obs, timezone(timedelta(hours=2)))
    assert local[(1, 7)] == pytest.approx(15.0)
    assert (1, 24) not in local and len(local) == 48


def test_stored_forecast_roundtrip():
    st = StoredForecast(NOW, FIRST, (1.5, None, 3.0))
    assert StoredForecast.from_dict(st.to_dict()) == st
    for bad in (
        None,
        {},
        "x",
        {"issued_at": "nope", "start": FIRST.isoformat(), "temperature_c": []},
        {"issued_at": NOW.isoformat(), "start": FIRST.isoformat(), "temperature_c": 5},
        {
            "issued_at": NOW.isoformat(),
            "start": FIRST.isoformat(),
            "temperature_c": ["a"],
        },
        {
            "issued_at": NOW.isoformat(),
            "start": FIRST.isoformat(),
            "temperature_c": [float("nan")],
        },
        {
            "issued_at": "2026-01-05T10:00:00",
            "start": FIRST.isoformat(),
            "temperature_c": [],
        },
    ):
        assert StoredForecast.from_dict(bad) is None


def test_chain_backward_compatible():
    a = select_weather(NOW, N, _src(age_h=4.0), _src(age_h=20.0), 15.0)
    b = select_weather(
        NOW,
        N,
        _src(age_h=4.0),
        _src(age_h=20.0),
        15.0,
        stored=None,
        profile=None,
        tz=UTC,
    )
    assert a == b and a.status.source == "current"
    assert select_weather(NOW, N, None, None, None) is None
