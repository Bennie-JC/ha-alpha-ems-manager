"""Tests for the price forecaster (published passthrough, out-of-sample, DST)."""

from __future__ import annotations

import math
import random
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.forecast.price import PriceForecaster

AMS = ZoneInfo("Europe/Amsterdam")
STEP = timedelta(minutes=15)


def _base(cls: int, qod: int) -> float:
    shape = 0.25 + 0.08 * math.sin(2 * math.pi * (qod - 24) / 96)
    if qod in range(68, 84):
        shape += 0.10
    return shape * (1.0, 0.8, 0.6)[cls]


def _synthetic(start: datetime, days: int, seed: int = 0) -> dict[datetime, float]:
    """Weekly periodic profile (weekday/Sat/Sun) plus Gaussian noise sd 0.02."""
    rng = random.Random(seed)
    out: dict[datetime, float] = {}
    ts = start
    for _ in range(days * 96):
        local = ts.astimezone(AMS)
        cls = 0 if local.weekday() < 5 else local.weekday() - 4
        qod = local.hour * 4 + local.minute // 15
        out[ts] = _base(cls, qod) + rng.gauss(0, 0.02)
        ts += STEP
    return out


# Monday 2026-01-05 00:00 local (UTC+1): day 29 is a Monday, day 28 a Sunday.
START = datetime(2026, 1, 4, 23, 0, tzinfo=UTC)


def test_published_unchanged_with_zero_spread():
    data = _synthetic(START, 29)
    as_of = START + timedelta(days=28)
    known = dict(data)
    fc = PriceForecaster().extend(known, as_of + timedelta(days=3), as_of, AMS)
    s = fc.series
    assert fc.quality == "ok"
    assert fc.last_published == max(known)
    for i in range(96):
        ts = as_of + i * STEP
        assert s.p10[i] == s.p50[i] == s.p90[i] == known[ts]
    assert len(s.p50) == 3 * 96
    assert s.p90[96] > s.p10[96]


def test_out_of_sample_beats_persistence():
    data = _synthetic(START, 29)
    as_of = START + timedelta(days=28)
    history = {ts: v for ts, v in data.items() if ts < as_of}
    fc = PriceForecaster().extend(history, as_of + timedelta(days=1), as_of, AMS)
    actual = [data[as_of + i * STEP] for i in range(96)]
    naive = [data[as_of + i * STEP - timedelta(days=1)] for i in range(96)]
    mae = sum(abs(a - p) for a, p in zip(actual, fc.series.p50, strict=True)) / 96
    mae_naive = sum(abs(a - p) for a, p in zip(actual, naive, strict=True)) / 96
    assert mae < mae_naive


def test_spread_non_decreasing_in_lead():
    data = _synthetic(START, 28)
    as_of = START + timedelta(days=28)
    fc = PriceForecaster().extend(data, as_of + timedelta(days=3), as_of, AMS)
    s = fc.series
    for q in range(96):
        day1 = s.p90[q] - s.p10[q]
        day2 = s.p90[96 + q] - s.p10[96 + q]
        day3 = s.p90[192 + q] - s.p10[192 + q]
        assert day1 > 0
        assert day2 >= day1
        assert day3 >= day2


def test_causality_other_published_days_do_not_change_model():
    data = _synthetic(START, 29)
    as_of = START + timedelta(days=28)
    horizon = as_of + timedelta(days=4)
    base = dict(data)
    # Published day 29 is the last published day; altering a later published
    # day's quarter before it (here: day 29 first half) must not change day 30+
    # only if it is not the anchor day. Use a longer published window.
    base.update(_synthetic(as_of + timedelta(days=1), 1, seed=5))
    altered = dict(base)
    for i in range(96):
        altered[as_of + i * STEP] += 1.0  # published day 29, not the anchor day
    a = PriceForecaster().extend(base, horizon, as_of, AMS).series
    b = PriceForecaster().extend(altered, horizon, as_of, AMS).series
    assert a.p50[192:] == b.p50[192:]
    assert a.p10[192:] == b.p10[192:]
    assert a.p50[:96] != b.p50[:96]


def test_less_than_seven_days_is_low_quality_flat():
    data = _synthetic(START, 5)
    as_of = START + timedelta(days=4)
    known = {ts: v for ts, v in data.items() if ts < as_of + timedelta(hours=6)}
    fc = PriceForecaster().extend(known, as_of + timedelta(days=2), as_of, AMS)
    assert fc.quality == "low"
    anchor_day = fc.last_published.astimezone(AMS).date()
    vals = [v for ts, v in known.items() if ts.astimezone(AMS).date() == anchor_day]
    mean = sum(vals) / len(vals)
    s = fc.series
    for i in range(24, len(s.p50)):
        assert s.p50[i] == pytest.approx(mean)
        assert s.p10[i] == pytest.approx(mean * 0.5)
        assert s.p90[i] == pytest.approx(mean * 1.5)
    assert s.p50[:24] == tuple(known[as_of + i * STEP] for i in range(24))


@pytest.mark.parametrize(
    ("day", "quarters"), [((2026, 3, 29), 92), ((2026, 10, 25), 100)]
)
def test_dst_day_one_value_per_quarter(day, quarters):
    # History ends at local midnight of the DST day.
    as_of = datetime(*day, tzinfo=AMS)
    hist_start = as_of - timedelta(days=28)
    data = _synthetic(hist_start.astimezone(UTC), 28)
    data = {ts: v for ts, v in data.items() if ts < as_of}
    end = datetime(*day, tzinfo=AMS) + timedelta(days=1)
    end = datetime.combine(end.date(), datetime.min.time(), tzinfo=AMS)
    fc = PriceForecaster().extend(data, end, as_of, AMS)
    s = fc.series
    assert len(s.p50) == quarters
    assert fc.quality == "ok"
    stamps = [s.start.astimezone(UTC) + i * STEP for i in range(len(s.p50))]
    assert len(set(stamps)) == quarters
    assert stamps[-1] + STEP == end.astimezone(UTC)


def test_requires_aware_and_known():
    with pytest.raises(ValueError, match=r"empty|aware"):
        PriceForecaster().extend({}, START + timedelta(days=1), START, AMS)
    with pytest.raises(ValueError, match=r"empty|aware"):
        PriceForecaster().extend({START: 0.1}, datetime(2026, 1, 6), START, AMS)
