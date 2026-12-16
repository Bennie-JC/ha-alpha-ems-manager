"""Net-return steps take battery throughput from the measured quarter (#2494)."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.insight.battery_flow_meter import (
    BatteryFlowMeter,
    MeasuredQuarter,
)
from custom_components.alpha_ems_manager.net_return import NetReturnAccumulator
from custom_components.alpha_ems_manager.normalization import PowerFlows

TZ = UTC
T0 = datetime(2027, 1, 5, 10, 0, tzinfo=TZ)
PRICE = (0.30, 0.05)


def _flows(chg=0.0, dis=0.0):
    return PowerFlows(
        house_load_w=1000.0,
        pv_w=0.0,
        battery_charge_w=chg,
        battery_discharge_w=dis,
        grid_import_w=1000.0,
        grid_export_w=0.0,
    )


def _add(acc, now, flows, measured=None, wear=0.1):
    return acc.add(
        now,
        flows,
        5.0,
        PRICE,
        TZ,
        wear,
        None,
        None,
        None,
        None,
        measured,
    )


def _lookup(**quarters):
    table = {datetime.fromisoformat(k): v for k, v in quarters.items()}
    return table.get


def _sum(acc, attr):
    return sum(getattr(f, attr) for f in acc._flows)


def test_closing_segment_takes_the_measured_quarter():
    acc = NetReturnAccumulator()
    lookup = _lookup(**{T0.isoformat(): MeasuredQuarter(0.5, 2.0, 1.0)})
    _add(acc, T0, _flows(), lookup)
    _add(acc, T0 + timedelta(minutes=15), _flows(0.0, 1000.0), lookup)
    (step,) = acc._flows
    assert step.throughput_dc_kwh == pytest.approx(2.5)
    assert step.discharge_dc_kwh == pytest.approx(2.0)


def test_earlier_segments_keep_snapshot_and_closing_takes_remainder():
    acc = NetReturnAccumulator()
    lookup = _lookup(**{T0.isoformat(): MeasuredQuarter(0.0, 1.0, 1.0)})
    _add(acc, T0, _flows(), lookup)
    # irregular refresh at +5 min: snapshot 1 kW for 5 min = 1/12 kWh
    _add(acc, T0 + timedelta(minutes=5), _flows(0.0, 1000.0), lookup)
    assert _sum(acc, "throughput_dc_kwh") == pytest.approx(1 / 12)
    _add(acc, T0 + timedelta(minutes=15), _flows(0.0, 1000.0), lookup)
    assert _sum(acc, "throughput_dc_kwh") == pytest.approx(1.0)
    assert _sum(acc, "discharge_dc_kwh") == pytest.approx(1.0)


def test_unclosed_tail_segment_keeps_snapshot():
    acc = NetReturnAccumulator()
    lookup = _lookup(**{T0.isoformat(): MeasuredQuarter(0.0, 9.0, 1.0)})
    _add(acc, T0, _flows(), lookup)
    _add(acc, T0 + timedelta(minutes=10), _flows(0.0, 1500.0), lookup)
    assert _sum(acc, "throughput_dc_kwh") == pytest.approx(0.25)


def test_interval_over_two_quarters_uses_each_key():
    acc = NetReturnAccumulator()
    lookup = _lookup(
        **{
            T0.isoformat(): MeasuredQuarter(0.0, 1.0, 1.0),
            (T0 + timedelta(minutes=15)).isoformat(): MeasuredQuarter(0.4, 0.0, 0.9),
        }
    )
    _add(acc, T0 + timedelta(minutes=10), _flows(), lookup)
    _add(acc, T0 + timedelta(minutes=25), _flows(1000.0, 0.0), lookup)
    first, second = acc._flows
    assert first.throughput_dc_kwh == pytest.approx(1.0)
    assert first.discharge_dc_kwh == pytest.approx(1.0)
    # the second quarter is not closed yet: snapshot 1 kW for 10 min
    assert second.throughput_dc_kwh == pytest.approx(1 / 6)


@pytest.mark.parametrize(
    "measured", [None, MeasuredQuarter(0.0, 5.0, 0.79)], ids=["absent", "low-coverage"]
)
def test_missing_or_thin_measurement_keeps_snapshot(measured):
    acc = NetReturnAccumulator()
    lookup = _lookup(**{T0.isoformat(): measured}) if measured else (lambda _: None)
    _add(acc, T0, _flows(), lookup)
    _add(acc, T0 + timedelta(minutes=15), _flows(0.0, 1000.0), lookup)
    assert acc._flows[0].throughput_dc_kwh == pytest.approx(0.25)


def test_measurement_below_booked_clamps_at_zero():
    acc = NetReturnAccumulator()
    lookup = _lookup(**{T0.isoformat(): MeasuredQuarter(0.0, 0.01, 1.0)})
    _add(acc, T0, _flows(), lookup)
    _add(acc, T0 + timedelta(minutes=10), _flows(0.0, 6000.0), lookup)
    _add(acc, T0 + timedelta(minutes=15), _flows(0.0, 6000.0), lookup)
    assert acc._flows[-1].throughput_dc_kwh == 0.0
    assert acc._flows[-1].discharge_dc_kwh == 0.0


def test_measured_discharge_raises_wear():
    acc = NetReturnAccumulator()
    lookup = _lookup(**{T0.isoformat(): MeasuredQuarter(0.0, 2.0, 1.0)})
    _add(acc, T0, _flows(), lookup)
    today, _ = _add(acc, T0 + timedelta(minutes=15), _flows(0.0, 1000.0), lookup)
    snapshot_only = NetReturnAccumulator()
    _add(snapshot_only, T0, _flows())
    base, _ = _add(snapshot_only, T0 + timedelta(minutes=15), _flows(0.0, 1000.0))
    assert today - base == pytest.approx(-0.1 * (2.0 - 0.25))


def _runner_and_coord(meter):
    coord = MagicMock()
    coord.config = SimpleNamespace(
        battery_round_trip_efficiency_percent=100.0, battery_capacity_kwh=10.0
    )
    coord.entry = SimpleNamespace(data={}, options={})
    coord.read_soc_percent.return_value = 50.0
    coord.priced_quarters.return_value = [
        (T0 + timedelta(minutes=15 * i), 0.0, 0.0, 0.0) for i in range(-1, 4)
    ]
    coord.battery_flow_meter = meter
    runner = ems_runner.ShadowRunner.__new__(ems_runner.ShadowRunner)
    runner.net_return = NetReturnAccumulator()
    runner.plan_execution = MagicMock()
    runner.net_totals = (None, None)
    runner.soc_source_warned = False
    return runner, coord


def test_feed_net_return_passes_the_meter_lookup():
    meter = BatteryFlowMeter(TZ)
    runner, coord = _runner_and_coord(meter)
    view = SimpleNamespace(tz=TZ)
    # Feed the meter with 4 kW discharge over the whole quarter.
    for minute in range(0, 31):
        meter.add_sample(T0 + timedelta(minutes=minute), -4000.0)
    coord.read_flows.return_value = _flows()
    runner.feed_net_return(coord, T0, view)
    coord.read_flows.return_value = _flows(0.0, 100.0)
    runner.feed_net_return(coord, T0 + timedelta(minutes=15), view)
    (step,) = runner.net_return._flows
    assert meter.closed_quarter(T0) is not None
    assert step.discharge_dc_kwh == pytest.approx(
        meter.closed_quarter(T0).discharge_kwh
    )
    assert step.discharge_dc_kwh > 0.5


def test_feed_net_return_ignores_a_non_meter_attribute():
    runner, coord = _runner_and_coord(MagicMock())
    view = SimpleNamespace(tz=TZ)
    coord.read_flows.return_value = _flows()
    runner.feed_net_return(coord, T0, view)
    coord.read_flows.return_value = _flows(0.0, 4000.0)
    runner.feed_net_return(coord, T0 + timedelta(minutes=15), view)
    (step,) = runner.net_return._flows
    assert step.discharge_dc_kwh == pytest.approx(1.0)
