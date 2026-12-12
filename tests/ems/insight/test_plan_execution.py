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


def test_fewer_than_two_samples_is_unmeasured() -> None:
    trace = PlanExecutionTrace()
    trace.plan(T0, 0.5)
    trace.sample(T0 + timedelta(minutes=3), 2000.0, 0.0)
    trace.close(T0 + timedelta(minutes=15))
    (q,) = trace.traces
    assert q.measured_battery_kwh is None
    summary = trace.summary()
    assert summary["unmeasured_quarters"] == 1
    assert summary["mean_abs_deviation_kwh"] == 0.0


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
    }
    assert summary["mean_signed_bias_kwh"] == pytest.approx(-0.5, abs=0.02)
