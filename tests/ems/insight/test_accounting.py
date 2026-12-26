"""Tests for net-return accounting."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.insight.accounting import (
    StepFlow,
    aggregate,
    baseline_step,
    net_return,
    stored_value_eur_kwh,
)

AMS = ZoneInfo("Europe/Amsterdam")
WEAR = 0.05
STORED = 0.10


def _day(y, m, d, price_fn, soc0=2.0, battery=True):
    """Quarter-hour flows for one local day, built from UTC instants."""
    start = datetime(y, m, d, tzinfo=AMS).astimezone(UTC)
    end = datetime(y, m, d, tzinfo=AMS) + timedelta(days=1)
    end = datetime(end.year, end.month, end.day, tzinfo=AMS).astimezone(UTC)
    flows, prices, soc, i = [], [], soc0, 0
    t = start
    while t < end:
        load, pv = 0.3, (0.5 if i % 8 < 4 else 0.0)
        pi, pe = price_fn(i)
        net = load - pv
        thr = 0.0
        if battery:
            thr = 0.1
            soc += 0.05 if i % 2 else -0.04
            net_grid = net + (0.1 if i % 2 else -0.1)
        else:
            net_grid = net
        flows.append(
            StepFlow(
                t,
                0.25,
                load,
                pv,
                max(0.0, net_grid),
                max(0.0, -net_grid),
                thr,
                soc,
                discharge_dc_kwh=thr / 2,
            )
        )
        prices.append((pi, pe))
        t += timedelta(minutes=15)
        i += 1
    return flows, prices


def _peak(i):
    return (0.4, 0.1) if 60 <= i < 80 else (0.2, 0.05)


def _neg(i):
    return (0.2, -0.05) if 40 <= i < 60 else (0.2, 0.05)


def _check(n):
    parts = n.import_saving_eur + n.export_gain_eur + n.wear_eur + n.soc_adjust_eur
    assert parts == pytest.approx(n.total_eur, abs=0.01)


@pytest.mark.parametrize("fn", [_peak, _neg])
def test_sum_of_parts(fn):
    flows, prices = _day(2027, 3, 10, fn)
    n = net_return(flows, prices, WEAR, 2.0, STORED)
    _check(n)
    assert n.wear_eur <= 0


def test_zero_battery_flows_give_zero_saving():
    flows, prices = _day(2027, 3, 10, _peak, battery=False)
    n = net_return(flows, prices, WEAR, 2.0, STORED)
    assert n.import_saving_eur == pytest.approx(0.0, abs=1e-12)
    assert n.export_gain_eur == pytest.approx(0.0, abs=1e-12)


def test_negative_export_price_baseline_curtails():
    f = StepFlow(
        datetime(2027, 6, 1, tzinfo=UTC),
        0.25,
        0.1,
        0.5,
        0,
        0.4,
        0,
        1,
        discharge_dc_kwh=0.0,
    )
    assert baseline_step(f, (0.2, -0.05)) == (0.0, 0.0)
    assert baseline_step(f, (0.2, 0.05)) == (0.0, pytest.approx(0.4))
    n = net_return([f], [(0.2, -0.05)], 0.0, 1.0, 0.0)
    assert n.export_gain_eur <= 0


def test_negative_price_day_export_gain_not_positive():
    flows, prices = _day(2027, 3, 10, _neg)
    n = net_return(flows, prices, WEAR, 2.0, STORED)
    neg = [
        (f, p)
        for f, p in zip(flows, prices, strict=True)
        if p[1] < 0 and f.grid_export_kwh > 0
    ]
    assert neg
    assert sum(p[1] * f.grid_export_kwh for f, p in neg) <= 0
    _check(n)


@pytest.mark.parametrize(
    ("date", "steps"), [((2027, 3, 28), 92), ((2027, 10, 31), 100)]
)
def test_dst_days(date, steps):
    flows, prices = _day(*date, _peak)
    res = aggregate(flows, prices, WEAR, 2.0, STORED, AMS, "day")
    assert list(res) == [f"{date[0]}-{date[1]:02d}-{date[2]:02d}"]
    assert next(iter(res.values())).steps == steps


def test_month_chains_soc():
    flows, prices, soc = [], [], 2.0
    for d in (9, 10, 11):
        f, p = _day(2027, 3, d, _peak, soc0=soc)
        soc = f[-1].soc_end_kwh
        flows += f
        prices += p
    days = aggregate(flows, prices, WEAR, 2.0, STORED, AMS, "day")
    month = aggregate(flows, prices, WEAR, 2.0, STORED, AMS, "month")
    assert list(month) == ["2027-03"]
    assert len(days) == 3
    assert sum(d.net.soc_adjust_eur for d in days.values()) == pytest.approx(
        month["2027-03"].net.soc_adjust_eur
    )
    assert sum(d.net.total_eur for d in days.values()) == pytest.approx(
        month["2027-03"].net.total_eur
    )


def test_length_mismatch_and_naive_start():
    flows, prices = _day(2027, 3, 10, _peak)
    with pytest.raises(ValueError, match=r"length|aware"):
        net_return(flows, prices[:-1], WEAR, 2.0, STORED)
    naive = StepFlow(datetime(2027, 3, 10), 0.25, 0, 0, 0, 0, 0, 0)
    with pytest.raises(ValueError, match=r"length|aware"):
        aggregate([naive], [(0.1, 0.1)], 0, 0, 0, AMS, "day")


def test_empty_flows():
    n = net_return([], [], WEAR, 1.0, STORED)
    assert n.total_eur == 0.0


def test_throughput_is_summed_and_zero_without_flows():
    f1 = StepFlow(
        datetime(2027, 3, 10, tzinfo=UTC),
        0.25,
        0.3,
        0.0,
        0.3,
        0,
        0.5,
        1.0,
        discharge_dc_kwh=0.2,
    )
    f2 = StepFlow(
        datetime(2027, 3, 10, 0, 15, tzinfo=UTC),
        0.25,
        0.3,
        0.0,
        0.3,
        0,
        0.25,
        1.0,
        discharge_dc_kwh=0.1,
    )
    n = net_return([f1, f2], [(0.2, 0.1)] * 2, WEAR, 1.0, STORED)
    assert n.throughput_dc_kwh == 0.75
    assert net_return([], [], WEAR, 1.0, STORED).throughput_dc_kwh == 0.0


def test_aggregate_day_throughput_is_each_days_own_sum():
    flows, prices = [], []
    soc = 2.0
    for d in (9, 10):
        f, p = _day(2027, 3, d, _peak, soc0=soc)
        soc = f[-1].soc_end_kwh
        flows += f
        prices += p
    days = aggregate(flows, prices, WEAR, 2.0, STORED, AMS, "day")
    assert {k: round(v.net.throughput_dc_kwh, 6) for k, v in days.items()} == {
        "2027-03-09": round(0.1 * days["2027-03-09"].steps, 6),
        "2027-03-10": round(0.1 * days["2027-03-10"].steps, 6),
    }


def test_net_return_throughput_defaults_to_none():
    from custom_components.alpha_ems_manager.ems.insight.accounting import NetReturn

    assert NetReturn(1.0, 2.0, -0.5, 0.25, 2.75).throughput_dc_kwh is None


def _wear_flows(discharge):
    t = datetime(2027, 6, 1, tzinfo=UTC)
    return [
        StepFlow(
            t, 0.25, 0.0, 0.0, 0.0, 0.0, 0.5 + 0.2, 1.0, discharge_dc_kwh=discharge
        )
        for _ in range(2)
    ]


def test_net_return_wear_discharge_only():
    flows = _wear_flows(0.2)
    n = net_return(flows, [(0.2, 0.05)] * 2, 0.1, 1.0, 0.0)
    assert n.wear_eur == pytest.approx(-0.1 * 0.4)


def test_net_return_exposes_discharge_basis_behind_wear():
    flows = _wear_flows(0.3)
    n = net_return(flows, [(0.2, 0.05)] * 2, 0.1, 1.0, 0.0)
    assert n.discharge_dc_kwh == pytest.approx(0.6)
    assert n.wear_eur == pytest.approx(-0.1 * n.discharge_dc_kwh)


def test_net_return_discharge_defaults_to_none_and_positional_ok():
    from custom_components.alpha_ems_manager.ems.insight.accounting import NetReturn

    n = NetReturn(1.0, 2.0, -0.5, 0.25, 2.75, 3.0, 2)
    assert n.discharge_dc_kwh is None and n.estimated_quarters == 2


def test_net_return_raises_without_discharge_field():
    t = datetime(2027, 6, 1, tzinfo=UTC)
    flows = [StepFlow(t, 0.25, 0.0, 0.0, 0.0, 0.0, 0.7, 1.0) for _ in range(2)]
    with pytest.raises(ValueError, match="discharge_dc_kwh"):
        net_return(flows, [(0.2, 0.05)] * 2, 0.1, 1.0, 0.0)


def test_wear_is_booked_on_the_discharge_leg_only():
    """10 kWh charged and 8 kWh discharged books wear on 8 kWh, not 18."""
    t = datetime(2027, 6, 1, tzinfo=UTC)
    flows = [StepFlow(t, 0.25, 0.0, 0.0, 0.0, 0.0, 18.0, 1.0, discharge_dc_kwh=8.0)]
    n = net_return(flows, [(0.2, 0.05)], 0.1, 1.0, 0.0)
    assert n.wear_eur == pytest.approx(-0.1 * 8.0)


def test_same_discharge_books_the_same_wear_whatever_the_destination():
    """Grid export versus house use of the same DC discharge: identical wear."""
    t = datetime(2027, 6, 1, tzinfo=UTC)
    export = StepFlow(t, 0.25, 0.0, 0.0, 0.0, 1.0, 1.0, 1.0, discharge_dc_kwh=1.0)
    house = StepFlow(t, 0.25, 1.0, 0.0, 0.0, 0.0, 1.0, 1.0, discharge_dc_kwh=1.0)
    a = net_return([export], [(0.2, 0.05)], 0.1, 1.0, 0.0)
    b = net_return([house], [(0.2, 0.05)], 0.1, 1.0, 0.0)
    assert a.wear_eur == pytest.approx(b.wear_eur)


def test_equivalent_cycles_still_use_charge_plus_discharge():
    n = net_return(_wear_flows(0.2), [(0.2, 0.05)] * 2, 0.1, 1.0, 0.0)
    assert n.throughput_dc_kwh == pytest.approx(1.4)


def test_step_flow_dict_round_trip_is_lossless():
    from custom_components.alpha_ems_manager.ems.insight.accounting import (
        step_flow_from_dict,
        step_flow_to_dict,
    )

    for discharge in (None, 0.07):
        flow = StepFlow(
            datetime(2027, 3, 4, 10, 15, tzinfo=UTC),
            0.25,
            0.3,
            0.5,
            0.1,
            0.2,
            0.12,
            2.5,
            discharge_dc_kwh=discharge,
        )
        assert step_flow_from_dict(step_flow_to_dict(flow)) == flow


@pytest.mark.parametrize(
    "bad",
    [None, [], {}, {"start": "2027-03-04T10:00:00"}, {"start": "nonsense"}],
)
def test_step_flow_from_dict_rejects_invalid(bad):
    from custom_components.alpha_ems_manager.ems.insight.accounting import (
        step_flow_from_dict,
    )

    with pytest.raises((TypeError, ValueError, KeyError)):
        step_flow_from_dict(bad)


def test_realized_return_leaves_out_the_soc_revaluation() -> None:
    from custom_components.alpha_ems_manager.ems.insight.accounting import NetReturn

    net = NetReturn(1.0, 2.0, -0.5, 0.25, 2.75)
    assert net.realized_eur == 2.5
    assert net.total_eur - net.realized_eur == net.soc_adjust_eur


def test_one_throughput_definition_for_realtime_and_history() -> None:
    from custom_components.alpha_ems_manager.ems.insight.accounting import (
        battery_throughput_dc_kwh,
        throughput_from_soc_step,
    )

    # Synthetic day, 15-minute steps: (charge, discharge) in DC kWh.
    steps = [(1.0, 0.0), (0.5, 0.0), (0.0, 0.8), (0.0, 0.4), (0.3, 0.0)]
    soc = 5.0
    realtime = history = 0.0
    for charge, discharge in steps:
        end = soc + charge - discharge
        realtime += battery_throughput_dc_kwh(charge, discharge)
        history += throughput_from_soc_step(soc, end)
        soc = end
    # No step mixes charge and discharge, so both paths agree exactly; inside
    # one step history is a lower bound (tolerance: the intra-step overlap).
    assert history == pytest.approx(realtime)
    assert realtime == pytest.approx(3.0)
    assert throughput_from_soc_step(5.0, 5.0) == 0.0
    assert battery_throughput_dc_kwh(0.5, 0.5) == pytest.approx(1.0)
    assert throughput_from_soc_step(5.0, 5.0) <= battery_throughput_dc_kwh(0.5, 0.5)


@pytest.mark.parametrize(
    ("price", "rt", "slope", "expected"),
    [
        (0.30, 90.25, None, 0.285),  # price x one-way efficiency (0.95)
        (0.30, 90.25, 0.20, 0.20),  # terminal slope caps it
        (0.30, 90.25, 0.50, 0.285),  # a higher slope does not raise it
        (-0.10, 90.25, None, 0.0),  # negative price is worth nothing
        (0.30, 90.25, -0.05, 0.0),  # never below zero
        (0.30, None, None, 0.30),  # unknown efficiency: no factor
    ],
)
def test_stored_value_is_capped(price, rt, slope, expected):
    assert stored_value_eur_kwh(price, rt, slope) == pytest.approx(expected)


def _soc_flows(soc_end):
    t = datetime(2027, 1, 5, 12, tzinfo=UTC)
    return [
        StepFlow(t, 0.25, 0.0, 0.0, 0.0, 0.0, 0.0, soc_end, discharge_dc_kwh=0.0)
    ], [(0.0, 0.0)]


@pytest.mark.parametrize(("slope", "gain"), [(None, 2.85), (0.20, 2.00)])
def test_soc_gain_and_loss_use_the_same_capped_figure(slope, gain):
    v = stored_value_eur_kwh(0.30, 90.25, slope)
    up = net_return(*_soc_flows(12.0), 0.0, 2.0, v)
    down = net_return(*_soc_flows(-8.0), 0.0, 2.0, v)
    assert up.soc_adjust_eur == pytest.approx(gain)
    assert down.soc_adjust_eur == pytest.approx(-gain)
    _check(up)
    _check(down)


def _p1_step(load, pv, imp, exp, baseline=None):
    return StepFlow(
        datetime(2027, 1, 5, 10, 0, tzinfo=UTC),
        0.25,
        load,
        pv,
        imp,
        exp,
        0.0,
        2.0,
        discharge_dc_kwh=0.0,
        baseline_load_kwh=baseline,
    )


def test_baseline_idle_battery_p1_import_nets_to_zero_whatever_house_load_says():
    # AC-1: idle battery, P1 import 1.0 kWh; the inverter house_load disagrees.
    price = (0.30, 0.05)
    for house_load in (0.7, 1.0, 1.4):
        step = _p1_step(house_load, 0.0, 1.0, 0.0, baseline=0.0 + 1.0 - 0.0)
        imp, exp = baseline_step(step, price)
        assert (imp, exp) == (1.0, 0.0)
        result = net_return([step], [price], 0.0, 2.0, 0.0)
        assert result.import_saving_eur == pytest.approx(0.0, abs=1e-12)
        assert result.export_gain_eur == pytest.approx(0.0, abs=1e-12)


def test_baseline_battery_charging_from_grid_has_no_baseline_import():
    # AC-2: chg 0.5, imp 0.5 -> baseline load 0.
    price = (0.30, 0.05)
    step = _p1_step(0.1, 0.0, 0.5, 0.0, baseline=0.0 + 0.5 - 0.0 + 0.0 - 0.5)
    assert baseline_step(step, price) == (0.0, 0.0)
    result = net_return([step], [price], 0.0, 2.0, 0.0)
    assert result.import_saving_eur == pytest.approx(-0.5 * 0.30)


def test_baseline_battery_discharge_covering_the_load():
    # AC-3: dis 0.4, imp 0 -> baseline import 0.4.
    price = (0.30, 0.05)
    step = _p1_step(0.1, 0.0, 0.0, 0.0, baseline=0.0 + 0.0 - 0.0 + 0.4 - 0.0)
    assert baseline_step(step, price) == (0.4, 0.0)
    result = net_return([step], [price], 0.0, 2.0, 0.0)
    assert result.import_saving_eur == pytest.approx(0.4 * 0.30)


def test_baseline_without_baseline_load_uses_load_kwh_as_before():
    # AC-4: legacy path.
    price = (0.30, 0.05)
    step = _p1_step(1.2, 0.5, 0.0, 0.0)
    assert step.baseline_load_kwh is None
    assert baseline_step(step, price) == (pytest.approx(0.7), 0.0)
    surplus = _p1_step(0.2, 0.5, 0.0, 0.0)
    assert baseline_step(surplus, price) == (0.0, pytest.approx(0.3))


def test_step_flow_round_trips_baseline_load_and_reads_legacy_dicts():
    from custom_components.alpha_ems_manager.ems.insight.accounting import (
        step_flow_from_dict,
        step_flow_to_dict,
    )

    step = _p1_step(1.0, 0.0, 1.0, 0.0, baseline=0.9)
    assert step_flow_from_dict(step_flow_to_dict(step)) == step
    legacy = step_flow_to_dict(_p1_step(1.0, 0.0, 1.0, 0.0))
    assert "baseline_load_kwh" not in legacy
    assert step_flow_from_dict(legacy).baseline_load_kwh is None


@pytest.mark.parametrize(
    ("price", "rt", "expected"),
    [(0.40, 81.0, 0.36), (0.40, None, 0.40), (-0.1, 81.0, 0.0)],
)
def test_stored_value_pinned_for_cycle_settlement(price, rt, expected):
    """cycle_settlement derives its delivered value from this exact figure."""
    assert stored_value_eur_kwh(price, rt, None) == pytest.approx(expected)
