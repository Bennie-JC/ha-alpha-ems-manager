"""Session-based EV expectation for non-daily charging."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.ev import expectation as ex
from custom_components.alpha_ems_manager.ems.ev.sessions import (
    ChargeSession,
    season_key,
)

TODAY = date(2026, 6, 10)  # Wednesday


def _s(d: date, kwh: float, hour: int = 18) -> ChargeSession:
    start = datetime(d.year, d.month, d.day, hour)
    return ChargeSession(start, d.weekday(), hour, kwh, 7.0, season_key(start))


def _weekly(weekdays, weeks=8, kwh=10.0, end=TODAY):
    out = []
    for w in range(weeks):
        monday = end - timedelta(days=end.weekday() + 7 * (w + 1))
        out += [_s(monday + timedelta(days=wd), kwh) for wd in weekdays]
    return out


def test_ac1_charging_weekdays_score_higher():
    sessions = _weekly([0, 2, 4])
    day0 = date(2026, 6, 15)  # Monday
    got = [
        ex.session_expectation(sessions, day0 + timedelta(days=i), day0)
        for i in range(7)
    ]
    on = [g.kwh for i, g in enumerate(got) if i in (0, 2, 4)]
    off = [g.kwh for i, g in enumerate(got) if i not in (0, 2, 4)]
    assert min(on) > 0 and max(off) == 0
    assert all(g.reason == ex.REASON_SESSIONS for g in got)
    assert sum(g.kwh for g in got) == pytest.approx(3 * 10.0, rel=0.2)


@pytest.mark.parametrize("n", [0, 1, ex.MIN_SESSIONS - 1])
def test_ac2_too_few_sessions_is_zero_with_reason(n):
    sessions = [_s(TODAY - timedelta(days=3 + 7 * i), 12.0) for i in range(n)]
    r = ex.session_expectation(sessions, TODAY + timedelta(days=1), TODAY)
    assert r.kwh == 0.0 and r.reason == ex.REASON_FEW_SESSIONS


def test_ac2_none_and_junk_never_default():
    assert ex.session_expectation(None, TODAY, TODAY).kwh == 0.0
    bad = [_s(TODAY - timedelta(days=7 * i + 1), float("nan")) for i in range(10)]
    assert ex.session_expectation(bad, TODAY, TODAY).reason == ex.REASON_FEW_SESSIONS


def test_minimum_boundary_accepts_exact_count():
    sessions = [
        _s(TODAY - timedelta(days=7 * i + 7), 10.0) for i in range(ex.MIN_SESSIONS)
    ]
    r = ex.session_expectation(sessions, TODAY + timedelta(days=1), TODAY)
    assert r.reason == ex.REASON_SESSIONS


def test_ac3_seasonal_factor_direction():
    # Winter sessions use more energy than summer ones.
    winter = [_s(date(2026, 1, 5) + timedelta(days=7 * i), 20.0) for i in range(6)]
    summer = [_s(date(2026, 7, 1) + timedelta(days=7 * i), 8.0) for i in range(6)]
    sessions = winter + summer
    w = ex.session_expectation(sessions, date(2026, 12, 15), date(2026, 12, 10))
    s = ex.session_expectation(sessions, date(2026, 8, 31), date(2026, 8, 30))
    assert w.reason == s.reason == ex.REASON_SESSIONS
    assert w.season_factor > 1.0 > s.season_factor


def test_season_factor_neutral_without_season_history():
    sessions = _weekly([1])
    r = ex.session_expectation(sessions, date(2026, 12, 15), TODAY)
    assert r.season_factor == 1.0


def test_today_session_does_not_feed_tomorrow():
    sessions = [*_weekly([0, 2]), _s(TODAY, 50.0)]
    a = ex.session_expectation(sessions, TODAY + timedelta(days=1), TODAY)
    b = ex.session_expectation(sessions[:-1], TODAY + timedelta(days=1), TODAY)
    assert a == b


def test_start_hour_weights_and_horizon():
    sessions = _weekly([0, 2])
    r = ex.session_expectation(sessions, TODAY + timedelta(days=1), TODAY)
    assert r.start_hour_weights[18] == pytest.approx(1.0)
    days = [TODAY + timedelta(days=i) for i in range(1, 4)]
    assert [x.kwh for x in ex.session_expectation_horizon(sessions, days, TODAY)] == [
        ex.session_expectation(sessions, d, TODAY).kwh for d in days
    ]
