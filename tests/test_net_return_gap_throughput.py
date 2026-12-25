"""Battery throughput of lost refresh intervals is tallied, not dropped (#2496)."""

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.insight.battery_flow_meter import (
    MeasuredQuarter,
)
from custom_components.alpha_ems_manager.net_return import NetReturnAccumulator
from custom_components.alpha_ems_manager.normalization import PowerFlows

TZ = UTC
T0 = datetime(2027, 1, 5, 10, 0, tzinfo=TZ)
PRICE = (0.30, 0.05)
WEAR = 0.1


def _flows(**over):
    base = {
        "house_load_w": 1000.0,
        "pv_w": 0.0,
        "battery_charge_w": 0.0,
        "battery_discharge_w": 0.0,
        "grid_import_w": 1000.0,
        "grid_export_w": 0.0,
    }
    return PowerFlows(**{**base, **over})


def _add(acc, now, soc, flows=None, measured=None):
    return acc.add(
        now,
        _flows() if flows is None else flows,
        soc,
        PRICE,
        TZ,
        WEAR,
        None,
        None,
        None,
        None,
        measured,
    )


def _today(acc):
    return acc.snapshot_fields()["net_today"]


def _gap(acc, hours=2.0, soc_before=5.0, soc_after=5.0, measured=None):
    _add(acc, T0, soc_before)
    _add(acc, T0 + timedelta(minutes=15), soc_before)
    t_end = T0 + timedelta(minutes=15) + timedelta(hours=hours)
    _add(acc, t_end, soc_after, measured=measured)
    return t_end


def _full_measured():
    table = {
        T0 + timedelta(minutes=15 * i): MeasuredQuarter(0.2, 0.8, 1.0)
        for i in range(1, 9)
    }
    return table.get


def test_measured_gap_adds_measured_quarters():
    acc = NetReturnAccumulator()
    _gap(acc, measured=_full_measured())  # 2 h from T0+15: 8 whole quarters
    net = _today(acc)
    assert net.throughput_dc_kwh == pytest.approx(8 * 1.0 + 0.0)
    assert net.estimated_quarters is None


def test_unmeasured_gap_uses_soc_lower_bound_and_counts_quarters():
    acc = NetReturnAccumulator()
    _gap(acc, soc_before=5.0, soc_after=4.0)
    net = _today(acc)
    # the 15 min step before the gap carries no battery flow
    assert net.throughput_dc_kwh == pytest.approx(1.0)
    assert net.estimated_quarters == 8


def test_rise_then_fall_in_one_gap_nets_out_once():
    acc = NetReturnAccumulator()
    _gap(acc, hours=1.0, soc_before=5.0, soc_after=4.5)
    net = _today(acc)
    assert net.throughput_dc_kwh == pytest.approx(0.5)
    assert net.estimated_quarters == 4
    # the same series split into two gaps (rise 2, then fall 2.5) adds more
    split = NetReturnAccumulator()
    _add(split, T0, 5.0)
    _add(split, T0 + timedelta(minutes=15), 5.0)
    _add(split, T0 + timedelta(minutes=50), 7.0)
    _add(split, T0 + timedelta(minutes=85), 4.5)
    assert _today(split).throughput_dc_kwh == pytest.approx(4.5)


def test_wear_includes_gap_discharge_and_total_stays_the_sum():
    acc = NetReturnAccumulator()
    _gap(acc, soc_before=5.0, soc_after=4.0)
    net = _today(acc)
    base = NetReturnAccumulator()
    _add(base, T0, 5.0)
    _add(base, T0 + timedelta(minutes=15), 5.0)
    plain = _today(base)
    assert net.wear_eur == pytest.approx(plain.wear_eur - WEAR * 1.0)
    assert net.total_eur == pytest.approx(
        net.import_saving_eur + net.export_gain_eur + net.wear_eur + net.soc_adjust_eur
    )


def test_discharge_basis_includes_gap_and_reconciles_wear():
    acc = NetReturnAccumulator()
    _gap(acc, soc_before=5.0, soc_after=4.0)
    net = _today(acc)
    assert net.discharge_dc_kwh == pytest.approx(1.0)
    assert net.wear_eur == pytest.approx(-WEAR * net.discharge_dc_kwh)


