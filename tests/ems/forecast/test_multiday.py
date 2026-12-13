# ruff: noqa: PT011
"""Tests for the coarse multi-day PV extension."""

from __future__ import annotations

import ast
import dataclasses
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.forecast import multiday
from custom_components.alpha_ems_manager.ems.forecast.multiday import (
    CoarseForecastSeries,
    day_kind,
    day_type_load_profile,
    extend_days,
    extend_load_days,
)
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries

TZ = ZoneInfo("Europe/Brussels")
ISSUED = datetime(2026, 6, 1, 6, 0, tzinfo=UTC)
DAY = date(2026, 6, 3)


def _run(totals=(8.0, 2.0), day=DAY):
    return extend_days(TZ, ISSUED, day, len(totals), list(totals))


def _local_hours(res):
    s = res.series
    return [
        (
            s.start + i * timedelta(minutes=15, seconds=0) + timedelta(minutes=7.5)
        ).astimezone(TZ)
        for i in range(len(s.p50))
    ]


def test_p50_daily_sums_match_the_totals():
    res = _run()
    p50 = res.series.p50
    assert len(p50) == 192
    assert sum(p50[:96]) == pytest.approx(8.0, abs=1e-9)
    assert sum(p50[96:]) == pytest.approx(2.0, abs=1e-9)


def test_band_ordering_and_series_validity():
    s = _run().series
    assert isinstance(s, ForecastSeries)
    assert s.step_minutes == 15
    assert all(a <= b <= c for a, b, c in zip(s.p10, s.p50, s.p90, strict=True))


def test_band_widens_with_lead():
    s = _run((5.0, 5.0)).series
    for i in range(96):
        assert s.p10[i] == pytest.approx(0.70 * s.p50[i])
        assert s.p90[i] == pytest.approx(1.30 * s.p50[i])
    for i in range(96, 192):
        assert s.p10[i] == pytest.approx(0.60 * s.p50[i])
        assert s.p90[i] == pytest.approx(1.40 * s.p50[i])
    width2 = (s.p90[48] - s.p10[48]) / s.p50[48]
    width3 = (s.p90[144] - s.p10[144]) / s.p50[144]
    assert width3 > width2


def test_no_data_outside_daylight():
    res = _run()
    s = res.series
    for t, lo, mid, hi in zip(_local_hours(res), s.p10, s.p50, s.p90, strict=True):
        h = t.hour + t.minute / 60
        if not 7.0 <= h < 19.0:
            assert lo == mid == hi == 0.0
    assert max(s.p50) > 0


def test_zero_negative_and_empty_totals():
    s = _run((0.0, 3.0)).series
    assert set(s.p10[:96]) | set(s.p50[:96]) | set(s.p90[:96]) == {0.0}
    for bad in ([-1.0, 1.0], [float("nan"), 1.0], [float("inf"), 1.0]):
        with pytest.raises(ValueError):
            extend_days(TZ, ISSUED, DAY, 2, bad)
    with pytest.raises(ValueError):
        extend_days(TZ, ISSUED, DAY, 1, [])
    for days, totals in ((0, []), (3, [1.0] * 3), (2, [1.0])):
        with pytest.raises(ValueError):
            extend_days(TZ, ISSUED, DAY, days, totals)
    with pytest.raises(ValueError):
        extend_days(TZ, ISSUED, DAY, 2, [1.0, 1.0], spread=[(0.7, 1.3)])
    with pytest.raises(ValueError):
        extend_days(TZ, ISSUED, DAY, 1, [1.0], spread=[(1.1, 1.3)])
    with pytest.raises(ValueError):
        extend_days(TZ, ISSUED, DAY, 1, [1.0], spread=[(0.7, 0.9)])
    with pytest.raises(ValueError):
        extend_days(TZ, datetime(2026, 6, 1), DAY, 1, [1.0])


def test_dst_days_keep_their_totals():
    spring = _run((6.0, 4.0), date(2026, 3, 28)).series  # 29 March is 92 quarters
    assert len(spring.p50) == 96 + 92
    assert sum(spring.p50[:96]) == pytest.approx(6.0, abs=1e-9)
    assert sum(spring.p50[96:]) == pytest.approx(4.0, abs=1e-9)
    autumn = _run((6.0, 4.0), date(2026, 10, 24)).series  # 25 October is 100
    assert len(autumn.p50) == 96 + 100
    assert sum(autumn.p50[:96]) == pytest.approx(6.0, abs=1e-9)
    assert sum(autumn.p50[96:]) == pytest.approx(4.0, abs=1e-9)


def test_the_series_is_marked_coarse():
    res = _run()
    assert res.coarse is True
    assert res.days == 2
    assert isinstance(res, CoarseForecastSeries)
    with pytest.raises(dataclasses.FrozenInstanceError):
        res.series.p50 = ()  # type: ignore[misc]


