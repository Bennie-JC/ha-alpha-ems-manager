"""Tests for the outage duration model."""

from __future__ import annotations

import inspect

import pytest

from custom_components.alpha_ems_manager.ems.outage import duration_model as dm
from custom_components.alpha_ems_manager.ems.outage.duration_model import (
    hours_covered,
    remaining_duration,
)

ELAPSED = [0, 0.1, 0.5, 1, 2, 4, 8, 16, 32, 64, 128, 200]


def test_unknown_at_start_matches_defaults():
    d = remaining_duration(0)
    assert d.source == "unknown"
    assert d.p50_hours == pytest.approx(4.0)
    assert d.p90_hours == pytest.approx(16.0)


@pytest.mark.parametrize(("p50", "p90"), [(1, 1), (1, 3), (4, 16), (8, 9), (2, 40)])
def test_p90_not_below_p50_always(p50, p90):
    for e in ELAPSED:
        for ann in (None, -1, 0, 0.5, 6, 30):
            d = remaining_duration(e, ann, p50_hours=p50, p90_hours=p90)
            assert d.p90_hours >= d.p50_hours >= 0


@pytest.mark.parametrize(("p50", "p90"), [(4, 16), (1, 3), (2, 40)])
def test_unknown_remaining_non_decreasing_in_elapsed(p50, p90):
    prev = None
    for e in ELAPSED:
        d = remaining_duration(e, p50_hours=p50, p90_hours=p90)
        if prev:
            assert d.p50_hours >= prev.p50_hours - 1e-9
            assert d.p90_hours >= prev.p90_hours - 1e-9
        prev = d
    assert (
        prev.p50_hours > remaining_duration(0, p50_hours=p50, p90_hours=p90).p50_hours
    )


def test_announced_end_adds_25_percent():
    d = remaining_duration(3, 6.0)
    assert d.source == "announced"
    assert d.p50_hours == 6.0
    assert d.p90_hours == pytest.approx(7.5)


def test_passed_announced_end_falls_back_to_unknown():
    for ann in (0, -2.0):
        d = remaining_duration(10, ann)
        u = remaining_duration(10, None)
        assert d.source == "sliding"
        assert (d.p50_hours, d.p90_hours) == (u.p50_hours, u.p90_hours)


def test_parameters_injectable():
    d = remaining_duration(
        0,
        defaults={
            dm.CONF_OUTAGE_DURATION_P50_HOURS: 2.0,
            dm.CONF_OUTAGE_DURATION_P90_HOURS: 5.0,
        },
    )
    assert d.p50_hours == pytest.approx(2.0)
    assert d.p90_hours == pytest.approx(5.0)


def test_hours_covered_delegates_to_backup_hours():
    assert hours_covered(10.0, 2.0) == 5.0
    assert hours_covered(10.0, None) is None
    assert hours_covered(10.0, 0) is None


def test_backup_hours_imported_not_copied():
    assert dm.backup_hours.__module__.endswith("emergency_reserve.duration")
    assert "def backup_hours" not in inspect.getsource(dm)
