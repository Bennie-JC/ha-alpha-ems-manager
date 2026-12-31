"""Session-based EV expectation for non-daily charging."""

from __future__ import annotations

from dataclasses import replace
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


def _w(d, avail, charging, kwh=10.0):
    return replace(_s(d, kwh), available_min=avail, charging_min=charging)


def _with(sessions, avail, charging):
    return [replace(s, available_min=avail, charging_min=charging) for s in sessions]


def _run(sessions):
    return ex.session_expectation(sessions, TODAY + timedelta(days=1), TODAY)


def test_window_ac1_reports_mean_available_and_used_fraction():
    r = _run(_with(_weekly([0, 2]), 600.0, 150.0))
    assert r.window_samples == 16 and r.window_unknown == 0
    assert r.mean_available_h == pytest.approx(10.0)
    assert r.mean_used_fraction == pytest.approx(0.25)


def test_window_ac2_no_known_window_is_none_and_counts_unknown():
    r = _run(_weekly([0, 2]))
    assert r.window_samples == 0 and r.window_unknown == 16
    assert r.mean_available_h is None and r.mean_used_fraction is None


def test_window_below_min_known_stays_none():
    base = _weekly([0, 2])
    s = [_with([x], 600.0, 60.0)[0] for x in base[: ex.MIN_SESSIONS - 1]]
    r = _run(s + base[ex.MIN_SESSIONS - 1 :])
    assert r.window_samples == ex.MIN_SESSIONS - 1
    assert r.mean_available_h is None and r.mean_used_fraction is None
    assert r.window_unknown == len(base) - (ex.MIN_SESSIONS - 1)


def test_window_ac3_kwh_unchanged_by_window_data():
    base = _weekly([0, 2, 4])
    a, b = _run(base), _run(_with(base, 480.0, 120.0))
    assert (a.kwh, a.reason, a.confidence_percent) == (
        b.kwh,
        b.reason,
        b.confidence_percent,
    )


def test_window_ac4_unknown_charging_only_excluded_from_fraction():
    base = _weekly([0, 2])
    s = _with(base[:-2], 600.0, 300.0) + _with(base[-2:], 1200.0, None)
    r = _run(s)
    assert r.window_samples == len(base) and r.window_unknown == 0
    assert r.mean_available_h == pytest.approx((600 * 14 + 1200 * 2) / 16 / 60)
    assert r.mean_used_fraction == pytest.approx(0.5)


def test_window_zero_available_skipped_in_fraction():
    base = _weekly([0, 2])
    s = _with(base[:-1], 600.0, 300.0) + _with(base[-1:], 0.0, 0.0)
    r = _run(s)
    assert r.mean_used_fraction == pytest.approx(0.5)
    assert r.window_samples == len(base)


# --- #5205: low-confidence variant from LEARN_MIN_SESSIONS sessions ----------


def _few(n):
    return [_s(TODAY - timedelta(days=3 + 7 * i), 12.0, hour=7 + i) for i in range(n)]


@pytest.mark.parametrize("n", [0, 1, 2])
def test_ac5_low_confidence_below_three_is_zero_too_few(n):
    r = ex.session_expectation_low_confidence(_few(n), TODAY + timedelta(days=1), TODAY)
    assert r.kwh == 0.0 and r.reason == ex.REASON_FEW_SESSIONS


@pytest.mark.parametrize(("n", "pct"), [(3, 12), (4, 17), (5, 21)])
def test_ac2_ac3_low_confidence_reason_and_confidence(n, pct):
    # _few() sessions all start on a Sunday; TODAY + 4 days is a Sunday too.
    r = ex.session_expectation_low_confidence(_few(n), TODAY + timedelta(days=4), TODAY)
    assert r.reason == ex.REASON_FEW_SESSIONS_LOW_CONFIDENCE
    assert ex.LOW_CONFIDENCE_FULL_SESSIONS == 24
    assert r.confidence_percent == pct == round(100 * n / 24)
    assert r.kwh > 0.0


@pytest.mark.parametrize("n", [6, 10])
def test_ac3_low_confidence_from_six_equals_session_expectation(n):
    day = TODAY + timedelta(days=1)
    s = _few(n)
    assert ex.session_expectation_low_confidence(s, day, TODAY) == (
        ex.session_expectation(s, day, TODAY)
    )
    assert ex.session_expectation(s, day, TODAY).confidence_percent == round(
        100 * min(1, n / 24)
    )


def test_ac3_confidence_joins_existing_value_at_six():
    assert round(100 * 5 / 24) < round(100 * min(1, ex.MIN_SESSIONS / 24)) == 25


def test_ac7_session_expectation_unchanged_with_four_sessions():
    r = ex.session_expectation(_few(4), TODAY + timedelta(days=1), TODAY)
    assert r.kwh == 0.0 and r.reason == ex.REASON_FEW_SESSIONS
    assert ex.MIN_SESSIONS == 6


def test_ac7_learned_ev_kwh_unchanged_with_four_sessions():
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.ems_runner import ShadowRunner

    c = SimpleNamespace(ev_sessions=_few(4))
    now = datetime(2026, 6, 10, 12, 0)
    assert ShadowRunner._learned_ev_kwh(c, now) == 0.0


def test_ac4_day_parts_sum_to_state_from_start_hour_weights():
    sessions = [
        _s(TODAY - timedelta(days=3 + 7 * i), 12.0, hour=h)
        for i, h in enumerate((2, 8, 20, 21))
    ]
    day = TODAY + timedelta(days=4)  # a Sunday, like the sessions
    r = ex.session_expectation_low_confidence(sessions, day, TODAY)
    parts = ex.day_part_kwh(r.kwh, r.start_hour_weights)
    assert list(parts) == ["night", "morning", "afternoon", "evening"]
    assert r.kwh > 0.0
    assert parts["afternoon"] == 0.0
    assert parts["evening"] == pytest.approx(2 * parts["night"], abs=1e-3)
    assert sum(parts.values()) == pytest.approx(round(r.kwh, 2), abs=0.01)


def test_day_part_kwh_unusable_weights_give_none():
    assert ex.day_part_kwh(5.0, ()) is None
    assert ex.day_part_kwh(5.0, (0.0,) * 24) is None


def test_ac6_todays_session_never_feeds_tomorrow():
    sessions = [*_few(3), _s(TODAY, 30.0)]
    tomorrow = TODAY + timedelta(days=1)
    assert ex.sessions_in_window(sessions, tomorrow, TODAY) == 3
    assert ex.sessions_in_window(sessions, TODAY, TODAY) == 3
    only_today = [_s(TODAY, 30.0)] * 3
    r = ex.session_expectation_low_confidence(only_today, tomorrow, TODAY)
    assert r.kwh == 0.0 and r.reason == ex.REASON_FEW_SESSIONS