def test_module_is_pure():
    tree = ast.parse(Path(multiday.__file__).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            continue
        assert not any(n.split(".")[0] == "homeassistant" for n in names)


# --- day-type load extension (synthetic data only) ---------------------------


def _hist(today, weekday_val=1.0, weekend_val=2.0, ev_slots=(), days=14):
    """Synthetic base history: constant per day type; ``ev_slots`` get a spike."""
    out = {}
    for n in range(1, days + 1):
        d = today - timedelta(days=n)
        v = weekend_val if d.weekday() >= 5 else weekday_val
        out[d] = [v] * 96
    return out


def _base_load(first_day, n_quarters):
    start = datetime.combine(first_day, datetime.min.time(), tzinfo=TZ).astimezone(UTC)
    start -= timedelta(minutes=15 * n_quarters)
    vals = (0.5,) * n_quarters
    return ForecastSeries(ISSUED, start, 15, vals, vals, vals)


def test_day_kind_workday_weekend_holiday():
    assert day_kind(date(2026, 6, 3)) == "workday"  # Wednesday
    assert day_kind(date(2026, 6, 6)) == "weekend"
    assert day_kind(date(2026, 6, 3), lambda d: True) == "holiday"


def test_load_extension_uses_day_type_and_skips_ev_spike():
    first = date(2026, 6, 6)  # Saturday, day +2; today is 4 June
    today = first - timedelta(days=2)
    hist = _hist(today)
    # An EV session removed upstream leaves base only; a gap-free spike-free history.
    load = _base_load(first, 192)
    out = extend_load_days(TZ, ISSUED, load, first, 2, hist)
    assert out is not None and len(out.p50) == 192 + 192
    assert out.p50[192:288] == (2.0,) * 96  # Saturday
    assert out.p50[288:] == (2.0,) * 96  # Sunday
    # The copy fallback would have repeated tomorrow's 0.5 instead.
    assert max(out.p50[192:]) == 2.0


def test_load_extension_ignores_other_day_types():
    first = date(2026, 6, 8)  # Monday + Tuesday
    today = first - timedelta(days=2)
    out = extend_load_days(
        TZ, ISSUED, _base_load(first, 192), first, 2, _hist(today, 1.0, 9.0)
    )
    assert out is not None and set(out.p50[192:]) == {1.0}


def test_load_extension_holiday_loads_like_weekend():
    first = date(2026, 6, 8)
    today = first - timedelta(days=2)
    hist = _hist(today, 1.0, 9.0)
    out = extend_load_days(
        TZ, ISSUED, _base_load(first, 192), first, 2, hist, lambda d: d == first
    )
    assert out is not None
    assert set(out.p50[192:288]) == {9.0} and set(out.p50[288:]) == {1.0}


@pytest.mark.parametrize(
    ("first", "quarters"),
    [(date(2026, 3, 29), 92), (date(2026, 10, 25), 100)],
)
def test_load_extension_dst_day_has_92_or_100_quarters(first, quarters):
    today = first - timedelta(days=2)
    hist = {
        today - timedelta(days=n): [float(i) for i in range(96)] for n in range(1, 15)
    }
    # Prefix covers up to local midnight of ``first`` (2 days back, DST-correct).
    start = datetime.combine(today, datetime.min.time(), tzinfo=TZ).astimezone(UTC)
    mid = datetime.combine(first, datetime.min.time(), tzinfo=TZ).astimezone(UTC)
    n_prefix = round((mid - start) / timedelta(minutes=15))
    load = ForecastSeries(ISSUED, start, 15, *([(0.0,) * n_prefix] * 3))
    out = extend_load_days(TZ, ISSUED, load, first, 1, hist)
    assert out is not None
    day = out.p50[n_prefix:]
    assert len(day) == quarters
    # Wall-clock slots stay aligned: local 00:00 is slot 0, local 23:45 slot 95.
    assert day[0] == 0.0 and day[-1] == 95.0
    if quarters == 92:  # 02:00-03:00 does not exist: slot 8 (02:00) is skipped
        assert 8.0 not in day and day[8] == 12.0
    else:  # 02:00-03:00 occurs twice
        assert day.count(8.0) == 2


def test_load_extension_without_enough_data_returns_none():
    first = date(2026, 6, 6)
    today = first - timedelta(days=2)
    load = _base_load(first, 192)
    assert extend_load_days(TZ, ISSUED, load, first, 2, {}) is None
    one = {today - timedelta(days=1): [1.0] * 96}  # below LOAD_MIN_DAYS
    assert extend_load_days(TZ, ISSUED, load, first, 2, one) is None
    gap = _hist(today)
    for s in gap.values():
        s[10] = None
    assert extend_load_days(TZ, ISSUED, load, first, 2, gap) is None


def test_load_extension_requires_aligned_series():
    first = date(2026, 6, 6)
    today = first - timedelta(days=2)
    load = _base_load(first, 192)
    shifted = dataclasses.replace(load, start=load.start + timedelta(minutes=15))
    assert extend_load_days(TZ, ISSUED, shifted, first, 2, _hist(today)) is None


def test_profile_ignores_days_outside_lookback_and_short_days():
    today = date(2026, 6, 4)
    hist = _hist(today, days=60)
    hist[today - timedelta(days=1)] = [99.0] * 92  # DST-short record is skipped
    prof = day_type_load_profile(hist, today, date(2026, 6, 8))
    assert all(v == 1.0 for v in prof)
