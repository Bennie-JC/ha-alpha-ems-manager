"""EV expectation per day: plan, need, reliable pattern, else 0."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from custom_components.alpha_ems_manager.ems.ev import expectation as ex
from custom_components.alpha_ems_manager.ems.ev.need import EvNeed

TZ = ZoneInfo("Europe/Amsterdam")
TODAY = date(2026, 6, 10)  # Wednesday
TOMORROW = TODAY + timedelta(days=1)


def _local(d: date, h: int = 0) -> datetime:
    return datetime(d.year, d.month, d.day, h, tzinfo=TZ)


def _run(**kw):
    return ex.expected_ev_kwh(day=TOMORROW, today=TODAY, tz=TZ, **kw)


def _weekly(day: date, kwhs: list[float]) -> dict[date, float]:
    return {day - timedelta(days=7 * (i + 1)): v for i, v in enumerate(kwhs)}


def test_plan_gives_planned_kwh():
    kw = [0.0] * 96
    kw[8:16] = [4.0] * 8  # 8 quarters of 4 kW = 8 kWh
    r = _run(plan_start=_local(TOMORROW), plan_kw=kw)
    assert (r.kwh, r.source, r.reason) == (8.0, "plan", "planned")
    assert r.reliability_percent is None


def test_plan_starting_today_counts_only_tomorrow_quarters():
    kw = [2.0] * 192  # today and tomorrow, 2 kW each quarter
    r = _run(plan_start=_local(TODAY), plan_kw=kw)
    assert r.kwh == 48.0 and r.source == "plan"


def test_need_with_departure_tomorrow():
    r = _run(
        need=EvNeed(20.0, "soc", "ok"),
        departure=_local(TOMORROW, 7),
    )
    assert (r.kwh, r.source) == (20.0, "need")


def test_need_ignored_when_departure_other_day():
    r = _run(
        need=EvNeed(20.0, "soc", "ok"),
        departure=_local(TOMORROW + timedelta(days=1), 7),
    )
    assert (r.kwh, r.source, r.reason) == (0.0, "none", "pattern_unreliable")


def test_plan_wins_over_need():
    r = _run(
        plan_start=_local(TOMORROW),
        plan_kw=[1.0] * 4,
        need=EvNeed(20.0, "soc", "ok"),
        departure=_local(TOMORROW, 7),
    )
    assert (r.kwh, r.source) == (1.0, "plan")


def test_nothing_gives_zero_unreliable():
    r = _run()
    assert (r.kwh, r.source, r.reason) == (0.0, "none", "pattern_unreliable")


def test_session_today_does_not_feed_tomorrow():
    # Plan covers only today; history holds today's session.
    r = _run(
        plan_start=_local(TODAY),
        plan_kw=[5.0] * 48,
        history={TODAY: 12.0},
    )
    assert (r.kwh, r.source) == (0.0, "none")


def test_today_excluded_from_pattern_when_target_is_a_week_ahead():
    day = TODAY + timedelta(days=7)  # same weekday as today
    hist = _weekly(day, [10.0] * 5)  # 4 past weeks + today would be the 6th
    hist[TODAY] = 10.0
    r = ex.expected_ev_kwh(day=day, today=TODAY, tz=TZ, history=hist)
    assert r.source == "none"


def test_weekly_charger_passes_gate():
    hist = _weekly(TOMORROW, [10, 11, 9, 10, 12, 10, 11, 9])
    r = _run(history=hist)
    assert r.source == "pattern" and r.reason == "reliable_pattern"
    assert abs(r.kwh - 10.25) < 1e-9
    assert r.reliability_percent is not None and r.reliability_percent >= 65


def test_one_off_session_fails_gate():
    r = _run(history={TOMORROW - timedelta(days=7): 15.0})
    assert (r.kwh, r.source, r.reason) == (0.0, "none", "pattern_unreliable")


def test_erratic_sessions_fail_gate():
    hist = _weekly(TOMORROW, [2, 20, 3, 25, 2, 18, 4, 22])
    r = _run(history=hist)
    assert (r.kwh, r.source, r.reason) == (0.0, "none", "pattern_unreliable")


def test_old_days_outside_window_ignored():
    hist = {TOMORROW - timedelta(days=7 * (i + 9)): 10.0 for i in range(8)}
    assert _run(history=hist).source == "none"


def test_other_weekdays_ignored():
    hist = {TOMORROW - timedelta(days=i + 1): 10.0 for i in range(56)}
    hist = {d: v for d, v in hist.items() if d.weekday() != TOMORROW.weekday()}
    assert _run(history=hist).source == "none"


def test_bad_values_do_not_raise():
    r = _run(plan_start=_local(TOMORROW), plan_kw=[float("nan"), "x", None, -1.0])
    assert r.kwh == 0.0
    r = _run(history={TOMORROW - timedelta(days=7): float("nan")})
    assert r.source == "none"


def test_dst_quarter_counts():
    for day, quarters in ((date(2026, 3, 29), 92), (date(2026, 10, 25), 100)):
        start, end = ex._day_bounds(day, TZ)
        assert (end - start) / timedelta(minutes=15) == quarters
        prev = _local(day - timedelta(days=1)).astimezone(UTC)
        r = ex.expected_ev_kwh(
            day=day,
            today=day - timedelta(days=1),
            tz=TZ,
            plan_start=prev,
            plan_kw=[4.0] * 300,
        )
        assert r.kwh == quarters  # 4 kW * 0.25 h per quarter
