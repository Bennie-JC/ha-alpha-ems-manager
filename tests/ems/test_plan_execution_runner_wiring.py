"""The runner feeds action, import price and SoC into the plan-execution trace."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.insight.battery_flow_meter import (
    BatteryFlowMeter,
)
from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
    UnplannedQuarter,
)
from custom_components.alpha_ems_manager.ems.insight.reconcile_campaign import (
    trace_samples,
)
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


def _feed_quarter(coord, runner, soc, next_soc=99.0):
    """Sample the planned quarter twice, then one sample in the next quarter."""
    coord.read_flows = _flows
    coord.read_soc_percent = lambda: soc
    for minute in (8, 14):
        runner.feed_net_return(coord, SLOT + timedelta(minutes=minute), _view())
    coord.read_soc_percent = lambda: next_soc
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
    assert (trace.soc_start_pct, trace.soc_end_pct) == (40.0, 99.0)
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
    trace = _feed_quarter(coord, runner, bad, next_soc=bad)
    assert trace.soc_start_pct is None
    assert trace.soc_end_pct is None


CONSUMERS = (
    "_record_closed_quarter",
    "_learn_achievable_power",
    "_record_wear_exposure",
    "_update_advice",
    "_update_reserve_raise",
)


def _spy_consumers(runner) -> dict[str, list]:
    """Record the quarter each consumer receives (instead of running it)."""
    seen: dict[str, list] = {name: [] for name in CONSUMERS}
    for name in CONSUMERS:

        def spy(coordinator, trace, *rest, _name=name):
            seen[_name].append(trace)

        setattr(runner, name, spy)
    return seen


def _metered_quarter(meter_first: bool):
    """Feed one planned quarter; the meter sees an 8 kW discharge.

    The instant flows the runner samples say 0 W battery. At the first sample
    of the next quarter the meter is fed before (``meter_first``) or after
    ``feed_net_return``; one more refresh follows a minute later.
    """
    coord = _coordinator(_real_step_solver(0.1, 0.0, 0.0))
    runner = _planned(coord)
    meter = BatteryFlowMeter(SLOT.tzinfo)
    coord.battery_flow_meter = meter
    coord.read_flows = _flows
    coord.read_soc_percent = lambda: 50.0
    seen = _spy_consumers(runner)
    for minute in range(15):
        moment = SLOT + timedelta(minutes=minute)
        meter.add_sample(moment, -8000.0)
        runner.feed_net_return(coord, moment, _view())
    boundary = SLOT + timedelta(minutes=15)
    if meter_first:
        meter.add_sample(boundary, -8000.0)
        runner.feed_net_return(coord, boundary, _view())
    else:
        runner.feed_net_return(coord, boundary, _view())
        # the meter has not closed the quarter yet: nothing reached a consumer
        assert runner.plan_execution.traces[-1].measured_reason == "pending"
        assert all(not quarters for quarters in seen.values())
        meter.add_sample(boundary, -8000.0)
    later = boundary + timedelta(minutes=1)
    meter.add_sample(later, -8000.0)
    runner.feed_net_return(coord, later, _view())
    return runner, seen


@pytest.mark.parametrize("meter_first", [True, False])
def test_both_orders_resolve_the_same_value_from_the_meter(meter_first) -> None:
    """AC-9: meter sample before or after feed_net_return at the boundary."""
    runner, _ = _metered_quarter(meter_first)
    trace = runner.plan_execution.traces[-1]
    assert trace.slot_start == SLOT
    assert trace.measured_reason is None
    assert trace.measured_source == "integrated"
    assert trace.measured_coverage == pytest.approx(1.0)
    assert trace.measured_battery_kwh == pytest.approx(-2.0)
    assert trace.measured_battery_kw == pytest.approx(-8.0)
    assert not runner.pending_quarters


def test_both_orders_give_identical_traces() -> None:
    first, _ = _metered_quarter(True)
    after, _ = _metered_quarter(False)
    # The meter's last sample depends on when the quarter resolved (documented).
    no_source = {"last_value": None, "last_value_at": None}
    assert replace(first.plan_execution.traces[-1], **no_source) == replace(
        after.plan_execution.traces[-1], **no_source
    )


@pytest.mark.parametrize("meter_first", [True, False])
def test_every_consumer_reads_the_resolved_quarter_once(meter_first) -> None:
    """AC-6: evidence, learners, advice, reserve and wear read the meter value."""
    runner, seen = _metered_quarter(meter_first)
    for name in CONSUMERS:
        (trace,) = seen[name]
        assert trace.measured_battery_kw == pytest.approx(-8.0), name
        assert trace.measured_reason is None, name
    # the reconcile ledger and the deviation summary read the resolved ring
    (sample,) = trace_samples([runner.plan_execution.traces[-1]])
    assert sample.measured_charge_kwh == 0.0
    assert runner.plan_execution.summary()["unmeasured_quarters"] == 0


def test_closed_trace_without_a_flow_meter_has_no_value_and_a_reason() -> None:
    coord = _coordinator(_real_step_solver(0.1, 0.0, 0.0))
    runner = _planned(coord)
    trace = _feed_quarter(coord, runner, 40.0)
    assert trace.measured_battery_kwh is None
    assert trace.measured_battery_kw is None
    assert trace.measured_reason == "no_meter"
    assert not runner.pending_quarters


def test_meter_that_never_holds_the_quarter_resolves_as_no_samples() -> None:
    """A pending quarter resolves after MAX_SAMPLE_GAP_SECONDS; None is unmeasured."""
    coord = _coordinator(_real_step_solver(0.1, 0.0, 0.0))
    runner = _planned(coord)
    coord.battery_flow_meter = BatteryFlowMeter(SLOT.tzinfo)  # never fed
    coord.read_flows = _flows
    coord.read_soc_percent = lambda: 50.0
    seen = _spy_consumers(runner)
    for minute in (8, 14, 16, 19):
        runner.feed_net_return(coord, SLOT + timedelta(minutes=minute), _view())
    assert runner.plan_execution.traces[-1].measured_reason == "pending"
    assert not seen["_record_closed_quarter"]
    runner.feed_net_return(coord, SLOT + timedelta(minutes=20), _view())
    trace = runner.plan_execution.traces[-1]
    assert trace.measured_reason == "no_samples"
    assert trace.measured_battery_kwh is None
    (recorded,) = seen["_record_closed_quarter"]
    assert recorded.measured_reason == "no_samples"
    (sample,) = trace_samples([trace])
    assert sample.measured_charge_kwh is None
    assert runner.plan_execution.summary()["unmeasured_quarters"] == 1


def test_unplanned_quarter_reaches_wear_exposure_only_once_resolved() -> None:
    """AC-10: the unplanned quarter carries the meter's power, never an instant."""
    coord = _coordinator(_real_step_solver(0.1, 0.0, 0.0))
    runner = _planned(coord)
    meter = BatteryFlowMeter(SLOT.tzinfo)
    coord.battery_flow_meter = meter
    coord.read_flows = _flows
    coord.read_soc_percent = lambda: 50.0
    seen = _spy_consumers(runner)
    nxt = SLOT + timedelta(minutes=15)  # no plan was recorded for this quarter
    runner.plan_execution._planned.pop(nxt, None)
    for minute in range(15):
        moment = nxt + timedelta(minutes=minute)
        meter.add_sample(moment, 4000.0)
        runner.feed_net_return(coord, moment, _view())
    boundary = nxt + timedelta(minutes=15)
    runner.feed_net_return(coord, boundary, _view())
    assert not [q for q in seen["_record_wear_exposure"] if q.slot_start == nxt]
    meter.add_sample(boundary, 4000.0)
    runner.feed_net_return(coord, boundary + timedelta(minutes=1), _view())
    (unplanned,) = [q for q in seen["_record_wear_exposure"] if q.slot_start == nxt]
    assert isinstance(unplanned, UnplannedQuarter)
    assert unplanned.measured_battery_kw == pytest.approx(4.0)
    assert unplanned.measured_reason is None


