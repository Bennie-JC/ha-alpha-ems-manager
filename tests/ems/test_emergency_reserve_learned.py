"""Tests for the learned emergency reserve suggestion."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.emergency_reserve.learned import (
    OutageProfile,
    suggest_reserve,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.types import (
    ReserveTargets,
)

T = ReserveTargets()


def _s(hours=3.0, n=10, load=1.0, cap=0.9, floor=0.1):
    return suggest_reserve(
        OutageProfile(hours, n), load, T, cap, floor, capacity_kwh=10.0
    )


def test_learned_value_and_kwh():
    r = _s()
    assert r.source == "learned"
    assert r.frac == pytest.approx(0.4)
    assert r.kwh == pytest.approx(4.0)
    assert r.confidence == 1.0


def test_little_data_returns_default():
    for p in (None, OutageProfile(3.0, 2)):
        r = suggest_reserve(p, 1.0, T, 0.9, 0.1, capacity_kwh=10.0)
        assert (r.source, r.confidence, r.frac) == ("default", 0.0, T.normal)


def test_cap_and_floor_bound():
    assert _s(load=50.0, cap=0.5).frac == 0.5
    assert _s(load=0.001, hours=0.1).frac >= 0.1
    assert _s(cap=0.05, floor=0.1).frac == 0.1
    d = suggest_reserve(None, 1.0, T, 0.2, 0.1, capacity_kwh=10.0)
    assert d.frac == 0.2


def test_monotonic_in_load_and_duration():
    loads = [_s(load=x / 4).frac for x in range(1, 12)]
    hours = [_s(hours=x / 2).frac for x in range(1, 14)]
    assert loads == sorted(loads) and loads[0] < loads[-1]
    assert hours == sorted(hours) and hours[0] < hours[-1]


def test_confidence_scales_with_samples():
    assert _s(n=5).confidence == 0.5
