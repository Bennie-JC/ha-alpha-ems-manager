"""Pure tests of the plan-versus-execution record (invented data)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
    PlanExecutionTrace,
)

T0 = datetime(2030, 1, 1, 10, 0, tzinfo=UTC)


def _feed(trace, start, minutes, charge_w, discharge_w=0.0):
    for m in range(minutes + 1):
        trace.sample(start + timedelta(minutes=m), charge_w, discharge_w)


def test_constant_charge_gives_half_kwh_and_zero_deviation() -> None:
    trace = PlanExecutionTrace()
    trace.plan(T0, 0.5)
    _feed(trace, T0, 14, 2000.0)
    trace.sample(T0 + timedelta(minutes=15), 2000.0, 0.0)
    (q,) = trace.traces
    assert q.measured_battery_kwh == pytest.approx(0.5, abs=0.01)
    assert q.samples == 15
    summary = trace.summary()
    assert summary["mean_abs_deviation_kwh"] == pytest.approx(0.0, abs=0.01)
    assert summary["unmeasured_quarters"] == 0


def test_discharge_is_negative() -> None:
    trace = PlanExecutionTrace()
    trace.plan(T0, -0.5)
    _feed(trace, T0, 14, 0.0, 2000.0)
    trace.close(T0 + timedelta(minutes=15))
    assert trace.traces[0].measured_battery_kwh == pytest.approx(-0.5, abs=0.01)


def test_a_single_sample_plus_a_close_is_measured() -> None:
    """AC-2: one sample is held to the quarter end, never reported as unmeasured."""
    trace = PlanExecutionTrace()
    trace.plan(T0, 0.5)
    trace.sample(T0 + timedelta(minutes=3), 2000.0, 0.0)
    trace.close(T0 + timedelta(minutes=15))
    (q,) = trace.traces
    assert q.measured_battery_kwh == pytest.approx(2.0 * 12 / 60)
    assert trace.summary()["unmeasured_quarters"] == 0


def test_early_stopped_quarters_give_a_non_zero_deviation() -> None:
    """AC-6: a day of single-sample quarters is no longer all unmeasured."""
    trace = PlanExecutionTrace()
    for i in range(4):
        start = T0 + timedelta(minutes=15 * i)
        trace.plan(start, 0.5)
        trace.sample(start + timedelta(minutes=1), 1000.0, 0.0)
    trace.close(T0 + timedelta(minutes=60))
    summary = trace.summary()
    assert summary["quarters"] == 4
    assert summary["unmeasured_quarters"] == 0
    assert summary["mean_abs_deviation_kwh"] > 0.0


def test_missing_flows_are_not_sampled() -> None:
    trace = PlanExecutionTrace()
    trace.plan(T0, 0.5)
    trace.sample(T0, None, None)
    trace.close(T0 + timedelta(minutes=15))
    assert not trace.traces


def test_ring_is_capped_at_96() -> None:
    trace = PlanExecutionTrace()
    for i in range(100):
        start = T0 + timedelta(minutes=15 * i)
        trace.plan(start, 0.0)
        trace.sample(start, 0.0, 0.0)
        trace.sample(start + timedelta(minutes=5), 0.0, 0.0)
    trace.close(T0 + timedelta(minutes=15 * 100))
    assert len(trace.traces) == 96
    assert trace.traces[0].slot_start == T0 + timedelta(minutes=60)


def test_signed_bias_and_summary_keys() -> None:
    trace = PlanExecutionTrace()
    trace.plan(T0, 1.0)
    _feed(trace, T0, 14, 2000.0)
    trace.close(T0 + timedelta(minutes=15))
    summary = trace.summary()
    assert set(summary) == {
        "quarters",
        "mean_abs_deviation_kwh",
        "mean_signed_bias_kwh",
        "unmeasured_quarters",
        "mean_abs_power_error_kw",
        "mean_grid_kw",
        "median_first_response_s",
    }
    assert summary["mean_signed_bias_kwh"] == pytest.approx(-0.5, abs=0.02)


def _powered(trace, command_kw, grid=(1000.0, 0.0), reply_after_min=2):
    trace.plan(T0, 0.5)
    trace.command(T0, command_kw)
    for m in range(15):
        w = 3000.0 if m >= reply_after_min else 0.0
        trace.sample(T0 + timedelta(minutes=m), w, 0.0, grid[0], grid[1])
    trace.close(T0 + timedelta(minutes=15))
    return trace.traces[0]


def test_first_response_and_measured_battery_mean() -> None:
    q = _powered(PlanExecutionTrace(), 3.0)
    assert q.first_response_s == pytest.approx(120, abs=1)
    assert q.commanded_battery_kw == 3.0
    assert q.measured_battery_kw == pytest.approx(13 * 3.0 / 15)


def test_grid_import_positive_and_export_negative() -> None:
    assert _powered(PlanExecutionTrace(), 3.0).measured_grid_kw == pytest.approx(1.0)
    q = _powered(PlanExecutionTrace(), 3.0, grid=(0.0, 1500.0))
    assert q.measured_grid_kw == pytest.approx(-1.5)


def test_without_command_fields_are_none_and_excluded() -> None:
    trace = PlanExecutionTrace()
    trace.plan(T0, 0.5)
    _feed(trace, T0, 14, 2000.0)
    trace.close(T0 + timedelta(minutes=15))
    q = trace.traces[0]
    assert q.commanded_battery_kw is None
    assert q.first_response_s is None
    summary = trace.summary()
    assert summary["mean_abs_power_error_kw"] is None
    assert summary["median_first_response_s"] is None
    assert summary["mean_grid_kw"] is None


def test_power_aggregates_are_numbers() -> None:
    trace = PlanExecutionTrace()
    _powered(trace, 3.0)
    summary = trace.summary()
    assert summary["mean_abs_power_error_kw"] == pytest.approx(3.0 * 2 / 15)
    assert summary["mean_grid_kw"] == pytest.approx(1.0)
    assert summary["median_first_response_s"] == pytest.approx(120, abs=1)


def test_late_command_measures_response_from_the_command() -> None:
    trace = PlanExecutionTrace()
    trace.plan(T0, 0.5)
    trace.sample(T0, 3000.0, 0.0)
    trace.command(T0 + timedelta(minutes=5), 3.0)
    for m in (5, 6, 7):
        trace.sample(T0 + timedelta(minutes=m), 3000.0 if m == 7 else 0.0, 0.0)
    trace.close(T0 + timedelta(minutes=15))
    assert trace.traces[0].first_response_s == pytest.approx(120, abs=1)


def test_unplanned_quarter_is_taken_once_and_close_returns_none() -> None:
    trace = PlanExecutionTrace()
    _feed(trace, T0, 14, 2000.0)
    assert trace.close(T0 + timedelta(minutes=15)) is None
    unplanned = trace.last_unplanned
    assert unplanned is not None
    assert unplanned.slot_start == T0
    assert unplanned.samples == 15
    assert unplanned.measured_battery_kw == pytest.approx(2.0)
    assert trace.take_unplanned() is unplanned
    assert trace.take_unplanned() is None
    assert not trace.traces


def test_planned_quarter_leaves_no_unplanned_and_clears_the_old_one() -> None:
    trace = PlanExecutionTrace()
    _feed(trace, T0, 3, 2000.0)
    trace.close(T0 + timedelta(minutes=15))
    assert trace.last_unplanned is not None
    nxt = T0 + timedelta(minutes=15)
    trace.plan(nxt, 0.5)
    _feed(trace, nxt, 3, 2000.0)
    assert trace.close(nxt + timedelta(minutes=15)) is not None
    assert trace.take_unplanned() is None
