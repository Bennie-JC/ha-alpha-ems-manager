"""Learned hot-water draw profile per quarter (issue #3860). Synthetic data only."""

from __future__ import annotations

from datetime import UTC, date, timedelta
from types import SimpleNamespace

import pytest
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import (
    BOILER_DAILY_DRAW_KWH_TH,
    CONF_BOILER_PLANNING_ENABLED,
    CONF_BOILER_TEMPERATURE_ENTITY,
)
from custom_components.alpha_ems_manager.diagnostics import _boiler_plan_report
from custom_components.alpha_ems_manager.ems.assets.boiler_legionella import (
    LegionellaTracker,
)
from custom_components.alpha_ems_manager.ems.forecast.boiler_draw_profile import (
    MIN_PROFILE_DAYS,
    SOURCE_FLAT,
    SOURCE_LEARNED,
    build_draw_profile,
)
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.storage import DayRecord
from tests.test_ems_shadow_runner import NOW, TZ

TANK = "sensor.tank"
OPTIONS = {CONF_BOILER_PLANNING_ENABLED: True, CONF_BOILER_TEMPERATURE_ENTITY: TANK}
FIRST = date(2026, 12, 1)


def _record(day: date, hot: dict[int, float], fill: float = 0.0) -> DayRecord:
    series = [hot.get(i, fill) for i in range(96)]
    return DayRecord(
        day=day, tz_key="UTC", interval_count=96, role_kwh={"boiler": series}
    )


def _days(n: int, hot=None, start: date = FIRST) -> list[DayRecord]:
    hot = {28: 0.6, 29: 0.9, 30: 0.6, 72: 0.4} if hot is None else hot
    return [_record(start + timedelta(days=i), hot) for i in range(n)]


def test_ac1_profile_sums_to_daily_draw_and_is_not_flat():
    profile = build_draw_profile(_days(10), 7.3)
    assert profile.source == SOURCE_LEARNED
    assert profile.days_used == 10
    assert sum(profile.draw) == pytest.approx(7.3)
    assert max(profile.draw) > 7.3 / 96 * 3
    assert min(profile.draw) >= 0


def test_ac1_smoothing_spreads_a_single_spike_over_three_hours():
    profile = build_draw_profile(_days(8, {40: 1.0}), 5.0)
    nonzero = [i for i, v in enumerate(profile.draw) if v > 0]
    assert len(nonzero) == 12
    assert 40 in nonzero


def test_ac2_fewer_than_seven_complete_days_is_flat():
    profile = build_draw_profile(_days(MIN_PROFILE_DAYS - 1), 6.0)
    assert profile.source == SOURCE_FLAT
    assert profile.draw == (6.0 / 96,) * 96
    assert build_draw_profile(_days(MIN_PROFILE_DAYS), 6.0).source == SOURCE_LEARNED


def test_ac2_incomplete_days_do_not_count():
    days = _days(7)
    days[0].role_kwh["boiler"][:50] = [None] * 50
    profile = build_draw_profile(days, 6.0)
    assert profile.source == SOURCE_FLAT
    assert profile.days_used == 6


def test_ac3_legionella_days_are_excluded():
    days = _days(9)
    spike = days[0].day
    days[0].role_kwh["boiler"] = [5.0] * 96  # run day: heating all day long
    with_skip = build_draw_profile(days, 6.0, skip_days={spike})
    clean = build_draw_profile(_days(9)[1:], 6.0)
    assert with_skip.days_used == 8
    assert with_skip.draw == pytest.approx(clean.draw)
    assert build_draw_profile(days, 6.0).draw != pytest.approx(clean.draw)
    # Dropping the window day below the minimum falls back to flat.
    assert build_draw_profile(_days(7), 6.0, skip_days={FIRST}).source == SOURCE_FLAT


