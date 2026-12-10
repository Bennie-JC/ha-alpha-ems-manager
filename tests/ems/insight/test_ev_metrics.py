from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.assets.ev import EvCharger
from custom_components.alpha_ems_manager.ems.insight.ev_metrics import (
    EvStep,
    departure_at,
    merge_steps,
    weekly_ev_metrics,
)

T0 = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)
Q = timedelta(minutes=15)
PRICES = [0.30, 0.10, 0.20, 0.10]


def charger(departure=4, required=2.0, **kw):
    return EvCharger(
        steps=96,
        plugged_in=True,
        departure_step=departure,
        required_kwh=required,
        power_min_kw=1.4,
        power_max_kw=4.0,
        **kw,
    )


def steps(kw, surplus=None, prices=PRICES):
    surplus = surplus or [0.0] * len(kw)
    return [
        EvStep(T0 + i * Q, kw[i], prices[i % len(prices)], surplus[i])
        for i in range(len(kw))
    ]


def test_cheapest_delivered_and_mean_price():
    week = weekly_ev_metrics(steps([0, 4, 4, 0]), charger(), T0)
    assert week.delivered_kwh == 2.0
    assert week.cheapest_kwh == 1.0
    assert week.mean_price == pytest.approx(0.15)
    assert week.pv_kwh == 0.0


def test_pv_kwh():
    week = weekly_ev_metrics(steps([0, 4, 4, 0], [0, 2, 1, 0]), charger(), T0)
    assert week.pv_kwh == pytest.approx(0.75)


def test_required_met_boundary():
    assert weekly_ev_metrics(steps([0, 4, 4, 0]), charger(), T0).required_met
    assert not weekly_ev_metrics(steps([0, 4, 3, 0]), charger(), T0).required_met


def test_power_floor():
    assert weekly_ev_metrics(steps([0, 4, 4, 0]), charger(), T0).power_floor_ok
    low = steps([0, 4, 1.0, 0])
    week = weekly_ev_metrics(low, charger(), T0)
    assert not week.power_floor_ok
    assert charger().violates_minimum([0, 4, 1.0, 0]) == [2]


def test_departure_excludes_quarter_at_departure():
    c = charger(departure=3)
    assert departure_at(c, T0) == T0 + 3 * Q
    week = weekly_ev_metrics(steps([0, 4, 4, 4]), c, T0)
    assert week.delivered_kwh == 2.0


def test_no_charging():
    week = weekly_ev_metrics(steps([0, 0, 0, 0]), charger(), T0)
    assert week.mean_price is None
    assert (week.delivered_kwh, week.cheapest_kwh, week.pv_kwh) == (0.0, 0.0, 0.0)
    assert not week.required_met


def test_naive_start_raises():
    with pytest.raises(ValueError, match="timezone-aware"):
        EvStep(datetime(2026, 1, 5), 1.0, 0.1, 0.0)


def test_merge_replaces_overlap_and_keeps_older():
    old = steps([1, 1, 1, 1])
    new = [EvStep(T0 + Q + i * Q, 9.0, 0.1, 0.0) for i in range(3)]
    merged = merge_steps(old, new)
    assert [s.start for s in merged] == [T0 + i * Q for i in range(4)]
    assert [s.planned_kw for s in merged] == [1, 9, 9, 9]


def test_ring_bound_with_700_quarters():
    from collections import deque

    ring = deque(maxlen=672)
    plan = [EvStep(T0 + i * Q, 1.0, 0.1, 0.0) for i in range(700)]
    ring = deque(merge_steps(ring, plan), maxlen=672)
    assert len(ring) == 672
    assert ring[-1].start == T0 + 699 * Q
