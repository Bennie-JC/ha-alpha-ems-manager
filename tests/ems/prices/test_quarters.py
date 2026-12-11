"""Tests for the pure NL market-day quarter model."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.prices.quarters import (
    market_day_of,
    market_day_quarters,
    quarter_index,
    quarters_in_day,
)
from custom_components.alpha_ems_manager.storage import expected_quarters_for

AMS = ZoneInfo("Europe/Amsterdam")


@pytest.mark.parametrize(
    ("day", "count"),
    [
        (date(2026, 3, 29), 92),
        (date(2026, 10, 25), 100),
        (date(2026, 6, 10), 96),
        (date(2027, 3, 28), 92),
        (date(2027, 10, 31), 100),
    ],
)
def test_quarter_counts(day: date, count: int) -> None:
    assert quarters_in_day(day) == count
    assert len(market_day_quarters(day)) == count


def test_autumn_day_has_both_0215_and_the_frank_8_quarter() -> None:
    quarters = market_day_quarters(date(2026, 10, 25))
    assert datetime(2026, 10, 25, 0, 15, tzinfo=UTC) in quarters  # 02:15 CEST
    assert datetime(2026, 10, 25, 1, 15, tzinfo=UTC) in quarters  # 02:15 CET
    assert datetime(2026, 10, 25, 0, 45, tzinfo=UTC) in quarters  # 02:45 CEST


@pytest.mark.parametrize(
    "day", [date(2026, 3, 29), date(2026, 10, 25), date(2026, 6, 10)]
)
def test_quarters_are_strictly_increasing_utc_900s_apart(day: date) -> None:
    quarters = market_day_quarters(day)
    assert all(q.tzinfo is not None and q.utcoffset() == timedelta(0) for q in quarters)
    assert all(b - a == timedelta(seconds=900) for a, b in pairwise(quarters))
    assert quarters[0] == datetime(day.year, day.month, day.day, tzinfo=AMS).astimezone(
        UTC
    )


def test_market_day_of_boundaries() -> None:
    assert market_day_of(datetime(2026, 10, 24, 22, 0, tzinfo=UTC)) == date(
        2026, 10, 25
    )
    assert market_day_of(datetime(2026, 10, 24, 21, 59, tzinfo=UTC)) == date(
        2026, 10, 24
    )
    assert market_day_of(datetime(2026, 10, 25, 23, 0, tzinfo=UTC)) == date(
        2026, 10, 26
    )
    assert market_day_of(datetime(2026, 10, 25, 22, 59, tzinfo=UTC)) == date(
        2026, 10, 25
    )


def test_quarter_index_round_trips_on_every_dst_kind() -> None:
    for day in (date(2026, 3, 29), date(2026, 10, 25), date(2026, 6, 10)):
        for i, start in enumerate(market_day_quarters(day)):
            assert quarter_index(start) == i
            assert quarter_index(start + timedelta(seconds=899)) == i
            assert market_day_of(start) == day


def test_quarter_index_last_quarter_of_autumn_day() -> None:
    assert quarter_index(datetime(2026, 10, 25, 22, 45, tzinfo=UTC)) == 99


def test_naive_instant_is_rejected() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        market_day_of(datetime(2026, 10, 25, 1, 0))
    with pytest.raises(ValueError, match="timezone-aware"):
        quarter_index(datetime(2026, 10, 25, 1, 0))


def test_agrees_with_storage_for_every_day_of_2026_and_2027() -> None:
    day = date(2026, 1, 1)
    while day <= date(2027, 12, 31):
        assert quarters_in_day(day, AMS) == expected_quarters_for(day, AMS), day
        day += timedelta(days=1)