class _FakeStore:
    def __init__(self, fail: bool = False) -> None:
        self.days: dict = {}
        self.fail = fail

    def get_day(self, day):
        return self.days.get(day)

    def merge_section(self, day, section, merged) -> bool:
        if self.fail:
            raise RuntimeError("store down")
        self.days.setdefault(day, {})[section] = merged
        return True


def _unplanned_runner(store):
    coord = _coordinator(_real_step_solver(0.1, 0.0, 0.0))
    coord.evidence_store = store
    runner = _planned(coord)
    meter = BatteryFlowMeter(SLOT.tzinfo)
    coord.battery_flow_meter = meter
    coord.read_flows = _flows
    coord.read_soc_percent = lambda: 50.0
    seen = _spy_consumers(runner)
    nxt = SLOT + timedelta(minutes=15)
    runner.plan_execution._planned.pop(nxt, None)
    for minute in range(15):
        moment = nxt + timedelta(minutes=minute)
        meter.add_sample(moment, 4000.0)
        runner.feed_net_return(coord, moment, _view())
    boundary = nxt + timedelta(minutes=15)
    runner.feed_net_return(coord, boundary, _view())
    meter.add_sample(boundary, 4000.0)
    runner.feed_net_return(coord, boundary + timedelta(minutes=1), _view())
    return runner, seen, nxt


