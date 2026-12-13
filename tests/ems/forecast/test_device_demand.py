"""Tests for the pure per-device demand learner (invented synthetic data)."""

from __future__ import annotations

import math

import pytest

from custom_components.alpha_ems_manager.ems.energy.load_flow import LoadFlow, separate
from custom_components.alpha_ems_manager.ems.forecast.device_demand import (
    QUARTERS_PER_DAY,
    learn_device_demand,
)

ROLES = {"boiler": "boiler", "ev": "ev"}


def _flow(days, boiler=0.1, ev=0.2, base=0.05, gap_at=(), nan_at=()):
    n = days * QUARTERS_PER_DAY
    b = [boiler] * n
    e = [ev] * n
    total = [base + boiler + ev] * n
    for i in gap_at:
        b[i] = None
    for i in nan_at:
        e[i] = math.nan
    return separate(total, {"boiler": b, "ev": e})


def test_known_flows_within_two_percent():
    out = learn_device_demand([_flow(10)], ROLES)
    assert out["boiler"].kwh_per_day == pytest.approx(0.1 * 96, rel=0.02)
    assert out["ev"].kwh_per_day == pytest.approx(0.2 * 96, rel=0.02)
    assert out["ev"].share_of_house_load == pytest.approx(0.2 / 0.35, rel=0.02)
    assert sum(d.share_of_house_load for d in out.values()) <= 1.0 + 1e-9
    assert 0 < out["ev"].confidence <= 1


def test_under_minimum_days_all_none():
    out = learn_device_demand([_flow(3)], ROLES)
    assert set(out) == {"boiler", "ev"}
    for d in out.values():
        assert (d.kwh_per_day, d.share_of_house_load, d.confidence) == (None, None, 0.0)


def test_gaps_and_nan_ignored_not_zero():
    flow = _flow(12, gap_at=range(0, 200), nan_at=range(300, 400))
    out = learn_device_demand([flow], ROLES)
    assert out["boiler"].kwh_per_day == pytest.approx(9.6, rel=0.02)
    assert out["ev"].kwh_per_day == pytest.approx(19.2, rel=0.02)
    full = learn_device_demand([_flow(10)], ROLES)
    assert out["ev"].confidence < full["ev"].confidence


def test_missing_role_stays_in_house_load_and_lowers_confidence():
    full = learn_device_demand([_flow(10)], ROLES)
    part = learn_device_demand([_flow(10)], {"boiler": "boiler"})
    assert set(part) == {"boiler"}
    assert part["boiler"].share_of_house_load == full["boiler"].share_of_house_load
    assert part["boiler"].confidence < full["boiler"].confidence


def test_shares_capped_when_components_exceed_total():
    n = 10 * QUARTERS_PER_DAY
    flow = LoadFlow(
        total=(0.1,) * n,
        base=(0.0,) * n,
        components={"boiler": (0.1,) * n, "ev": (0.1,) * n},
        residual=(-0.1,) * n,
    )
    out = learn_device_demand([flow], ROLES)
    assert sum(d.share_of_house_load for d in out.values()) <= 1.0 + 1e-9