def test_rise_counts_as_charge_without_wear():
    acc = NetReturnAccumulator()
    _gap(acc, soc_before=4.0, soc_after=5.0)
    net = _today(acc)
    assert net.throughput_dc_kwh == pytest.approx(1.0)
    assert net.wear_eur == pytest.approx(0.0)


def test_euro_and_incomplete_minutes_unchanged_by_gap_handling():
    with_meter, without = NetReturnAccumulator(), NetReturnAccumulator()
    _gap(with_meter, soc_after=4.0, measured=_full_measured())
    _gap(without, soc_after=4.0)
    for acc in (with_meter, without):
        assert acc.incomplete_minutes(T0 + timedelta(hours=3), TZ)[0] == 120.0
        assert len(acc._flows) == 1
    a, b = _today(with_meter), _today(without)
    assert a.import_saving_eur == b.import_saving_eur
    assert a.export_gain_eur == b.export_gain_eur


def test_missing_flow_value_is_tallied_too():
    acc = NetReturnAccumulator()
    _add(acc, T0, 5.0)
    _add(acc, T0 + timedelta(minutes=15), 5.0)
    _add(acc, T0 + timedelta(minutes=30), 4.5, _flows(pv_w=None))
    net = _today(acc)
    assert net.throughput_dc_kwh == pytest.approx(0.5)
    assert net.estimated_quarters == 1


def test_low_coverage_measurement_is_estimated():
    acc = NetReturnAccumulator()
    thin = {T0 + timedelta(minutes=30): MeasuredQuarter(0.0, 9.0, 0.5)}
    _add(acc, T0, 5.0)
    _add(acc, T0 + timedelta(minutes=15), 5.0)
    _add(acc, T0 + timedelta(minutes=50), 4.0, measured=thin.get)
    net = _today(acc)
    assert net.throughput_dc_kwh == pytest.approx(1.0)
    assert net.estimated_quarters == 3


def test_no_previous_soc_adds_only_measured_quarters():
    acc = NetReturnAccumulator()
    acc._flows.clear()
    _add(acc, T0, 5.0)
    acc._last_soc_kwh = None  # as after an upgrade
    _add(acc, T0 + timedelta(minutes=15), 5.0)
    acc._last_soc_kwh = None
    _add(acc, T0 + timedelta(minutes=75), 3.0)
    net = _today(acc)
    assert net is None or not net.estimated_quarters
    assert not acc._gap_tally or all(
        t["estimated_quarters"] == 0 for t in acc._gap_tally.values()
    )


def test_partial_quarter_segments_are_estimated_not_measured():
    acc = NetReturnAccumulator()
    full = {T0 + timedelta(minutes=q): MeasuredQuarter(0.0, 9.0, 1.0) for q in (15, 45)}
    _add(acc, T0 + timedelta(minutes=5), 5.0)
    _add(acc, T0 + timedelta(minutes=20), 5.0)
    _add(acc, T0 + timedelta(minutes=55), 4.0, measured=full.get)
    net = _today(acc)
    # the quarter T0+30 is whole (not in the table); the head and tail parts are
    # partial: all estimated, so only the 1 kWh SoC bound is added
    assert net.throughput_dc_kwh == pytest.approx(1.0)


def test_persist_round_trip_and_old_document():
    acc = NetReturnAccumulator()
    now = _gap(acc, soc_after=4.0)
    doc = acc.to_dict(now, TZ)
    restored = NetReturnAccumulator()
    assert restored.restore(doc, now, TZ)
    assert restored._gap_tally == acc._gap_tally
    assert restored._last_soc_kwh == acc._last_soc_kwh
    old = {k: v for k, v in doc.items() if k not in ("gap_throughput", "last_soc_kwh")}
    legacy = NetReturnAccumulator()
    assert legacy.restore(old, now, TZ)
    assert legacy._gap_tally == {}
    assert legacy._last_soc_kwh is None
    bad = dict(doc, gap_throughput={"2027-01-05": {"throughput_dc_kwh": "x"}})
    broken = NetReturnAccumulator()
    assert broken.restore(bad, now, TZ)
    assert broken._gap_tally == {}


def test_month_total_sums_days():
    acc = NetReturnAccumulator()
    _gap(acc, hours=1.0, soc_before=5.0, soc_after=4.0)
    month = acc.snapshot_fields()["net_month"]
    assert month.throughput_dc_kwh == pytest.approx(1.0)
    assert month.estimated_quarters == 4