def test_no_daily_draw_or_zero_history_is_flat():
    assert build_draw_profile(_days(10), 0.0).draw == (0.0,) * 96
    assert build_draw_profile(_days(10, {}), 6.0).source == SOURCE_FLAT


# --- through the real call site -------------------------------------------


def _coord(tracker=None):
    return SimpleNamespace(
        hass=SimpleNamespace(
            states=SimpleNamespace(
                get=lambda eid: (
                    SimpleNamespace(state="50.0", attributes={})
                    if eid == TANK
                    else None
                )
            )
        ),
        config=SimpleNamespace(boiler_kwh_day_override=2.5),
        ems_learned=LearnedState(extra={}),
        legionella_tracker=tracker or LegionellaTracker(),
    )


@pytest.fixture(autouse=True)
def _zone():
    dt_util.set_default_time_zone(TZ)
    yield
    dt_util.set_default_time_zone(UTC)


def _use(monkeypatch, days):
    monkeypatch.setattr(ems_runner, "learned_days", lambda coord, before=None: days)


def test_ac4_boiler_from_options_draw_is_not_flat(monkeypatch):
    _use(monkeypatch, _days(10))
    inputs = ems_runner.boiler_from_options(_coord(), OPTIONS, 96, NOW)
    assert inputs is not None
    assert len(set(inputs.draw_kwh_th)) > 1
    # One day sums to the learned daily draw (the override of 2.5 kWh/day).
    flat = ems_runner.boiler_from_options(_coord(), OPTIONS, 96, NOW)
    assert sum(flat.draw_kwh_th) == pytest.approx(sum(inputs.draw_kwh_th))
    assert sum(inputs.draw_kwh_th) != pytest.approx(BOILER_DAILY_DRAW_KWH_TH)


def test_ac4_draw_follows_the_clock_of_the_horizon_start(monkeypatch):
    _use(monkeypatch, _days(10))
    a = ems_runner.boiler_from_options(_coord(), OPTIONS, 96, NOW)
    later = NOW + timedelta(hours=3)
    b = ems_runner.boiler_from_options(_coord(), OPTIONS, 96, later)
    assert b.draw_kwh_th[:84] == pytest.approx(a.draw_kwh_th[12:])


def test_ac4_thin_history_keeps_the_flat_draw(monkeypatch):
    _use(monkeypatch, _days(3))
    inputs = ems_runner.boiler_from_options(_coord(), OPTIONS, 96, NOW)
    assert len(set(inputs.draw_kwh_th)) == 1


def test_ac4_store_failure_keeps_the_flat_draw(monkeypatch):
    def boom(coord, before=None):
        raise RuntimeError("no store")

    monkeypatch.setattr(ems_runner, "learned_days", boom)
    inputs = ems_runner.boiler_from_options(_coord(), OPTIONS, 96, NOW)
    assert len(set(inputs.draw_kwh_th)) == 1


def test_ac3_runner_skips_tracker_window_days(monkeypatch):
    days = _days(9)
    days[0].role_kwh["boiler"] = [5.0] * 96
    tracker = LegionellaTracker()
    start = days[0].day
    tracker.windows = [
        {
            "start": f"{start}T01:00:00+00:00",
            "end": f"{start}T05:00:00+00:00",
        }
    ]
    _use(monkeypatch, days)
    skipped = ems_runner.boiler_from_options(_coord(tracker), OPTIONS, 96, NOW)
    clean = _days(9)[1:]
    _use(monkeypatch, clean)
    expected = ems_runner.boiler_from_options(_coord(), OPTIONS, 96, NOW)
    assert skipped.draw_kwh_th == pytest.approx(expected.draw_kwh_th)


def test_ac5_diagnostics_show_source_learned_or_flat(monkeypatch):
    _use(monkeypatch, _days(10))
    ems_runner.boiler_from_options(_coord(), OPTIONS, 96, NOW)
    block = _boiler_plan_report(_coord())["draw_profile"]
    assert block["source"] == "learned"
    assert block["days_used"] == 10
    _use(monkeypatch, _days(2))
    ems_runner.boiler_from_options(_coord(), OPTIONS, 96, NOW)
    block = _boiler_plan_report(_coord())["draw_profile"]
    assert block["source"] == "flat"
    assert "entity" not in str(block)


