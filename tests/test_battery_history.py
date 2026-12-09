"""Tests for the DayRecord -> QuarterSample mapper (synthetic records only)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.battery_history import (
    IDLE_NET_KWH,
    samples_from_records,
)
from custom_components.alpha_ems_manager.storage import DayRecord

TZ = "Europe/Amsterdam"


def _record(day, n, **over):
    base = {
        "measured": [0.1] * n,
        "soc": [50.0] * n,
        "pv": [0.0] * n,
        "grid_import": [0.1] * n,
        "grid_export": [0.0] * n,
    }
    base.update(over)
    return DayRecord(day=day, tz_key=TZ, interval_count=n, **base)


def test_energy_balance_and_percent_conversion():
    rec = _record(
        date(2027, 1, 5),
        4,
        measured=[0.5, 0.5, 0.1, 0.1],
        pv=[0.0, 0.0, 0.0, 0.0],
        grid_import=[0.0, 1.5, 0.1, 0.1],
        grid_export=[0.0, 0.0, 0.0, 0.0],
        soc=[40.0, 50.0, 50.0, 50.0],
    )
    s = samples_from_records([rec], 10.0)
    assert [x.soc_kwh for x in s] == [4.0, 5.0, 5.0, 5.0]
    assert (s[0].charge_ac_kwh, s[0].discharge_ac_kwh) == (0.0, 0.5)
    assert (s[1].charge_ac_kwh, s[1].discharge_ac_kwh) == (1.0, 0.0)
    assert s[0].start == datetime(2027, 1, 4, 23, 0, tzinfo=UTC)
    assert s[1].start - s[0].start == timedelta(minutes=15)
    assert [x.idle for x in s] == [False, False, True, True]
    assert IDLE_NET_KWH == 0.025


@pytest.mark.parametrize(
    "field", ["measured", "soc", "pv", "grid_import", "grid_export"]
)
def test_quarter_with_a_missing_series_is_dropped(field):
    rec = _record(date(2027, 1, 5), 4)
    getattr(rec, field)[1] = None
    s = samples_from_records([rec], 10.0)
    assert len(s) == 3
    starts = {x.start for x in s}
    assert datetime(2027, 1, 4, 23, 15, tzinfo=UTC) not in starts


def test_idle_needs_soc_at_both_ends():
    rec = _record(date(2027, 1, 5), 3, soc=[None, 50.0, 50.0])
    assert [x.idle for x in samples_from_records([rec], 10.0)] == [False, True]


@pytest.mark.parametrize(
    ("day", "n"), [(date(2027, 3, 28), 92), (date(2027, 10, 31), 100)]
)
def test_dst_days_use_their_real_length(day, n):
    s = samples_from_records([_record(day, n)], 10.0)
    assert len(s) == n
    assert s[-1].start + timedelta(minutes=15) - s[0].start == timedelta(minutes=15 * n)


def test_consecutive_days_are_gapless_and_unknown_tz_is_skipped():
    a, b = _record(date(2027, 1, 5), 96), _record(date(2027, 1, 6), 96)
    s = samples_from_records([b, a], 10.0)
    assert s[96].start - s[95].start == timedelta(minutes=15)
    assert s[96].idle  # soc known across midnight
    bad = DayRecord(day=date(2027, 1, 7), tz_key="Nope/Nowhere")
    assert len(samples_from_records([a, bad], 10.0)) == 96