def test_unplanned_quarter_leaves_a_no_plan_history_row() -> None:
    """AC-1/2/3: row with reason no_plan, measured power; later gap fill keeps it."""
    store = _FakeStore()
    runner, seen, nxt = _unplanned_runner(store)
    ((day, section),) = store.days.items()
    ((key, row),) = section["quarter_history"]["quarters"].items()
    assert row["quarter_start"] == nxt.isoformat()
    assert row["measured_reason"] == "no_plan"
    assert row["planned_action"] is None
    assert row["measured_battery_kw"] == pytest.approx(4.0)
    assert "steering" in row and "battery_held" in row
    assert [q for q in seen["_record_wear_exposure"] if q.slot_start == nxt]
    from custom_components.alpha_ems_manager.ems.insight.evidence_sections import (
        SECTION_QUARTER_HISTORY,
    )

    runner._fill_history_gaps(
        store,
        SimpleNamespace(slot_start=nxt + timedelta(hours=1)),
        day,
        dt_util.DEFAULT_TIME_ZONE,
    )
    kept = store.days[day][SECTION_QUARTER_HISTORY]["quarters"][key]
    assert kept["measured_reason"] == "no_plan"
    assert (
        store.days[day][SECTION_QUARTER_HISTORY]["quarters"]["00:00"]["measured_reason"]
        == "no_trace"
    )


def test_failing_no_plan_history_write_keeps_the_wear_exposure() -> None:
    """AC-5: a store that raises does not stop the run or the wear counter."""
    _, seen, nxt = _unplanned_runner(_FakeStore(fail=True))
    assert [q for q in seen["_record_wear_exposure"] if q.slot_start == nxt]


# --- #3278: the history books the plan view's modelled self-consumption -------


def _modelled_hold_runner(*, modelled: bool):
    """Plan whose quarter 0 is a plain LP hold; optionally modelled as self-consume."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.const import DECISION_MODEL_SELF_CONSUME
    from custom_components.alpha_ems_manager.ems_plan_view import iso_utc

    coord = _coordinator(_real_step_solver(0.2, 0.0, 0.0))
    if modelled:
        coord._hold_execution_record = SimpleNamespace(
            quarter_start=iso_utc(SLOT),
            decision=DECISION_MODEL_SELF_CONSUME,
            reason="test",
        )
    return coord, _planned(coord)


def _series_row0(coord):
    from custom_components.alpha_ems_manager.ems_plan_view import lp_series_rows

    view = coord.ems_shadow.last_plan_view
    return lp_series_rows(
        view,
        None,
        True,
        hold_execution=getattr(coord, "hold_execution_record", None),
        max_discharge_kw=coord.config.battery_max_discharge_kw,
    )[0]


def test_3278_modelled_self_consume_is_booked_not_hold_zero(monkeypatch) -> None:
    from custom_components.alpha_ems_manager import sensor

    # a coordinator stub has no battery plan: the series needs no floor or limits
    monkeypatch.setattr(sensor, "_financial_cap_active", lambda _c: False)
    coord, runner = _modelled_hold_runner(modelled=True)
    step0 = coord.ems_shadow.last_plan_view.plan.steps[0]
    # the LP step itself carries no battery flow: this is what was booked before
    assert step0.charge_ac_kwh - step0.discharge_ac_kwh == 0.0
    row = _series_row0(coord)
    assert row["action"] == "self_consume" and row["battery_kw"] < 0
    booked = runner.plan_execution._planned[SLOT].battery_kwh
    # AC side, discharge negative, the series row's own energy (AC-2, AC-4)
    assert booked == pytest.approx(row["battery_kw"] * 0.25)
    assert booked < 0
    # the hold counter input is untouched
    assert runner.plan_execution._planned[SLOT].no_command is True


def test_3278_a_plain_hold_without_modelled_flow_still_books_zero() -> None:
    coord, runner = _modelled_hold_runner(modelled=False)
    assert _series_row0(coord)["action"] == "hold"
    assert runner.plan_execution._planned[SLOT].battery_kwh == 0.0


def test_3278_executing_the_modelled_energy_leaves_no_gap(monkeypatch) -> None:
    from custom_components.alpha_ems_manager import sensor

    monkeypatch.setattr(sensor, "_financial_cap_active", lambda _c: False)
    coord, runner = _modelled_hold_runner(modelled=True)
    trace_plan = runner.plan_execution
    # the quarter executes exactly what the plan view models (AC side)
    executed = _series_row0(coord)["battery_kw"] * 0.25
    assert executed < 0
    discharge_w = -executed / 0.25 * 1000.0
    trace_plan.sample(SLOT + timedelta(minutes=8), 0.0, discharge_w)
    trace_plan.sample(SLOT + timedelta(minutes=16), 0.0, discharge_w)
    trace_plan.resolve(SLOT, executed * 4, executed, "meter", None, 1.0)
    summary = trace_plan.summary()
    assert summary["quarters"] == 1
    assert summary["mean_abs_deviation_kwh"] <= 0.01
    assert abs(summary["mean_signed_bias_kwh"]) <= 0.01


def test_resolved_quarter_carries_the_meter_source_info() -> None:
    """The runner puts the meter's real source() on the resolved trace."""
    coord = _coordinator(_real_step_solver(0.1, 0.0, 0.0))
    runner = _planned(coord)
    meter = BatteryFlowMeter(SLOT.tzinfo, "sensor.battery_power_placeholder")
    coord.battery_flow_meter = meter
    coord.read_flows = _flows
    coord.read_soc_percent = lambda: 50.0
    for minute in range(15):
        moment = SLOT + timedelta(minutes=minute)
        meter.add_sample(moment, -8000.0)
        runner.feed_net_return(coord, moment, _view())
    boundary = SLOT + timedelta(minutes=15)
    meter.add_sample(boundary, -7500.0)
    runner.feed_net_return(coord, boundary, _view())
    trace = runner.plan_execution.traces[-1]
    assert trace.slot_start == SLOT
    assert trace.measured_reason is None
    assert trace.source_entity_id == "sensor.battery_power_placeholder"
    assert trace.last_value == -7500.0
    assert trace.last_value_at == boundary


