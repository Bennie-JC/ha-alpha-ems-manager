"""Option ``holiday_period_day_type``: year-end period as its own day type (#5297)."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from custom_components.alpha_ems_manager.const import (
    DAY_TYPE_HOLIDAY_PERIOD,
    DAY_TYPE_WEEKDAY,
    DAY_TYPE_WEEKEND,
    MIN_DAYS_FOR_DAY_TYPE,
)
from custom_components.alpha_ems_manager.forecast import (
    _day_type_reason,
    build_forecast,
    collect_forecast_inputs,
)
from custom_components.alpha_ems_manager.forecast_history import baseline_definition
from custom_components.alpha_ems_manager.storage import day_type_of

from .synthetic import TZ, flat_day

NORMAL_KWH = 24.0
PERIOD_KWH = 15.0
PERIOD_DAYS = [date(2026, 12, d) for d in range(24, 32)] + [date(2027, 1, 1)]


def _year_days(year: int):
    day = date(year, 1, 1)
    while day.year == year:
        yield day
        day += timedelta(days=1)


@pytest.mark.parametrize("year", [2026, 2027])
def test_option_off_day_types_identical_to_today(year: int) -> None:
    for day in _year_days(year):
        legacy = (
            DAY_TYPE_WEEKEND
            if day.weekday() >= 5 or day_type_of(day) == DAY_TYPE_WEEKEND
            else DAY_TYPE_WEEKDAY
        )
        assert day_type_of(day) == legacy
        assert day_type_of(day, False) == day_type_of(day)
        assert day_type_of(day) != DAY_TYPE_HOLIDAY_PERIOD


@pytest.mark.parametrize("year", [2026, 2027])
def test_option_on_changes_only_the_period_days(year: int) -> None:
    for day in _year_days(year):
        in_period = (day.month == 12 and day.day >= 24) or (day.month, day.day) == (
            1,
            1,
        )
        if in_period:
            assert day_type_of(day, True) == DAY_TYPE_HOLIDAY_PERIOD
        else:
            assert day_type_of(day, True) == day_type_of(day)


def test_period_type_for_exactly_the_nine_days() -> None:
    for day in PERIOD_DAYS:
        assert day_type_of(day, True) == DAY_TYPE_HOLIDAY_PERIOD
    assert day_type_of(date(2026, 12, 23), True) != DAY_TYPE_HOLIDAY_PERIOD
    assert day_type_of(date(2027, 1, 2), True) != DAY_TYPE_HOLIDAY_PERIOD


def test_day_type_reason() -> None:
    assert _day_type_reason(date(2026, 12, 25), True) == "Christmas Day"
    assert _day_type_reason(date(2026, 12, 26), True) == "Boxing Day"
    assert _day_type_reason(date(2027, 1, 1), True) == "New Year's Day"
    for day in (date(2026, 12, 24), *[date(2026, 12, d) for d in range(27, 32)]):
        assert _day_type_reason(day, True) == "holiday_period"
        assert _day_type_reason(day) in ("weekday", "weekend")
    assert _day_type_reason(date(2026, 12, 25)) == "Christmas Day"


def test_record_typing_follows_the_switch() -> None:
    record = flat_day(date(2026, 12, 29), 10.0, tz=TZ)
    assert record.day_type == DAY_TYPE_WEEKDAY
    assert record.day_type_with(False) == DAY_TYPE_WEEKDAY
    assert record.day_type_with(True) == DAY_TYPE_HOLIDAY_PERIOD
    inputs = collect_forecast_inputs([record], date(2026, 12, 30), (), True)
    assert {obs[1] for obs in inputs.buckets[0]} == {DAY_TYPE_HOLIDAY_PERIOD}
    inputs = collect_forecast_inputs([record], date(2026, 12, 30))
    assert {obs[1] for obs in inputs.buckets[0]} == {DAY_TYPE_WEEKDAY}


# Previous period 24-12-2025 to 1-1-2026 as history.
PREV_PERIOD = [date(2025, 12, d) for d in range(24, 32)] + [date(2026, 1, 1)]


@pytest.mark.parametrize(
    "target", [date(2026, 12, 24), date(2026, 12, 29), date(2027, 12, 27)]
)
def test_period_history_drives_period_targets(target: date) -> None:
    """Off: ~24 (bias +60 %); on with >=2 period days: ~15 (AC-3, AC-7)."""
    # History: ordinary days all through 2026 up to 22 Dec except the period of
    # the previous year, which sits inside the retained window as a block of
    # 15 kWh days at the end of the history (reference right after it).
    reference = date(2026, 1, 3)
    # 25-28 Dec 2025 are weekend-typed without the option, so a weekday target
    # is predicted from ordinary weekdays (24 kWh) when the option is off.
    records = [flat_day(date(2025, 12, d), PERIOD_KWH, tz=TZ) for d in range(25, 29)]
    for o in range(13, 41):
        records.append(flat_day(reference - timedelta(days=o), NORMAL_KWH, tz=TZ))
    off = build_forecast(records, reference, target, TZ)
    on = build_forecast(records, reference, target, TZ, None, True)
    # Off: the typed history holds no weekday period day, so the forecast stays
    # near the ordinary level (a +30 % or more bias against the period level).
    assert off.total_kwh > 19.0
    assert (off.total_kwh - PERIOD_KWH) / PERIOD_KWH > 0.3
    assert on.day_type == DAY_TYPE_HOLIDAY_PERIOD
    assert not on.day_type_pooled
    assert on.total_kwh == pytest.approx(PERIOD_KWH, rel=0.05)


def test_christmas_target_ignores_ordinary_weekends() -> None:
    """25-12 is weekend today; with the option it learns from period days only."""
    reference = date(2026, 1, 3)
    records = [
        flat_day(date(2025, 12, 25), PERIOD_KWH, tz=TZ),
        flat_day(date(2025, 12, 26), PERIOD_KWH, tz=TZ),
    ]
    for o in range(13, 42):
        records.append(flat_day(reference - timedelta(days=o), NORMAL_KWH, tz=TZ))
    target = date(2026, 12, 25)
    off = build_forecast(records, reference, target, TZ)
    on = build_forecast(records, reference, target, TZ, None, True)
    assert off.total_kwh > on.total_kwh + 4.0
    assert on.total_kwh == pytest.approx(PERIOD_KWH, rel=0.05)


def test_no_period_history_equals_the_option_off_forecast() -> None:
    """AC-4: no period history -> pooled fallback -> identical to off."""
    reference = date(2026, 12, 20)
    records = [
        flat_day(reference - timedelta(days=o), NORMAL_KWH, tz=TZ) for o in range(1, 30)
    ]
    for target in (date(2026, 12, 25), date(2026, 12, 28)):
        off = build_forecast(records, reference, target, TZ)
        on = build_forecast(records, reference, target, TZ, None, True)
        assert on.day_type_pooled
        assert on.intervals == off.intervals
        assert on.source_days == off.source_days or on.day_type_pooled


def test_fewer_than_min_days_pools_all_days() -> None:
    """One period day (< MIN_DAYS_FOR_DAY_TYPE) -> pooled, not typed."""
    assert MIN_DAYS_FOR_DAY_TYPE == 2
    reference = date(2026, 1, 3)
    records = [flat_day(date(2026, 1, 1), PERIOD_KWH, tz=TZ)]
    for o in range(13, 42):
        records.append(flat_day(reference - timedelta(days=o), NORMAL_KWH, tz=TZ))
    on = build_forecast(records, reference, date(2026, 12, 28), TZ, None, True)
    assert on.day_type_pooled
    assert on.available
    assert PERIOD_KWH < on.total_kwh < NORMAL_KWH


def test_window_below_min_observations_is_dropped() -> None:
    """Two period days exist but only one is inside a window: that window is None."""
    from custom_components.alpha_ems_manager.forecast import _mean

    obs = [(1, DAY_TYPE_HOLIDAY_PERIOD, 1.0), (2, DAY_TYPE_WEEKDAY, 5.0)]
    assert _mean(obs, 7, DAY_TYPE_HOLIDAY_PERIOD) is None
    assert _mean(obs, 7, None) == 3.0


def test_baseline_definition_is_independent_of_the_option() -> None:
    assert baseline_definition(None) == "none"
    assert baseline_definition("sensor.ev") == "ev:sensor.ev"
    assert baseline_definition("sensor.ev", {"airco"}) == "ev:sensor.ev+airco"