def _weekend_series(n_weeks: int = 6) -> list[DayRecord]:
    """Weekend days draw in the morning (slot 40), workdays at slot 28."""
    days = []
    for i in range(n_weeks * 7):
        day = date(2026, 11, 2) + timedelta(days=i)  # a Monday
        hot = {40: 1.0} if day.weekday() >= 5 else {28: 0.5}
        days.append(_record(day, hot))
    return days


def test_ac1_weekend_and_workday_use_different_profiles():
    days = _weekend_series()
    sat, mon = date(2026, 12, 19), date(2026, 12, 21)
    weekend = build_draw_profile(days, 6.0, plan_day=sat)
    workday = build_draw_profile(days, 6.0, plan_day=mon)
    assert (weekend.day_type, workday.day_type) == ("weekend", "workday")
    assert weekend.days_used == 12 and workday.days_used == 30
    assert weekend.draw != workday.draw
    assert weekend.draw[42] > workday.draw[42]
    assert weekend.draw[30] < workday.draw[30]
    assert sum(weekend.draw) == pytest.approx(6.0)
    assert sum(workday.draw) == pytest.approx(6.0)


def test_ac2_too_few_day_type_days_falls_back_to_pooled_exactly():
    # 9 days from Monday: only 2 weekend days, below the per-type minimum.
    days = _weekend_series()[:9]
    sat = date(2026, 11, 7)
    pooled = build_draw_profile(days, 6.0)
    typed = build_draw_profile(days, 6.0, plan_day=sat)
    assert typed.day_type == "pooled"
    assert typed.draw == pooled.draw
    assert typed.days_used == pooled.days_used == 9


def test_ac2_runner_summary_reports_day_type(monkeypatch):
    days = _weekend_series()
    monkeypatch.setattr(ems_runner, "learned_days", lambda *a, **k: days)
    from datetime import datetime

    sat = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
    ems_runner._boiler_draw_profile(SimpleNamespace(), 6.0, sat)
    assert ems_runner.boiler_draw_profile_summary()["day_type"] == "weekend"
    ems_runner._boiler_draw_profile(SimpleNamespace(), 6.0, sat + timedelta(days=2))
    assert ems_runner.boiler_draw_profile_summary()["day_type"] == "workday"


def test_ac1_draw_vector_picks_the_day_type_per_step_across_midnight(monkeypatch):
    """Friday 22:00 local: the Saturday quarters use the weekend profile."""
    from datetime import datetime

    days = _weekend_series()
    _use(monkeypatch, days)

    def expected(start, first_kind, second_kind):
        got = ems_runner.boiler_from_options(_coord(), OPTIONS, 96, start).draw_kwh_th
        # The runner's own daily draw (learned basis), read from its summary.
        daily = ems_runner.boiler_draw_profile_summary()["daily_draw_kwh_th"]
        profiles = {
            "weekend": build_draw_profile(days, daily, plan_day=date(2026, 12, 19)),
            "workday": build_draw_profile(days, daily, plan_day=date(2026, 12, 21)),
        }
        assert profiles["weekend"].draw != profiles["workday"].draw
        slot0 = 22 * 4
        for i in range(96):
            kind = first_kind if i < 8 else second_kind  # 8 quarters to midnight
            assert got[i] == pytest.approx(
                profiles[kind].draw[(slot0 + i) % 96], abs=1e-3
            ), i

    expected(datetime(2026, 12, 18, 22, 0, tzinfo=TZ), "workday", "weekend")
    expected(datetime(2026, 12, 20, 22, 0, tzinfo=TZ), "weekend", "workday")