def test_unfed_meter_quarter_keeps_entity_id_and_no_value() -> None:
    coord = _coordinator(_real_step_solver(0.1, 0.0, 0.0))
    runner = _planned(coord)
    coord.battery_flow_meter = BatteryFlowMeter(
        SLOT.tzinfo, "sensor.battery_power_placeholder"
    )
    coord.read_flows = _flows
    coord.read_soc_percent = lambda: 50.0
    for minute in (8, 14, 16, 19, 20):
        runner.feed_net_return(coord, SLOT + timedelta(minutes=minute), _view())
    trace = runner.plan_execution.traces[-1]
    assert trace.measured_reason == "no_samples"
    assert trace.source_entity_id == "sensor.battery_power_placeholder"
    assert trace.last_value is None and trace.last_value_at is None


def test_no_meter_quarter_has_no_source_info() -> None:
    coord = _coordinator(_real_step_solver(0.1, 0.0, 0.0))
    runner = _planned(coord)
    trace = _feed_quarter(coord, runner, 40.0)
    assert trace.source_entity_id is None and trace.last_value is None


def test_closed_quarter_hands_the_battery_spec_to_the_trace(monkeypatch) -> None:
    """#5198: the runner cycle sets ``battery_spec``; it caps ``daily_not_executed``."""
    from custom_components.alpha_ems_manager.ems.assets.battery import (
        BatterySpec,
        EfficiencyBand,
    )
    from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
        QuarterTrace,
    )

    spec = BatterySpec(capacity_kwh=3.0, bands=(EfficiencyBand(5.0, 0.9, 0.9),))
    seen: list[object] = []

    def fake_spec(coordinator, now):
        seen.append(coordinator)
        return spec

    monkeypatch.setattr(ems_runner, "baseline_battery_spec", fake_spec)
    coord = _coordinator(_real_step_solver(0.1, 0.0, 0.0))
    runner = _planned(coord)
    assert runner.plan_execution.battery_spec is None
    _feed_quarter(coord, runner, 40.0)
    assert runner.plan_execution.battery_spec is spec
    assert seen and seen[-1] is coord
    # A not-executed charge quarter in the ring is capped by that spec:
    # (0.95 - 0.40) * 3 kWh / 0.9 = 1.833 kWh, not the raw 8 kWh.
    ring = runner.plan_execution
    day = ring._last_day
    tz = ring._tz
    start = SLOT.astimezone(tz).replace(hour=0, minute=0)
    ring.traces.clear()
    for i in range(4):
        ring.traces.append(
            QuarterTrace(
                start + timedelta(minutes=15 * i),
                2.0,
                0.0,
                15,
                soc_start_pct=40.0 if i == 0 else None,
            )
        )
    assert start.date() == day
    gap = ring.summary()["daily_not_executed"]["charge"]
    assert gap["gap_kwh"] == pytest.approx(1.8333, abs=1e-3)
    assert gap["gap_raw_kwh"] == pytest.approx(8.0)
