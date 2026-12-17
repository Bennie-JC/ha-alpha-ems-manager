"""The runner feeds action, import price and SoC into the plan-execution trace."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.normalization import PowerFlows

from ..test_ems_runner_committed import _real_step_solver as _step_solver
from ..test_ems_shadow_runner import NOW, _coordinator, _view

SLOT = ems_runner._quarter_floor(NOW)


def _real_step_solver(import_kwh, export_kwh, discharge_kwh):
    """The committed-test solver, with the plan field the row translation reads."""
    inner = _step_solver(import_kwh, export_kwh, discharge_kwh)

    def solver(problem, limit):
        plan = inner(problem, limit)
        plan.simultaneous_steps = ()
        return plan

    return solver


def _flows() -> PowerFlows:
    return PowerFlows(
        house_load_w=1000.0,
        pv_w=0.0,
        battery_charge_w=0.0,
        battery_discharge_w=0.0,
        grid_import_w=1000.0,
        grid_export_w=0.0,
    )


def _planned(coord):
    asyncio.run(coord.ems_shadow.async_run(coord, NOW, _view()))
    return coord.ems_shadow


def _feed_quarter(coord, runner, soc):
    """Sample the planned quarter twice, then one sample in the next quarter."""
    coord.read_flows = _flows
    coord.read_soc_percent = lambda: soc
    for minute in (8, 14):
        runner.feed_net_return(coord, SLOT + timedelta(minutes=minute), _view())
    coord.read_soc_percent = lambda: 99.0
    runner.feed_net_return(coord, SLOT + timedelta(minutes=16), _view())
    return runner.plan_execution.traces[-1]


def test_closed_trace_carries_action_price_and_soc() -> None:
    coord = _coordinator(_real_step_solver(0.1, 0.0, 0.0))
    runner = _planned(coord)
    record = runner.plan_execution._planned[SLOT]
    assert record.action is not None
    assert record.price is not None
    expected_action, expected_price = record.action, record.price
    coord.read_flows = _flows
    # the runner reads the SoC more than once per refresh: key it on the minute
    for minute, soc in ((8, 40.0), (14, 42.0), (16, 99.0)):
        coord.read_soc_percent = lambda soc=soc: soc
        runner.feed_net_return(coord, SLOT + timedelta(minutes=minute), _view())
    trace = runner.plan_execution.traces[-1]
    assert trace.slot_start == SLOT
    assert trace.planned_action == expected_action
    assert trace.price == pytest.approx(expected_price)
    assert (trace.soc_start_pct, trace.soc_end_pct) == (40.0, 42.0)
    assert trace.command_written is False


def test_price_comes_from_the_problem_import_price(monkeypatch) -> None:
    coord = _coordinator(_real_step_solver(0.1, 0.0, 0.0))
    runner = _planned(coord)
    prices = []
    real = runner.plan_execution.plan

    def spy(*args, **kwargs):
        prices.append(kwargs["price"])
        return real(*args, **kwargs)

    monkeypatch.setattr(runner.plan_execution, "plan", spy)
    asyncio.run(runner.async_run(coord, NOW + timedelta(minutes=1), _view()))
    assert len(prices) == 1
    assert isinstance(prices[0], float)
    assert prices[0] > 0


def test_failing_reads_leave_none_and_do_not_raise(monkeypatch) -> None:
    def boom(*_args, **_kwargs):
        raise RuntimeError("no rows")

    monkeypatch.setattr(ems_runner, "plan_to_quarter_rows", boom)
    coord = _coordinator(_real_step_solver(0.1, 0.0, 0.0))
    runner = _planned(coord)
    record = runner.plan_execution._planned[SLOT]
    assert record.action is None  # the plan record itself is still written
    coord.read_flows = _flows

    def raising():
        raise RuntimeError("soc unreadable")

    coord.read_soc_percent = raising
    for minute in (8, 14, 16):
        runner.feed_net_return(coord, SLOT + timedelta(minutes=minute), _view())
    trace = runner.plan_execution.traces[-1]
    assert trace.planned_action is None
    assert trace.soc_start_pct is None
    assert trace.soc_end_pct is None
    assert trace.planned_battery_kwh == record.battery_kwh


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), None])
def test_non_finite_soc_is_dropped(bad) -> None:
    coord = _coordinator(_real_step_solver(0.1, 0.0, 0.0))
    runner = _planned(coord)
    trace = _feed_quarter(coord, runner, bad)
    assert trace.soc_start_pct is None
    assert trace.soc_end_pct is None


def test_closed_trace_takes_battery_values_from_the_coordinator_flow_meter() -> None:
    from custom_components.alpha_ems_manager.ems.insight.battery_flow_meter import (
        BatteryFlowMeter,
    )

    coord = _coordinator(_real_step_solver(0.1, 0.0, 0.0))
    runner = _planned(coord)
    meter = BatteryFlowMeter(SLOT.tzinfo)
    coord.battery_flow_meter = meter
    coord.read_flows = _flows  # instant samples say 0 W battery
    coord.read_soc_percent = lambda: 50.0
    for minute in range(0, 17):
        moment = SLOT + timedelta(minutes=minute)
        meter.add_sample(moment, -8000.0)  # the meter saw an 8 kW discharge
        runner.feed_net_return(coord, moment, _view())
    trace = runner.plan_execution.traces[-1]
    assert trace.measured_reason is None
    assert trace.measured_battery_kwh == pytest.approx(-2.0, abs=0.05)
    assert trace.measured_battery_kw == pytest.approx(-8.0, abs=0.2)


def test_closed_trace_without_a_flow_meter_has_no_value_and_a_reason() -> None:
    coord = _coordinator(_real_step_solver(0.1, 0.0, 0.0))
    runner = _planned(coord)
    trace = _feed_quarter(coord, runner, 40.0)
    assert trace.measured_battery_kwh is None
    assert trace.measured_battery_kw is None
    assert trace.measured_reason == "no_meter"
