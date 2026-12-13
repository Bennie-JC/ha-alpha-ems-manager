"""Next departure from a per-weekday table."""

from __future__ import annotations

from datetime import datetime, time
from zoneinfo import ZoneInfo

from custom_components.alpha_ems_manager.ems.ev.departure import next_departure

TZ = ZoneInfo("Europe/Amsterdam")


def test_same_day_departure():
    now = datetime(2026, 3, 2, 6, 0, tzinfo=TZ)  # Monday
    assert next_departure(now, {0: time(7, 30)}) == 6


def test_weekday_without_time_is_skipped():
    now = datetime(2026, 3, 2, 6, 0, tzinfo=TZ)  # Monday
    assert (
        next_departure(now, {0: None, 1: None, 2: time(6, 0)}, steps=500) == 48 * 4 + 0
    )


def test_day_rollover_after_departure_passed():
    now = datetime(2026, 3, 2, 8, 0, tzinfo=TZ)  # Monday, past 07:30
    assert next_departure(now, {0: time(7, 30), 1: time(7, 30)}) == 94


def test_same_weekday_next_week():
    now = datetime(2026, 3, 2, 8, 0, tzinfo=TZ)
    assert next_departure(now, {0: time(7, 30)}, steps=1000) == 7 * 96 - 2


def test_empty_table_and_naive_now():
    assert next_departure(datetime(2026, 3, 2, 8, 0, tzinfo=TZ), {}) is None
    assert next_departure(datetime(2026, 3, 2, 8, 0), {0: time(9, 0)}) is None


def test_dst_spring_forward_one_hour_less():
    now = datetime(2026, 3, 28, 22, 0, tzinfo=TZ)  # Saturday, DST starts 29th
    # 22:00 -> 07:00 next local day is 8 real hours = 32 steps.
    assert next_departure(now, {6: time(7, 0)}) == 32


def test_dst_fall_back_one_hour_more():
    now = datetime(2026, 10, 24, 22, 0, tzinfo=TZ)  # Saturday, DST ends 25th
    assert next_departure(now, {6: time(7, 0)}) == 40


def test_clamped_to_horizon():
    now = datetime(2026, 3, 2, 8, 0, tzinfo=TZ)
    assert next_departure(now, {4: time(8, 0)}, steps=96) == 96
