from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.assets.ev import EvCharger
from custom_components.alpha_ems_manager.ems.insight.ev_metrics import (
    EvStep,
    actual_session_charge,
    actual_session_charge_basis,
    departure_at,
    merge_steps,
    newest_session_power_profile,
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


class _Session:
    def __init__(self, kwh=5.0, start=T0, charging_min=60.0, run_end=None):
        self.kwh = kwh
        self.start = start
        self.charging_min = charging_min
        self.run_end = run_end


QPRICES = {T0 + Q * i: 0.10 + 0.01 * i for i in range(4)}


def test_actual_counter_gives_kwh_cost_and_quarters():
    kwh, cost, quarters, reason = actual_session_charge(
        _Session(kwh=99.0), 6.0, "ok", QPRICES
    )
    assert (kwh, quarters, reason) == (6.0, 4, None)
    assert cost == pytest.approx(6.0 * 0.115, abs=1e-4)


def test_actual_without_counter_uses_fresh_power():
    kwh, _, quarters, reason = actual_session_charge(_Session(), None, "ok", QPRICES)
    assert (kwh, quarters, reason) == (5.0, 4, None)


@pytest.mark.parametrize(
    ("power_health", "reason"),
    [
        (None, "no_energy_counter"),
        ("unavailable", "no_energy_counter"),
        ("stale", "power_sensor_stale"),
    ],
)
def test_actual_null_reasons_without_counter(power_health, reason):
    assert actual_session_charge(_Session(), None, power_health, QPRICES) == (
        None,
        None,
        None,
        reason,
    )


def test_actual_counter_wins_over_stale_power():
    assert actual_session_charge(_Session(), 3.0, "stale", None)[0] == 3.0


@pytest.mark.parametrize("counter", [None, 4.0])
def test_actual_no_session(counter):
    assert actual_session_charge(None, counter, "ok", QPRICES) == (
        None,
        None,
        None,
        "no_session",
    )


def test_actual_missing_price_leaves_cost_null_never_zero():
    partial = {k: v for k, v in QPRICES.items() if k != T0 + Q * 2}
    for prices in (partial, {}, None):
        kwh, cost, quarters, reason = actual_session_charge(
            _Session(), 6.0, "ok", prices
        )
        assert (kwh, cost, quarters, reason) == (6.0, None, 4, None)


def test_actual_quarters_fall_back_to_run_span():
    session = _Session(charging_min=None, run_end=T0 + Q * 3)
    assert actual_session_charge(session, 2.0, "ok", None)[2] == 3


def test_newest_session_profile_is_surfaced():
    old = _Session(start=T0)
    old.power_avg_kw, old.power_p10_kw = 1.0, 0.5
    old.power_max_kw, old.minutes_to_90pct = 2.0, 30.0
    new = _Session(start=T0 + timedelta(days=1))
    new.power_avg_kw, new.power_p10_kw = 6.5, 4.2
    new.power_max_kw, new.minutes_to_90pct = 7.4, None
    assert newest_session_power_profile([new, old]) == {
        "power_avg_kw": 6.5,
        "power_p10_kw": 4.2,
        "power_max_kw": 7.4,
        "minutes_to_90pct": None,
    }


@pytest.mark.parametrize("sessions", [None, [], [object()]])
def test_profile_without_session_is_all_none(sessions):
    assert set(newest_session_power_profile(sessions).values()) == {None}


class _WSession(_Session):
    def __init__(self, quarter_kwh, **kw):
        super().__init__(**kw)
        self.quarter_kwh = quarter_kwh


def test_actual_cost_weights_prices_by_quarter_kwh():
    session = _WSession((4.0, 0.0, 0.0, 2.0), kwh=6.0)
    kwh, cost, _, _, basis = actual_session_charge_basis(session, None, "ok", QPRICES)
    assert (kwh, basis) == (6.0, "weighted")
    assert cost == pytest.approx(4.0 * 0.10 + 2.0 * 0.13, abs=1e-4)


def test_actual_counter_total_scales_weights():
    session = _WSession((4.0, 0.0, 0.0, 2.0), kwh=6.0)
    _, cost, _, _, basis = actual_session_charge_basis(session, 3.0, "ok", QPRICES)
    assert basis == "weighted"
    assert cost == pytest.approx(0.5 * (4.0 * 0.10 + 2.0 * 0.13), abs=1e-4)


def test_actual_equal_quarter_kwh_equals_old_value():
    session = _WSession((1.5,) * 4, kwh=6.0)
    _, cost, _, _, basis = actual_session_charge_basis(session, 6.0, "ok", QPRICES)
    assert basis == "weighted"
    assert cost == pytest.approx(6.0 * 0.115, abs=1e-4)
    assert actual_session_charge(session, 6.0, "ok", QPRICES)[1] == cost


def test_actual_without_quarter_kwh_is_average_fallback():
    _, cost, _, _, basis = actual_session_charge_basis(_Session(), 6.0, "ok", QPRICES)
    assert basis == "average_fallback"
    assert cost == pytest.approx(6.0 * 0.115, abs=1e-4)


def test_actual_weighted_missing_price_is_null_without_basis():
    partial = {k: v for k, v in QPRICES.items() if k != T0 + Q * 3}
    session = _WSession((1.0, 1.0, 1.0, 1.0))
    assert actual_session_charge_basis(session, 4.0, "ok", partial)[1::3] == (
        None,
        None,
    )


def _row_session(**kw):
    from datetime import UTC, datetime
    from types import SimpleNamespace

    base = {
        "start": datetime(2030, 1, 1, 10, 7, tzinfo=UTC),
        "kwh": 20.0,
        "plan": {"kwh": 24.0},
    }
    return SimpleNamespace(**{**base, **kw})


def test_ev_session_shadow_row_plan_and_actual():
    from custom_components.alpha_ems_manager.ems.insight.ev_metrics import (
        ev_session_shadow_row,
    )

    row = ev_session_shadow_row(_row_session(), 5.0, "weighted")
    assert (row["c"], row["wk"], row["ak"], row["p"], row["r"]) == (
        "ev",
        24.0,
        20.0,
        0.25,
        None,
    )
    assert row["q"] % 15 == 0  # quarter of the start, 10:00 UTC


def test_ev_session_shadow_row_without_plan_or_actual():
    from custom_components.alpha_ems_manager.ems.insight.ev_metrics import (
        ev_session_shadow_row,
    )

    no_plan = ev_session_shadow_row(_row_session(plan=None), 5.0)
    assert (no_plan["wk"], no_plan["ak"], no_plan["r"]) == (None, 20.0, "no_plan")
    no_actual = ev_session_shadow_row(_row_session(kwh=None), None)
    assert (no_actual["wk"], no_actual["ak"]) == (24.0, None)
    assert "no_actual" in no_actual["r"]
    neither = ev_session_shadow_row(_row_session(plan=None, kwh=None), None)
    assert neither["wk"] is None and neither["ak"] is None and neither["p"] is None
    assert "no_plan" in neither["r"] and "no_actual" in neither["r"]


def test_ev_session_shadow_row_naive_start_is_none():
    from datetime import datetime

    from custom_components.alpha_ems_manager.ems.insight.ev_metrics import (
        ev_session_shadow_row,
    )

    assert ev_session_shadow_row(_row_session(start=datetime(2030, 1, 1)), 1.0) is None
