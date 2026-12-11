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
    extend_days,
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
