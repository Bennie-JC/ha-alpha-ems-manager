"""Dutch public holiday table for the load forecast."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from custom_components.alpha_ems_manager.const import (
    DAY_TYPE_WEEKDAY,
    DAY_TYPE_WEEKEND,
)
from custom_components.alpha_ems_manager.ems.forecast.holidays import (
    easter_sunday,
    holiday_name_of,
    is_dutch_public_holiday,
)
from custom_components.alpha_ems_manager.forecast import collect_forecast_inputs
from custom_components.alpha_ems_manager.storage import day_type_of

from ...synthetic import history

HOLIDAYS = {
    2026: {
        date(2026, 1, 1): "New Year's Day",
        date(2026, 4, 5): "Easter Sunday",
        date(2026, 4, 6): "Easter Monday",
        date(2026, 4, 27): "King's Day",
        date(2026, 5, 5): "Liberation Day",
        date(2026, 5, 14): "Ascension Day",
        date(2026, 5, 24): "Whit Sunday",
        date(2026, 5, 25): "Whit Monday",
        date(2026, 12, 25): "Christmas Day",
        date(2026, 12, 26): "Boxing Day",
    },
    # 27 April 2027 is a Tuesday; 27 April 2025 was a Sunday (moved to 26th).
    2027: {
        date(2027, 1, 1): "New Year's Day",
        date(2027, 3, 28): "Easter Sunday",
        date(2027, 3, 29): "Easter Monday",
        date(2027, 4, 27): "King's Day",
        date(2027, 5, 5): "Liberation Day",
        date(2027, 5, 6): "Ascension Day",
        date(2027, 5, 16): "Whit Sunday",
        date(2027, 5, 17): "Whit Monday",
        date(2027, 12, 25): "Christmas Day",
        date(2027, 12, 26): "Boxing Day",
    },
    2025: {
        date(2025, 1, 1): "New Year's Day",
        date(2025, 4, 20): "Easter Sunday",
        date(2025, 4, 21): "Easter Monday",
        date(2025, 4, 26): "King's Day",
        date(2025, 5, 5): "Liberation Day",
        date(2025, 5, 29): "Ascension Day",
        date(2025, 6, 8): "Whit Sunday",
        date(2025, 6, 9): "Whit Monday",
        date(2025, 12, 25): "Christmas Day",
        date(2025, 12, 26): "Boxing Day",
    },
}


def _year_days(year: int):
    day = date(year, 1, 1)
    while day.year == year:
        yield day
        day += timedelta(days=1)


@pytest.mark.parametrize("year", sorted(HOLIDAYS))
def test_holiday_table_is_exact(year: int) -> None:
    found = {d: holiday_name_of(d) for d in _year_days(year) if holiday_name_of(d)}
    assert found == HOLIDAYS[year]
    assert all(is_dutch_public_holiday(d) for d in HOLIDAYS[year])


def test_kings_day_moves_when_27_april_is_a_sunday() -> None:
    assert date(2025, 4, 27).weekday() == 6
    assert holiday_name_of(date(2025, 4, 27)) is None
    assert holiday_name_of(date(2025, 4, 26)) == "King's Day"


@pytest.mark.parametrize("day", [date(2026, 4, 3), date(2027, 3, 26)])
def test_good_friday_is_not_a_holiday(day: date) -> None:
    assert easter_sunday(day.year) - day == timedelta(days=2)
    assert not is_dutch_public_holiday(day)


@pytest.mark.parametrize("year", [2026, 2027])
@pytest.mark.parametrize(("month", "dom"), [(12, 25), (12, 26), (1, 1)])
def test_day_type_of_is_weekend_on_christmas_boxing_and_new_year(
    year: int, month: int, dom: int
) -> None:
    assert day_type_of(date(year, month, dom)) == DAY_TYPE_WEEKEND


@pytest.mark.parametrize("year", [2026, 2027])
def test_day_type_of_unchanged_on_non_holidays(year: int) -> None:
    for day in _year_days(year):
        if is_dutch_public_holiday(day):
            assert day_type_of(day) == DAY_TYPE_WEEKEND
        else:
            expected = DAY_TYPE_WEEKEND if day.weekday() >= 5 else DAY_TYPE_WEEKDAY
            assert day_type_of(day) == expected


def test_a_past_holiday_record_counts_as_weekend_history() -> None:
    assert date(2026, 12, 25).weekday() == 4
    records = history(date(2026, 12, 26), 1, 7.0)
    assert records[0].day == date(2026, 12, 25)
    assert records[0].day_type == DAY_TYPE_WEEKEND
    inputs = collect_forecast_inputs(records, date(2026, 12, 26))
    assert {obs[1] for obs in inputs.buckets[0]} == {DAY_TYPE_WEEKEND}
