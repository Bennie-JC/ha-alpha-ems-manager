"""Pure tests of the plan-versus-execution record (invented data)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.const import MIN_QUARTER_COVERAGE
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.insight.battery_flow_meter import (
    BatteryFlowMeter,
    MeasuredQuarter,
    resolve_quarter_measurement,
)
from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
    ACTION_NATIVE,
    HOLD_LEAK_KWH_THRESHOLD,
    NOT_EXECUTED_MIN_PLANNED_KWH,
    REASON_PENDING,
    PlanExecutionTrace,
    QuarterTrace,
    daily_not_executed,
    hold_leak_kwh,
)

T0 = datetime(2030, 1, 1, 10, 0, tzinfo=UTC)


class _Metered(PlanExecutionTrace):
    """A trace resolved from a real flow meter, as the runner resolves it."""

    def __init__(self) -> None:
        super().__init__()
        self.meter = BatteryFlowMeter(UTC)
        self._power: float | None = None

    def _resolve_closed(self, closed) -> None:
        if closed is not None:
            m = resolve_quarter_measurement(
                self.meter.closed_quarter(closed.slot_start), MIN_QUARTER_COVERAGE
            )
            self.resolve(
                closed.slot_start, m.kw, m.kwh, m.source, m.reason, m.coverage, m.abs_kw
            )
        if self.last_unplanned is not None:
            m = resolve_quarter_measurement(
                self.meter.closed_quarter(self.last_unplanned.slot_start),
                MIN_QUARTER_COVERAGE,
            )
            self.last_unplanned = replace(
                self.last_unplanned, measured_battery_kw=m.kw, measured_reason=m.reason
            )

    def sample(self, now, charge_w, discharge_w, *args, **kwargs):
        if charge_w is not None or discharge_w is not None:
            self._power = (charge_w or 0.0) - (discharge_w or 0.0)
            self.meter.add_sample(now, self._power)
        closed = super().sample(now, charge_w, discharge_w, *args, **kwargs)
        self._resolve_closed(closed)
        return closed

    def close(self, now, *args, **kwargs):
        if self._power is not None:
            # The next quarter's first sample closes the meter quarter.
            self.meter.add_sample(now, self._power)
        closed = super().close(now, *args, **kwargs)
        self._resolve_closed(closed)
        return closed


def _feed(trace, start, minutes, charge_w, discharge_w=0.0):
    for m in range(minutes + 1):
        trace.sample(start + timedelta(minutes=m), charge_w, discharge_w)


def test_constant_charge_gives_half_kwh_and_zero_deviation() -> None:
    trace = _Metered()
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
    trace = _Metered()
    trace.plan(T0, -0.5)
    _feed(trace, T0, 14, 0.0, 2000.0)
    trace.close(T0 + timedelta(minutes=15))
    assert trace.traces[0].measured_battery_kwh == pytest.approx(-0.5, abs=0.01)


def test_a_single_sample_quarter_is_low_coverage_not_held_forward() -> None:
    """One sample never fills the quarter: no value, a reason, no hold."""
    trace = _Metered()
    trace.plan(T0, 0.5)
    trace.sample(T0 + timedelta(minutes=3), 2000.0, 0.0)
    trace.close(T0 + timedelta(minutes=15))
    (q,) = trace.traces
    assert q.measured_battery_kwh is None
    assert q.measured_battery_kw is None
    assert q.mean_abs_battery_kw is None
    assert q.measured_reason == "low_coverage"
    assert q.measured_coverage is not None
    assert q.measured_coverage < MIN_QUARTER_COVERAGE
    assert trace.summary()["unmeasured_quarters"] == 1


def test_early_stopped_quarters_are_unmeasured_with_a_reason() -> None:
    trace = _Metered()
    for i in range(4):
        start = T0 + timedelta(minutes=15 * i)
        trace.plan(start, 0.5)
        trace.sample(start + timedelta(minutes=1), 1000.0, 0.0)
    trace.close(T0 + timedelta(minutes=60))
    summary = trace.summary()
    assert summary["quarters"] == 4
    assert summary["unmeasured_quarters"] == 4
    assert {q.measured_reason for q in trace.traces} == {"low_coverage"}


def _closed(planned=True):
    """A quarter of +1 kW instant samples, closed but not resolved."""
    trace = PlanExecutionTrace()
    if planned:
        trace.plan(T0, 0.5)
    trace.sample(T0, 1000.0, 0.0)
    closed = trace.sample(T0 + timedelta(minutes=15), 1000.0, 0.0)
    return trace, closed


def _resolved(meter_quarter, planned=True):
    trace, closed = _closed(planned)
    m = resolve_quarter_measurement(meter_quarter, MIN_QUARTER_COVERAGE)
    if closed is None:
        return trace, m
    q = trace.resolve(T0, m.kw, m.kwh, m.source, m.reason, m.coverage, m.abs_kw)
    return trace, q


def test_close_stores_no_instant_measurement_and_is_pending() -> None:
    trace, q = _closed()
    assert q.measured_battery_kw is None
    assert q.measured_battery_kwh is None
    assert q.mean_abs_battery_kw is None
    assert q.measured_reason == REASON_PENDING
    assert q.measured_source is None
    assert trace.summary()["unmeasured_quarters"] == 1


def test_executed_basis_is_dc_when_measured_and_none_otherwise() -> None:
    trace, pending = _closed()
    assert pending.executed_basis is None
    assert trace.summary()["executed_basis"] is None
    held = MeasuredQuarter(charge_kwh=1.0, discharge_kwh=0.0, coverage=1.0)
    trace, q = _resolved(held)
    assert q.measured_battery_kwh is not None
    assert q.executed_basis == "dc"
    assert trace.summary()["executed_basis"] == "dc"


def test_values_come_from_the_meter_and_ignore_the_instant_samples() -> None:
    held = MeasuredQuarter(charge_kwh=0.0, discharge_kwh=2.4, coverage=1.0)
    trace, q = _resolved(held)
    # The instant samples said +1 kW; the meter says 2.4 kWh out.
    assert q.measured_battery_kwh == pytest.approx(-2.4)
    assert q.measured_battery_kw == pytest.approx(-9.6)
    assert q.mean_abs_battery_kw == pytest.approx(9.6)
    assert q.measured_source == "integrated"
    assert q.measured_reason is None
    assert q.measured_coverage == 1.0
    # the ring entry is replaced, so the summary reads the resolved value
    assert trace.traces[0] is q
    assert trace.summary()["unmeasured_quarters"] == 0
    assert trace.summary()["mean_signed_bias_kwh"] == pytest.approx(-2.9)


def test_charge_and_discharge_in_one_quarter_are_netted_and_abs_kept() -> None:
    held = MeasuredQuarter(charge_kwh=0.5, discharge_kwh=0.25, coverage=0.9)
    _, q = _resolved(held)
    assert q.measured_battery_kwh == pytest.approx(0.25)
    assert q.mean_abs_battery_kw == pytest.approx(3.0)


def test_meter_without_the_quarter_gives_no_samples() -> None:
    _, q = _resolved(None)
    assert q.measured_battery_kwh is None
    assert q.measured_battery_kw is None
    assert q.measured_reason == "no_samples"
    assert q.measured_coverage is None
    assert q.measured_source is None


def test_coverage_exactly_at_the_minimum_is_measured() -> None:
    edge = MeasuredQuarter(0.1, 0.0, coverage=MIN_QUARTER_COVERAGE)
    _, q = _resolved(edge)
    assert q.measured_battery_kwh == pytest.approx(0.1)
    low = MeasuredQuarter(0.1, 0.0, coverage=MIN_QUARTER_COVERAGE - 0.01)
    _, q = _resolved(low)
    assert q.measured_battery_kwh is None
    assert q.measured_battery_kw is None
    assert q.measured_reason == "low_coverage"
    assert q.measured_coverage == pytest.approx(MIN_QUARTER_COVERAGE - 0.01)


def test_unplanned_quarter_is_pending_until_resolved() -> None:
    trace, closed = _closed(planned=False)
    assert closed is None
    unplanned = trace.take_unplanned()
    assert unplanned.measured_battery_kw is None
    assert unplanned.measured_reason == REASON_PENDING


def test_resolve_of_a_quarter_no_longer_in_the_ring_returns_none() -> None:
    trace = PlanExecutionTrace()
    assert trace.resolve(T0, 1.0, 0.25, "integrated", None, 1.0) is None


def _hold_day(trace):
    return trace.hold_divergence()["days"][T0.date().isoformat()]


def test_hold_counters_wait_for_resolve_and_follow_the_meter() -> None:
    trace = PlanExecutionTrace()
    trace.plan(T0, 0.0, no_command=True)
    trace.sample(T0, 0.0, 0.0)
    trace.sample(T0 + timedelta(minutes=15), 0.0, 0.0)
    # the instant samples said 0 kW: nothing is counted before resolve
    assert trace.hold_divergence()["days"] == {}
    held = MeasuredQuarter(charge_kwh=0.0, discharge_kwh=1.0, coverage=1.0)
    m = resolve_quarter_measurement(held, MIN_QUARTER_COVERAGE)
    trace.resolve(T0, m.kw, m.kwh, m.source, m.reason, m.coverage, m.abs_kw)
    day = _hold_day(trace)
    assert day["quarters"] == 1
    assert day["battery_divergent_quarters"] == 1
    # a second resolve of the same quarter does not count it twice
    trace.resolve(T0, m.kw, m.kwh, m.source, m.reason, m.coverage, m.abs_kw)
    assert _hold_day(trace)["quarters"] == 1


def test_hold_counters_count_an_unresolved_quarter_as_unmeasured() -> None:
    trace = PlanExecutionTrace()
    trace.plan(T0, 0.0, no_command=True)
    trace.sample(T0, 2000.0, 0.0)
    trace.sample(T0 + timedelta(minutes=15), 2000.0, 0.0)
    m = resolve_quarter_measurement(None, MIN_QUARTER_COVERAGE)
    trace.resolve(T0, m.kw, m.kwh, m.source, m.reason, m.coverage, m.abs_kw)
    day = _hold_day(trace)
    assert day["battery_divergent_quarters"] == 0
    assert day["unmeasured_quarters"] == 1


def test_missing_flows_are_not_sampled() -> None:
    trace = _Metered()
    trace.plan(T0, 0.5)
    trace.sample(T0, None, None)
    trace.close(T0 + timedelta(minutes=15))
    assert not trace.traces


def test_ring_is_capped_at_96() -> None:
    trace = _Metered()
    for i in range(100):
        start = T0 + timedelta(minutes=15 * i)
        trace.plan(start, 0.0)
        trace.sample(start, 0.0, 0.0)
        trace.sample(start + timedelta(minutes=5), 0.0, 0.0)
    trace.close(T0 + timedelta(minutes=15 * 100))
    assert len(trace.traces) == 96
    assert trace.traces[0].slot_start == T0 + timedelta(minutes=60)


def test_signed_bias_and_summary_keys() -> None:
    trace = _Metered()
    trace.plan(T0, 1.0)
    _feed(trace, T0, 14, 2000.0)
    trace.close(T0 + timedelta(minutes=15))
    summary = trace.summary()
    assert set(summary) == {
        "quarters",
        "mean_basis",
        "mean_abs_deviation_kwh",
        "mean_signed_bias_kwh",
        "unmeasured_quarters",
        "mean_abs_power_error_kw",
        "mean_grid_kw",
        "median_first_response_s",
        "executed_basis",
        "hold_divergence",
        "hold_leak",
        "hold_discharge_commanded",
        "daily_not_executed",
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
    q = _powered(_Metered(), 3.0)
    assert q.first_response_s == pytest.approx(120, abs=1)
    assert q.commanded_battery_kw == 3.0
    assert q.measured_battery_kw == pytest.approx(13 * 3.0 / 15)


def test_grid_import_positive_and_export_negative() -> None:
    assert _powered(_Metered(), 3.0).measured_grid_kw == pytest.approx(1.0)
    q = _powered(_Metered(), 3.0, grid=(0.0, 1500.0))
    assert q.measured_grid_kw == pytest.approx(-1.5)


def test_without_command_fields_are_none_and_excluded() -> None:
    trace = _Metered()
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
    trace = _Metered()
    _powered(trace, 3.0)
    summary = trace.summary()
    assert summary["mean_abs_power_error_kw"] == pytest.approx(3.0 * 2 / 15)
    assert summary["mean_grid_kw"] == pytest.approx(1.0)
    assert summary["median_first_response_s"] == pytest.approx(120, abs=1)


def test_late_command_measures_response_from_the_command() -> None:
    trace = _Metered()
    trace.plan(T0, 0.5)
    trace.sample(T0, 3000.0, 0.0)
    trace.command(T0 + timedelta(minutes=5), 3.0)
    for m in (5, 6, 7):
        trace.sample(T0 + timedelta(minutes=m), 3000.0 if m == 7 else 0.0, 0.0)
    trace.close(T0 + timedelta(minutes=15))
    assert trace.traces[0].first_response_s == pytest.approx(120, abs=1)


def test_unplanned_quarter_is_taken_once_and_close_returns_none() -> None:
    trace = _Metered()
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
    trace = _Metered()
    _feed(trace, T0, 3, 2000.0)
    trace.close(T0 + timedelta(minutes=15))
    assert trace.last_unplanned is not None
    nxt = T0 + timedelta(minutes=15)
    trace.plan(nxt, 0.5)
    _feed(trace, nxt, 3, 2000.0)
    assert trace.close(nxt + timedelta(minutes=15)) is not None
    assert trace.take_unplanned() is None


# --- hold divergence (#2482) ---

from datetime import date  # noqa: E402

from custom_components.alpha_ems_manager.ems.insight import (  # noqa: E402
    plan_execution as pe,
)

BAT = pe.HOLD_BATTERY_THRESHOLD_KWH
IMP = pe.HOLD_IMPORT_THRESHOLD_KWH


def _quarter(trace, start, *, plan_kwh, no_command, plan_import, batt_w, grid_w):
    """Plan one quarter, feed constant samples and close it."""
    trace.plan(start, plan_kwh, no_command=no_command, import_kwh=plan_import)
    for m in range(15):
        trace.sample(
            start + timedelta(minutes=m),
            max(batt_w, 0.0),
            max(-batt_w, 0.0),
            grid_import_w=max(grid_w, 0.0),
            grid_export_w=max(-grid_w, 0.0),
        )
    trace.close(start + timedelta(minutes=15))


def _day(trace, d: date) -> dict:
    return trace.hold_divergence()["days"][d.isoformat()]


def test_hold_divergence_mixed_day_counts() -> None:
    trace = _Metered()
    t = T0
    # counted, flat and matching the plan (import 0.5 kWh = 2 kW)
    _quarter(
        trace,
        t,
        plan_kwh=0.0,
        no_command=True,
        plan_import=0.5,
        batt_w=0.0,
        grid_w=2000.0,
    )
    # counted, battery discharged 1 kWh against a flat plan
    t += timedelta(minutes=15)
    _quarter(
        trace,
        t,
        plan_kwh=0.0,
        no_command=True,
        plan_import=0.5,
        batt_w=-4000.0,
        grid_w=2000.0,
    )
    # counted, import 1 kWh against 0.5 planned
    t += timedelta(minutes=15)
    _quarter(
        trace,
        t,
        plan_kwh=0.0,
        no_command=True,
        plan_import=0.5,
        batt_w=0.0,
        grid_w=4000.0,
    )
    # not counted: the plan had a command, however large the divergence
    t += timedelta(minutes=15)
    _quarter(
        trace,
        t,
        plan_kwh=1.0,
        no_command=False,
        plan_import=0.0,
        batt_w=-4000.0,
        grid_w=4000.0,
    )
    day = _day(trace, T0.date())
    assert day["quarters"] == 3
    assert day["battery_divergent_quarters"] == 1
    assert day["import_divergent_quarters"] == 1
    assert day["unmeasured_quarters"] == 0
    # the ring still holds all four quarters (existing summary unchanged)
    assert trace.summary()["quarters"] == 4


def test_hold_divergence_threshold_is_exclusive_for_both_counters() -> None:
    trace = _Metered()
    # planned 0.0; measured exactly at / just above the battery threshold,
    # grid exactly at / just above the import threshold (plan import 0).
    # 0.1 kWh in 15 min = 400 W. The battery energy gap is fed directly so
    # the mean-power counter (tested separately) does not interfere.
    record = pe._PlanRecord(0.0, True, 0.0, T0.date())
    trace._count_hold(record, pe.QuarterTrace(T0, 0.0, BAT, 16, measured_grid_kw=0.4))
    day = _day(trace, T0.date())
    assert day["battery_divergent_quarters"] == 0
    assert day["import_divergent_quarters"] == 0
    trace._count_hold(
        record, pe.QuarterTrace(T0, 0.0, BAT + 0.01, 16, measured_grid_kw=0.44)
    )
    day = _day(trace, T0.date())
    assert day["quarters"] == 2
    assert day["battery_divergent_quarters"] == 1
    assert day["import_divergent_quarters"] == 1


def test_hold_divergence_unmeasured_quarter_is_not_divergent() -> None:
    trace = _Metered()
    record = pe._PlanRecord(1.0, True, 0.0, T0.date())
    # battery not measured at all
    trace._count_hold(record, pe.QuarterTrace(T0, 1.0, None, 0, measured_grid_kw=0.0))
    day = _day(trace, T0.date())
    assert day == {
        "quarters": 1,
        "battery_divergent_quarters": 0,
        "import_divergent_quarters": 0,
        "unmeasured_quarters": 1,
    }


def test_hold_divergence_missing_grid_sensor_is_unmeasured_not_divergent() -> None:
    trace = _Metered()
    trace.plan(T0, 0.0, no_command=True, import_kwh=0.0)
    for m in range(16):
        trace.sample(T0 + timedelta(minutes=m), 0.0, 4000.0)  # no grid reading
    trace.close(T0 + timedelta(minutes=15))
    day = _day(trace, T0.date())
    assert day["unmeasured_quarters"] == 1
    assert day["battery_divergent_quarters"] == 1
    assert day["import_divergent_quarters"] == 0


def test_hold_divergence_export_is_not_negative_import() -> None:
    trace = _Metered()
    _quarter(
        trace,
        T0,
        plan_kwh=0.0,
        no_command=True,
        plan_import=0.0,
        batt_w=0.0,
        grid_w=-4000.0,
    )
    assert _day(trace, T0.date())["import_divergent_quarters"] == 0


def test_hold_divergence_day_key_is_the_given_local_day() -> None:
    trace = _Metered()
    local = date(2030, 1, 2)
    trace.plan(T0, 0.0, no_command=True, day=local)
    _quarter_close = T0 + timedelta(minutes=15)
    trace.sample(T0, 0.0, 0.0)
    trace.close(_quarter_close)
    assert list(trace.hold_divergence()["days"]) == [local.isoformat()]


def test_hold_divergence_rolls_over_midnight_and_stays_bounded() -> None:
    trace = _Metered()
    start = datetime(2030, 1, 1, 23, 45, tzinfo=UTC)
    # across midnight: two days appear
    for i in range(2):
        _quarter(
            trace,
            start + timedelta(minutes=15 * i),
            plan_kwh=0.0,
            no_command=True,
            plan_import=0.0,
            batt_w=0.0,
            grid_w=0.0,
        )
    assert set(trace.hold_divergence()["days"]) == {"2030-01-01", "2030-01-02"}
    # eight further days: only the newest seven stay
    for d in range(2, 9):
        _quarter(
            trace,
            start + timedelta(days=d),
            plan_kwh=0.0,
            no_command=True,
            plan_import=0.0,
            batt_w=0.0,
            grid_w=0.0,
        )
    days = list(trace.hold_divergence()["days"])
    assert len(days) == pe.HOLD_DAYS_KEEP == 7
    assert "2030-01-01" not in days
    assert days == sorted(days)


def test_hold_divergence_has_stable_field_names_and_thresholds() -> None:
    block = _Metered().hold_divergence()
    assert set(block) == {
        "days",
        "battery_threshold_kwh",
        "import_threshold_kwh",
        "battery_power_threshold_kw",
    }
    assert block["battery_power_threshold_kw"] == 0.1
    assert block["days"] == {}
    assert block["battery_threshold_kwh"] == 0.1
    assert block["import_threshold_kwh"] == 0.1


def test_executable_hold_quarter_counts_no_hold_divergence() -> None:
    """#2717 AC-3: an executed hold is a command, so it is not a counted hold."""
    trace = _Metered()
    # planned 0 kW battery, import equal to the load; the battery stays at 0 kW
    _quarter(
        trace,
        T0,
        plan_kwh=0.0,
        no_command=False,
        plan_import=0.375,
        batt_w=0.0,
        grid_w=1500.0,
    )
    day = trace.hold_divergence()["days"].get(T0.date().isoformat(), {})
    assert day.get("quarters", 0) == 0
    assert day.get("battery_divergent_quarters", 0) == 0
    assert trace.summary()["quarters"] == 1


def test_hold_sustained_small_discharge_is_battery_divergent() -> None:
    """#2739 AC-1: 0.4 kW all quarter with an energy gap below the threshold."""
    trace = _Metered()
    # planned -0.054 kWh, measured about -0.1 kWh: gap about 0.046 < 0.1
    _quarter(
        trace,
        T0,
        plan_kwh=-0.054,
        no_command=True,
        plan_import=0.0,
        batt_w=-400.0,
        grid_w=0.0,
    )
    assert trace.traces[-1].mean_abs_battery_kw == pytest.approx(0.4)
    gap = abs(
        trace.traces[-1].measured_battery_kwh - trace.traces[-1].planned_battery_kwh
    )
    assert gap < BAT
    assert _day(trace, T0.date())["battery_divergent_quarters"] == 1


def _action_quarter(action, plan_kwh, batt_w):
    trace = _Metered()
    trace.plan(T0, plan_kwh, no_command=True, action=action)
    for m in range(16):
        trace.sample(T0 + timedelta(minutes=m), max(batt_w, 0.0), max(-batt_w, 0.0))
    trace.close(T0 + timedelta(minutes=15))
    return trace


def test_self_consume_matching_discharge_is_not_battery_divergent() -> None:
    """#2863 AC-1: 0.4 kW discharge that matches the plan adds no divergence."""
    trace = _action_quarter("self_consume", -0.1, -400.0)
    assert _day(trace, T0.date())["quarters"] == 1
    assert _day(trace, T0.date())["battery_divergent_quarters"] == 0


def test_self_consume_off_plan_energy_is_battery_divergent() -> None:
    """#2863 AC-2: an energy gap above the threshold still counts."""
    trace = _action_quarter("self_consume", -0.5, -400.0)
    assert _day(trace, T0.date())["battery_divergent_quarters"] == 1


def test_plain_hold_and_unknown_action_keep_the_sustained_rule() -> None:
    """#2863 AC-3: hold and action None still count a sustained flow."""
    for action in ("hold", None):
        trace = _action_quarter(action, -0.1, -400.0)
        assert _day(trace, T0.date())["battery_divergent_quarters"] == 1


def test_hold_noise_is_not_battery_divergent() -> None:
    """#2739 AC-2: 0.02 kW of noise stays uncounted."""
    trace = _Metered()
    _quarter(
        trace,
        T0,
        plan_kwh=0.0,
        no_command=True,
        plan_import=0.0,
        batt_w=-20.0,
        grid_w=0.0,
    )
    assert _day(trace, T0.date())["battery_divergent_quarters"] == 0


def test_hold_alternating_flow_counts_by_absolute_power() -> None:
    """Charge and discharge cancel in energy but not in mean absolute power."""
    trace = _Metered()
    trace.plan(T0, 0.0, no_command=True)
    for m in range(16):
        w = 400.0 if m % 2 else -400.0
        trace.sample(T0 + timedelta(minutes=m), max(w, 0.0), max(-w, 0.0), 0.0, 0.0)
    trace.close(T0 + timedelta(minutes=15))
    assert _day(trace, T0.date())["battery_divergent_quarters"] == 1


def test_hold_power_counter_resets_between_quarters() -> None:
    trace = _Metered()
    _quarter(
        trace,
        T0,
        plan_kwh=0.0,
        no_command=True,
        plan_import=0.0,
        batt_w=-4000.0,
        grid_w=0.0,
    )
    _quarter(
        trace,
        T0 + timedelta(minutes=15),
        plan_kwh=0.0,
        no_command=True,
        plan_import=0.0,
        batt_w=0.0,
        grid_w=0.0,
    )
    assert trace.traces[-1].mean_abs_battery_kw == 0.0
    assert _day(trace, T0.date())["battery_divergent_quarters"] == 1


def test_hold_quarter_without_samples_stays_unmeasured_not_divergent() -> None:
    """#2739 AC-5: no samples, no power value, never divergent."""
    trace = _Metered()
    record = pe._PlanRecord(0.0, True, 0.0, T0.date())
    trace._count_hold(record, pe.QuarterTrace(T0, 0.0, None, 0))
    day = _day(trace, T0.date())
    assert day["battery_divergent_quarters"] == 0
    assert day["unmeasured_quarters"] == 1
    # a real quarter closed with no samples has no mean power either
    trace.plan(T0 + timedelta(minutes=15), 0.0, no_command=True)
    trace.close(T0 + timedelta(minutes=30))
    assert _day(trace, T0.date())["battery_divergent_quarters"] == 0


def _soc_feed(trace, start, minutes, soc):
    for m in minutes:
        trace.sample(start + timedelta(minutes=m), 0.0, 0.0, soc_pct=soc(m))


def test_new_trace_fields_default_to_none() -> None:
    from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
        QuarterTrace,
    )

    t = QuarterTrace(datetime(2027, 1, 5, tzinfo=UTC), 0.1, 0.1, 3)
    assert t.planned_action is None and t.price is None
    assert t.soc_start_pct is None and t.soc_end_pct is None
    assert t.command_written is None


def test_action_price_soc_and_command_flag_land_on_the_trace() -> None:
    trace = _Metered()
    q1 = datetime(2027, 1, 5, 10, 0, tzinfo=UTC)
    q2 = q1 + timedelta(minutes=15)
    q3 = q2 + timedelta(minutes=15)
    trace.plan(q1, 0.5, action="charge", price=0.21)
    trace.plan(q2, 0.0)
    trace.command(q1 + timedelta(minutes=1), 2.0)
    _soc_feed(trace, q1, (1, 5, 10), lambda m: {1: 40.0, 5: 41.0, 10: 43.0}[m])
    # q2: samples without SoC (None) and no command
    closed_q1 = trace.sample(q2 + timedelta(minutes=1), 0.0, 0.0)
    trace.sample(q2 + timedelta(minutes=5), 0.0, 0.0)
    assert closed_q1 is not None
    assert (closed_q1.planned_action, closed_q1.price) == ("charge", 0.21)
    assert (closed_q1.soc_start_pct, closed_q1.soc_end_pct) == (40.0, 43.0)
    assert closed_q1.command_written is True
    closed_q2 = trace.sample(q3 + timedelta(minutes=1), 0.0, 0.0)
    assert closed_q2 is not None
    assert closed_q2.planned_action is None and closed_q2.price is None
    assert closed_q2.soc_start_pct is None and closed_q2.soc_end_pct is None
    assert closed_q2.command_written is False


def test_soc_does_not_leak_into_the_next_quarter() -> None:
    trace = _Metered()
    q1 = datetime(2027, 1, 5, 10, 0, tzinfo=UTC)
    q2 = q1 + timedelta(minutes=15)
    trace.plan(q1, 0.0)
    trace.plan(q2, 0.0)
    trace.sample(q1 + timedelta(minutes=1), 0.0, 0.0, soc_pct=70.0)
    # the first sample of q2 carries SoC 20: it ends q1 and starts q2
    closed = trace.sample(q2 + timedelta(minutes=1), 0.0, 0.0, soc_pct=20.0)
    assert (closed.soc_start_pct, closed.soc_end_pct) == (70.0, 20.0)
    closed2 = trace.close(q2 + timedelta(minutes=16))
    assert (closed2.soc_start_pct, closed2.soc_end_pct) == (20.0, 20.0)


def test_quarter_closes_with_the_soc_of_the_opening_sample() -> None:
    from custom_components.alpha_ems_manager.ems.insight.evidence_sections import (
        soc_cross_check,
    )

    trace = _Metered()
    q1 = datetime(2027, 1, 5, 10, 0, tzinfo=UTC)
    q2 = q1 + timedelta(minutes=15)
    trace.plan(q1, 2.12)
    trace.sample(q1 + timedelta(minutes=2), 0.0, 0.0, soc_pct=42.8)
    closed = trace.sample(q2 + timedelta(minutes=1), 0.0, 0.0, soc_pct=53.2)
    assert (closed.soc_start_pct, closed.soc_end_pct) == (42.8, 53.2)
    delta, mismatch = soc_cross_check(
        2.3, closed.soc_start_pct, closed.soc_end_pct, 22.0
    )
    assert delta == pytest.approx(2.288)
    assert mismatch is False


def test_gap_closes_pending_quarter_with_the_late_sample_soc() -> None:
    trace = _Metered()
    q1 = datetime(2027, 1, 5, 10, 0, tzinfo=UTC)
    trace.plan(q1, 0.0)
    trace.sample(q1 + timedelta(minutes=1), 0.0, 0.0, soc_pct=50.0)
    closed = trace.sample(q1 + timedelta(minutes=61), 0.0, 0.0, soc_pct=30.0)
    assert (closed.soc_start_pct, closed.soc_end_pct) == (50.0, 30.0)


def test_direct_close_keeps_the_last_sample_soc() -> None:
    trace = _Metered()
    q1 = datetime(2027, 1, 5, 10, 0, tzinfo=UTC)
    trace.plan(q1, 0.0)
    trace.sample(q1 + timedelta(minutes=1), 0.0, 0.0, soc_pct=50.0)
    trace.sample(q1 + timedelta(minutes=5), 0.0, 0.0, soc_pct=51.0)
    closed = trace.close(q1 + timedelta(minutes=16))
    assert (closed.soc_start_pct, closed.soc_end_pct) == (50.0, 51.0)


def test_command_with_none_power_is_not_written() -> None:
    trace = _Metered()
    q1 = datetime(2027, 1, 5, 10, 0, tzinfo=UTC)
    trace.plan(q1, 0.0)
    trace.command(q1 + timedelta(minutes=1), None)
    trace.sample(q1 + timedelta(minutes=2), 0.0, 0.0)
    closed = trace.close(q1 + timedelta(minutes=16))
    assert closed.command_written is False


def test_counter_delta_is_preferred_over_integrated_and_reasons_fall_back() -> None:
    from custom_components.alpha_ems_manager.ems.insight.battery_flow_meter import (
        MeasuredQuarter,
    )

    held = MeasuredQuarter(0.1, 0.0, 1.0)
    m = resolve_quarter_measurement(held, MIN_QUARTER_COVERAGE, (0.5, 0.125))
    assert (m.source, m.kwh, m.kw, m.reason, m.counter_reason) == (
        "counter",
        0.375,
        1.5,
        None,
        None,
    )
    for reason in ("counter_reset", "counter_missing"):
        m = resolve_quarter_measurement(held, MIN_QUARTER_COVERAGE, reason)
        assert (m.source, m.kwh, m.counter_reason) == ("integrated", 0.1, reason)
    plain = resolve_quarter_measurement(held, MIN_QUARTER_COVERAGE)
    assert plain == resolve_quarter_measurement(held, MIN_QUARTER_COVERAGE, None)
    assert (plain.source, plain.counter_reason) == ("integrated", None)
    # counter valid even when the meter lacks the quarter
    assert (
        resolve_quarter_measurement(None, MIN_QUARTER_COVERAGE, (0.2, 0.0)).kwh == 0.2
    )


def test_runner_counter_delta_only_when_both_counters_configured() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.ems.insight.counter_side import (
        QuarterCounterDelta,
    )
    from custom_components.alpha_ems_manager.ems_runner import ShadowRunner

    start = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    rec = QuarterCounterDelta()
    rec.record(start - timedelta(minutes=1), 1.0, 1.0)
    rec.record(start + timedelta(minutes=14), 1.5, 1.0)

    def coord(c, d):
        return SimpleNamespace(
            battery_quarter_counters=rec,
            config=SimpleNamespace(
                battery_charge_energy_entity=c, battery_discharge_energy_entity=d
            ),
        )

    assert ShadowRunner._counter_delta(coord("sensor.c", "sensor.d"), start) == (
        0.5,
        0.0,
    )
    assert ShadowRunner._counter_delta(coord("sensor.c", None), start) is None
    assert ShadowRunner._counter_delta(coord(None, None), start) is None


# --- #3559 / #3560 ---------------------------------------------------------


def test_close_copies_steering_and_hold_value_into_the_trace() -> None:
    trace = PlanExecutionTrace()
    trace.plan(T0, 0.5, action="hold", hold_value_eur_kwh=0.04)
    trace.note_steering(T0 + timedelta(minutes=1), "lp", False)
    trace.note_steering(T0 + timedelta(minutes=9), "own_mode", True)  # latest wins
    trace.sample(T0, 1000.0, 0.0)
    closed = trace.sample(T0 + timedelta(minutes=15), 1000.0, 0.0)
    assert closed.steering == "own_mode" and closed.battery_held is True
    assert closed.hold_value_eur_kwh == 0.04


def test_trace_without_notes_or_hold_value_has_none() -> None:
    _, closed = _closed()
    assert closed.steering is None and closed.battery_held is None
    assert closed.hold_value_eur_kwh is None


def test_unplanned_quarter_and_slot_map_carry_the_steering() -> None:
    trace = PlanExecutionTrace()
    trace.note_steering(T0, "recovery_gate", None)
    trace.sample(T0, 1000.0, 0.0)
    trace.sample(T0 + timedelta(minutes=15), 1000.0, 0.0)
    unplanned = trace.take_unplanned()
    assert unplanned.steering == "recovery_gate" and unplanned.battery_held is None
    assert trace.steering_of(T0) == ("recovery_gate", None)  # kept after close
    assert trace.steering_of(T0 + timedelta(hours=3)) == (None, None)


def test_note_steering_is_bounded() -> None:
    trace = PlanExecutionTrace()
    for i in range(200):
        trace.note_steering(T0 + timedelta(minutes=15 * i), "lp", False)
    assert len(trace._steering) == 96
    assert trace.steering_of(T0) == (None, None)


def test_native_quarters_are_not_counted_as_planned_holds() -> None:
    def run(action):
        trace = PlanExecutionTrace()
        trace.plan(T0, 0.0, no_command=True, action=action)
        trace.sample(T0, 0.0, 4000.0)
        trace.sample(T0 + timedelta(minutes=15), 0.0, 4000.0)
        trace.resolve(T0, -4.0, -1.0, "integrated", None, 1.0, 4.0)
        return trace.hold_divergence()["days"]

    assert run(ACTION_NATIVE) == {}
    counted = run("hold")
    assert counted[T0.date().isoformat()]["quarters"] == 1


def _leak(
    *,
    action="hold",
    command=False,
    active=False,
    reserve=40.0,
    soc=(69.0, 67.0),
    kwh=-0.4,
    slot=T0,
    trace=None,
    planned=0.0,
):
    """Run one hold quarter through plan, samples, close and resolve."""
    trace = trace or PlanExecutionTrace()
    trace.plan(slot, planned, no_command=True, action=action, price=0.3)
    if command:
        trace.command(slot, 1.0)
    trace.sample(
        slot, 0.0, 1000.0, soc_pct=soc[0], reserve_pct=reserve, hold_active=active
    )
    trace.sample(
        slot + timedelta(minutes=15),
        0.0,
        1000.0,
        soc_pct=soc[1],
        reserve_pct=reserve,
        hold_active=active,
    )
    trace.resolve(slot, -1.6, kwh, "integrated", None, 1.0, 1.6)
    return trace


def _flagged(trace):
    return trace.hold_leak()["days"].get(T0.date().isoformat(), {"count": 0})["count"]


def test_hold_leak_flags_a_leaking_hold_quarter() -> None:
    trace = _leak()
    leak = trace.summary()["hold_leak"]
    assert leak["kwh_threshold"] == HOLD_LEAK_KWH_THRESHOLD == 0.1
    assert "soc_drop_threshold_pct" not in leak
    assert leak["reserve_margin_pct"] == 1.0
    day = leak["days"][T0.date().isoformat()]
    assert day["count"] == 1
    assert day["kwh_lost_total"] == pytest.approx(0.4)
    assert day["kwh_excluded_total"] == 0.0
    assert day["quarters_adjusted"] == 0
    assert day["quarters"] == [
        {
            "quarter_start": T0.isoformat(),
            "kwh_lost": pytest.approx(0.4),
            "price_eur_kwh": 0.3,
            "soc_start_pct": 69.0,
            "soc_end_pct": 67.0,
            "kwh_excluded": 0.0,
            "adjustment": "no_over_limit_data",
        }
    ]


def test_hold_leak_flags_a_small_loss_with_a_small_soc_drop() -> None:
    trace = _leak(soc=(99.6, 99.2), reserve=10.0, kwh=-0.116)
    day = trace.hold_leak()["days"][T0.date().isoformat()]
    assert day["count"] == 1
    assert day["quarters"][0]["kwh_lost"] == pytest.approx(0.116)


def test_hold_leak_flags_just_above_the_energy_threshold() -> None:
    assert _flagged(_leak(kwh=-0.1001)) == 1


def test_hold_leak_kwh_predicate() -> None:
    trace = _leak(kwh=-0.3)
    quarter = trace.traces[-1]
    assert hold_leak_kwh("hold", quarter) == pytest.approx(0.3)
    assert hold_leak_kwh("self_consume", quarter) is None


def _adj_quarter(kwh, source, over):
    """A leaking hold QuarterTrace with the given source and over-limit energy."""
    trace = PlanExecutionTrace()
    trace.plan(T0, 0.0, no_command=True, action="hold", price=0.3)
    trace.sample(T0, 0.0, 1000.0, soc_pct=69.0, reserve_pct=40.0, hold_active=False)
    trace.sample(
        T0 + timedelta(minutes=15),
        0.0,
        1000.0,
        soc_pct=67.0,
        reserve_pct=40.0,
        hold_active=False,
    )
    trace.resolve(
        T0,
        -1.6,
        kwh,
        source,
        None,
        1.0,
        1.6,
        over_limit=(
            (1, over, 0.0, 11000.0, None)
            if over is not None
            else (None, None, None, None, "raw_coverage_low")
        ),
    )
    return trace


@pytest.mark.parametrize(
    ("kwh", "source", "over", "lost", "excluded", "adjustment"),
    [
        (-0.12, "integrated", 0.12, None, None, None),  # AC-1
        (-0.3, "integrated", 0.05, 0.25, 0.05, "applied"),  # AC-2
        (-0.3, "integrated", 0.5, None, None, None),  # AC-3 clamp
        (-0.15, "integrated", 0.06, None, None, None),  # AC-4 adjusted 0.09
        (-0.15, "integrated", 0.04, 0.11, 0.04, "applied"),  # AC-4 above
        (-0.15, "integrated", 0.05, None, None, None),  # exactly threshold
        (-0.3, "counter", 0.2, 0.3, 0.0, "counter_basis"),  # AC-5
        (-0.12, "counter", 0.12, 0.12, 0.0, "counter_basis"),
        (-0.3, "integrated", None, 0.3, 0.0, "no_over_limit_data"),  # AC-5
    ],
)
def test_hold_leak_excludes_over_limit_energy_on_integrated_basis(
    kwh, source, over, lost, excluded, adjustment
) -> None:
    trace = _adj_quarter(kwh, source, over)
    quarter = trace.traces[-1]
    got = pe.hold_leak_evidence("hold", quarter)
    day = trace.hold_leak()["days"].get(T0.date().isoformat())
    if lost is None:
        assert got is None
        assert hold_leak_kwh("hold", quarter) is None
        assert day is None
        return
    assert got == (pytest.approx(lost), pytest.approx(excluded), adjustment)
    assert hold_leak_kwh("hold", quarter) == pytest.approx(lost)
    q = day["quarters"][0]
    assert q["kwh_lost"] == pytest.approx(lost)
    assert q["kwh_excluded"] == pytest.approx(excluded)
    assert q["adjustment"] == adjustment
    assert day["kwh_excluded_total"] == pytest.approx(excluded)
    assert day["quarters_adjusted"] == (1 if adjustment == "applied" else 0)


def test_hold_leak_flags_every_quarter_of_an_incident_replay() -> None:
    trace = PlanExecutionTrace()
    soc = 69.0
    for i in range(6):
        slot = T0 + timedelta(minutes=15 * i)
        _leak(slot=slot, soc=(soc, soc - 1.5), trace=trace)
        soc -= 1.5
    day = trace.hold_leak()["days"][T0.date().isoformat()]
    assert day["count"] == 6
    assert day["kwh_lost_total"] == pytest.approx(2.4)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"command": True},
        {"active": True},
        {"action": "self_consume"},
        {"kwh": -0.02},  # below the energy threshold
        {"kwh": -0.1},  # exactly at the energy threshold
        {"soc": (42.5, 41.0)},  # ends exactly at floor + margin
        {"soc": (41.0, 40.0)},  # at the floor
        {"reserve": None},
        {"soc": (None, 67.0)},
        {"kwh": 0.3},  # a charge
        {"kwh": None},  # unmeasured
    ],
    ids=[
        "command_written",
        "hold_active",
        "self_consume",
        "small_loss",
        "loss_at_threshold",
        "at_floor_margin",
        "at_floor",
        "reserve_unknown",
        "soc_start_unknown",
        "charging",
        "unmeasured",
    ],
)
def test_hold_leak_does_not_flag(kwargs) -> None:
    assert _flagged(_leak(**kwargs)) == 0


def test_hold_leak_does_not_flag_when_hold_state_is_unknown() -> None:
    trace = PlanExecutionTrace()
    trace.plan(T0, 0.0, no_command=True, action="hold", price=0.3)
    trace.sample(T0, 0.0, 1000.0, soc_pct=69.0, reserve_pct=40.0)
    trace.sample(
        T0 + timedelta(minutes=15), 0.0, 1000.0, soc_pct=67.0, reserve_pct=40.0
    )
    trace.resolve(T0, -1.6, -0.4, "integrated", None, 1.0, 1.6)
    assert _flagged(trace) == 0


def test_hold_leak_any_raised_sample_counts_as_active() -> None:
    trace = PlanExecutionTrace()
    trace.plan(T0, 0.0, no_command=True, action="hold", price=0.3)
    trace.sample(T0, 0.0, 1000.0, soc_pct=69.0, reserve_pct=40.0, hold_active=False)
    trace.sample(
        T0 + timedelta(minutes=5),
        0.0,
        1000.0,
        soc_pct=68.0,
        reserve_pct=40.0,
        hold_active=True,
    )
    trace.sample(
        T0 + timedelta(minutes=15),
        0.0,
        1000.0,
        soc_pct=67.0,
        reserve_pct=40.0,
        hold_active=False,
    )
    trace.resolve(T0, -1.6, -0.4, "integrated", None, 1.0, 1.6)
    assert _flagged(trace) == 0


def test_hold_leak_keeps_at_most_seven_days_and_96_quarters() -> None:
    trace = PlanExecutionTrace()
    for d in range(9):
        _leak(slot=T0 + timedelta(days=d), trace=trace)
    assert len(trace.hold_leak()["days"]) == 7
    trace = PlanExecutionTrace()
    trace._hold_leaks[T0.date()] = [
        {"kwh_lost": 0.1, "kwh_excluded": 0.0, "adjustment": "applied"}
    ] * 96
    _leak(trace=trace)
    assert trace.hold_leak()["days"][T0.date().isoformat()]["count"] == 96


def test_resolve_stores_source_info_and_defaults_to_none() -> None:
    t0 = datetime(2030, 1, 1, 10, 0, tzinfo=UTC)
    trace = PlanExecutionTrace()
    trace.plan(t0, 0.5)
    trace.sample(t0, 0.0, 1000.0)
    trace.sample(t0 + timedelta(minutes=15), 0.0, 1000.0)
    plain = trace.resolve(t0, None, None, None, "low_coverage", 0.1)
    assert plain is not None
    assert (plain.source_entity_id, plain.last_value, plain.last_value_at) == (
        None,
        None,
        None,
    )
    last_at = t0 + timedelta(minutes=20)
    info = ("sensor.battery_power_placeholder", -42.0, last_at)
    resolved = trace.resolve(
        t0, None, None, None, "low_coverage", 0.1, None, None, info
    )
    assert resolved is not None
    assert resolved.source_entity_id == "sensor.battery_power_placeholder"
    assert resolved.last_value == -42.0 and resolved.last_value_at == last_at


# --- planned_vs_ceiling (#4149) ---------------------------------------------


def _q(i, planned, measured=1.0, soc=50.0, **kw):
    return pe.QuarterTrace(
        T0 + timedelta(minutes=15 * i),
        planned,
        measured,
        16,
        soc_start_pct=soc,
        **kw,
    )


def _pvc(traces, ceiling=4.0):
    return pe.planned_vs_ceiling(traces, lambda _t, _d: ceiling, T0.date(), UTC)


def test_planned_vs_ceiling_reports_the_quarter_above_the_ceiling() -> None:
    # 4 kW ceiling = 1.0 kWh per quarter; 1.5 planned -> 0.5 excess.
    out = _pvc([_q(0, 1.5, 0.9), _q(1, 0.8, 0.8)])
    assert out["quarters_observed"] == 2
    assert out["quarters_above_ceiling"] == 1
    assert out["quarters"] == [
        {
            "slot_start": T0.isoformat(),
            "direction": "charge",
            "planned_kwh": 1.5,
            "ceiling_kwh": 1.0,
            "excess_kwh": 0.5,
            "measured_kwh": 0.9,
        }
    ]
    assert out["planned_kwh_above_ceiling"] == 1.5
    assert out["ceiling_kwh_of_those"] == 1.0
    assert out["excess_kwh"] == 0.5
    assert out["measured_kwh"] == 1.7


def test_planned_vs_ceiling_counts_published_rows_above_the_band() -> None:
    # AC-3 (#5232): published rows count like closed ones; a capped plan gives 0.
    published = [_q(4, -2.0, None, soc=69.2), _q(5, -1.0, None, soc=60.0)]
    uncapped = pe.planned_vs_ceiling([], lambda _t, _d: 4.0, T0.date(), UTC, published)
    assert uncapped["quarters_above_ceiling"] == 1
    assert uncapped["published_rows_checked"] == 2
    assert uncapped["quarters_observed"] == 0
    capped = [_q(4, -1.0, None, soc=69.2), _q(5, -1.0, None, soc=60.0)]
    ok = pe.planned_vs_ceiling([], lambda _t, _d: 4.0, T0.date(), UTC, capped)
    assert ok["quarters_above_ceiling"] == 0
    # A published row of a quarter that is already a closed trace counts once.
    both = pe.planned_vs_ceiling(
        [_q(4, -2.0, -1.0)], lambda _t, _d: 4.0, T0.date(), UTC, published
    )
    assert both["quarters_above_ceiling"] == 1
    assert both["published_rows_checked"] == 1


def test_planned_vs_ceiling_below_the_ceiling_has_no_rows() -> None:
    out = _pvc([_q(0, 1.0), _q(1, -0.5)])
    assert out["quarters_above_ceiling"] == 0
    assert out["quarters"] == [] and out["excess_kwh"] == 0.0


def test_planned_vs_ceiling_discharge_and_missing_data() -> None:
    out = _pvc([_q(0, -2.0, None)], ceiling=2.0)
    assert out["quarters"][0]["direction"] == "discharge"
    assert out["quarters"][0]["measured_kwh"] is None
    unknown = pe.planned_vs_ceiling([_q(0, 5.0)], lambda _t, _d: None, T0.date(), UTC)
    assert unknown["quarters_above_ceiling"] == 0 and unknown["quarters_observed"] == 1
    empty = _pvc([])
    assert empty["quarters_observed"] == 0


def test_planned_vs_ceiling_only_counts_the_given_day_and_reuses_hold_leak() -> None:
    other_day = _q(0, 5.0)
    other_day = replace(other_day, slot_start=T0 + timedelta(days=1))
    leak = _q(
        1,
        0.0,
        -0.2,
        planned_action=pe.ACTION_HOLD,
        command_written=False,
        hold_active=False,
        reserve_pct=10.0,
        soc_end_pct=50.0,
    )
    out = _pvc([other_day, leak])
    assert out["quarters_observed"] == 1
    assert out["hold_leak_kwh"] == pe.hold_leak_kwh(pe.ACTION_HOLD, leak) == 0.2


def test_resolve_with_over_limit_fills_the_trace_fields() -> None:
    trace, _ = _closed()
    q = trace.resolve(
        T0,
        1.0,
        0.25,
        "integrated",
        None,
        1.0,
        1.0,
        None,
        None,
        (3, 0.02, 0.0, 11150.0, None),
    )
    assert (q.over_limit_samples, q.over_limit_discharge_kwh) == (3, 0.02)
    assert (q.over_limit_charge_kwh, q.peak_w) == (0.0, 11150.0)
    assert q.over_limit_reason is None
    from custom_components.alpha_ems_manager.ems.insight.evidence_sections import (
        execution_entry,
    )

    entry = execution_entry(q)
    assert entry["over_limit_samples"] == 3 and entry["peak_w"] == 11150.0


def test_resolve_without_over_limit_leaves_the_fields_none() -> None:
    trace, _ = _closed()
    q = trace.resolve(T0, 1.0, 0.25, "integrated", None, 1.0, 1.0)
    assert q.over_limit_samples is None and q.over_limit_reason is None
    assert q.peak_w is None


# --- window leak (#4249) ---------------------------------------------------


def _wl_trace(slot, kwh=-0.5, reason=None):
    return pe.QuarterTrace(
        slot, 0.0, kwh, 1, measured_reason=reason if kwh is None else None
    )


def _wl_leak(slot, lost, excluded=0.0):
    return {
        "quarter_start": slot.isoformat(),
        "kwh_lost": lost,
        "kwh_excluded": excluded,
        "adjustment": "applied",
        "price_eur_kwh": None,
        "soc_start_pct": 60.0,
        "soc_end_pct": 59.0,
    }


def _wl_trace_obj(slots, leaks=()):
    trace = pe.PlanExecutionTrace()
    for slot in slots:
        trace.traces.append(_wl_trace(slot))
    for slot, lost in leaks:
        trace._hold_leaks.setdefault(slot.date(), []).append(_wl_leak(slot, lost, 0.2))
    return trace


def test_window_leak_sums_the_leaks_and_counts_measured_quarters_as_zero() -> None:
    slots = [T0 + timedelta(minutes=15 * i) for i in range(3)]
    trace = _wl_trace_obj(slots, [(slots[0], 0.3), (slots[2], 0.25)])
    got = trace.window_leak(slots[0].isoformat(), (T0 + 3 * pe.QUARTER).isoformat())
    assert got.complete and got.reason is None
    assert sum(k for _q, k in got.quarters) == pytest.approx(0.55)
    assert got.excluded_kwh == pytest.approx(0.4)
    # The end quarter is not part of the window.
    short = trace.window_leak(slots[0].isoformat(), slots[2].isoformat())
    assert short.complete and [k for _q, k in short.quarters] == [0.3]
    clean = _wl_trace_obj(slots).window_leak(slots[0].isoformat(), slots[2].isoformat())
    assert clean.complete and clean.quarters == ()


def test_window_leak_over_midnight_sums_both_days() -> None:
    before = datetime(2030, 1, 1, 23, 45, tzinfo=UTC)
    after = before + timedelta(minutes=15)
    trace = _wl_trace_obj([before, after], [(before, 0.2), (after, 0.4)])
    got = trace.window_leak(before.isoformat(), (after + pe.QUARTER).isoformat())
    assert got.complete
    assert sum(k for _q, k in got.quarters) == pytest.approx(0.6)


def test_window_leak_unresolved_and_unmeasured_are_never_zero() -> None:
    slots = [T0, T0 + pe.QUARTER]
    end = (T0 + 2 * pe.QUARTER).isoformat()
    missing = _wl_trace_obj(slots[:1], [(slots[0], 0.3)])
    got = missing.window_leak(T0.isoformat(), end)
    assert (got.complete, got.reason, got.quarters) == (
        False,
        "window_unresolved",
        (),
    )
    pending = _wl_trace_obj(slots)
    pending.traces[1] = _wl_trace(slots[1], None, pe.REASON_PENDING)
    assert pending.window_leak(T0.isoformat(), end).reason == "window_unresolved"
    unmeasured = _wl_trace_obj(slots)
    unmeasured.traces[1] = _wl_trace(slots[1], None, "no_meter")
    got = unmeasured.window_leak(T0.isoformat(), end)
    assert (got.complete, got.reason) == (False, "window_unmeasured")
    for bad in (("junk", end), (end, T0.isoformat()), (T0.isoformat(), T0.isoformat())):
        assert pending.window_leak(*bad).reason == "window_unresolved"


_SPEC = BatterySpec(
    capacity_kwh=10.0,
    min_soc_frac=0.10,
    max_soc_frac=0.95,
    bands=(EfficiencyBand(5.0, 0.9, 0.9),),
)


def _nq(minutes: int, planned: float, measured: float | None) -> QuarterTrace:
    return QuarterTrace(
        slot_start=T0 + timedelta(minutes=15 * minutes),
        planned_battery_kwh=planned,
        measured_battery_kwh=measured,
        samples=15,
        soc_start_pct=50.0,
    )


def test_daily_not_executed_splits_directions_and_gaps() -> None:
    traces = [
        _nq(0, 1.0, 0.1),  # charge, not executed, gap 0.9
        _nq(1, 1.0, 0.9),  # charge, executed
        _nq(2, -0.8, 0.0),  # discharge, not executed, gap 0.8
        _nq(3, -0.8, -0.7),  # discharge, executed
    ]
    out = daily_not_executed(traces, T0.date(), UTC, _SPEC)
    assert out["charge"] == {
        "planned_quarters": 2,
        "not_executed_quarters": 1,
        "gap_kwh": 0.9,
        "gap_raw_kwh": 0.9,
        "gap_reason": None,
    }
    assert out["discharge"] == {
        "planned_quarters": 2,
        "not_executed_quarters": 1,
        "gap_kwh": 0.8,
        "gap_raw_kwh": 0.8,
        "gap_reason": None,
    }
    assert out["no_data_quarters"] == 0


def test_daily_not_executed_opposite_direction_counts_full_gap() -> None:
    out = daily_not_executed([_nq(0, 1.0, -0.5)], T0.date(), UTC, _SPEC)
    assert out["charge"]["not_executed_quarters"] == 1
    assert out["charge"]["gap_kwh"] == 1.0


def test_daily_not_executed_fully_executed_day_is_zero() -> None:
    traces = [_nq(0, 1.0, 1.0), _nq(1, -0.5, -0.5)]
    out = daily_not_executed(traces, T0.date(), UTC, _SPEC)
    for key in ("charge", "discharge"):
        assert out[key]["not_executed_quarters"] == 0
        assert out[key]["gap_kwh"] == 0.0


def test_daily_not_executed_no_data_and_tiny_plans_and_other_days() -> None:
    traces = [
        _nq(0, 1.0, None),
        _nq(1, 0.05, 0.0),
        _nq(2, -0.05, None),
        _nq(3, 1.0, 0.0),
        _nq(24 * 4, 1.0, 0.0),  # next day
    ]
    out = daily_not_executed(traces, T0.date(), UTC, _SPEC)
    assert out["no_data_quarters"] == 1
    assert out["charge"]["planned_quarters"] == 1
    assert out["charge"]["not_executed_quarters"] == 1
    assert out["discharge"]["planned_quarters"] == 0


def test_daily_not_executed_threshold_boundaries() -> None:
    # exactly the minimum counts; exactly the fraction is executed
    out = daily_not_executed(
        [_nq(0, NOT_EXECUTED_MIN_PLANNED_KWH, 0.0), _nq(1, 1.0, 0.5)],
        T0.date(),
        UTC,
        _SPEC,
    )
    assert out["charge"]["planned_quarters"] == 2
    assert out["charge"]["not_executed_quarters"] == 1


def test_summary_daily_not_executed_follows_the_latest_plan_day() -> None:
    trace = _Metered()
    assert trace.summary()["daily_not_executed"] is None
    trace.plan(T0, 1.0)
    _feed(trace, T0, 14, 0.0)
    trace.close(T0 + timedelta(minutes=15))
    block = trace.summary()["daily_not_executed"]
    assert block["day"] == T0.date().isoformat()
    assert block["charge"]["not_executed_quarters"] == 1


def test_grid_samples_counts_the_instant_grid_samples() -> None:
    q = _powered(_Metered(), 3.0)
    assert q.grid_samples == 15


# --- #4797: planned_action_follows_model --------------------------------------


def _modelled_rows(monkeypatch, option, modelled_values):
    from tests.test_planned_action_follows_model import _record

    return [_record(monkeypatch, option=option, modelled=m) for m in modelled_values]


_MODELLED_GRID = [None, 0.0, -0.003, -0.35, -0.40, 0.2, -1.2]


def test_option_on_no_row_is_hold_with_a_planned_number(monkeypatch) -> None:
    """Property over generated rows: label ``hold`` implies a planned number ~ 0."""
    from custom_components.alpha_ems_manager.ems.insight.evidence_sections import (
        RAW_COMMAND_EPSILON_KWH,
    )
    from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
        ACTION_HOLD,
    )

    rows = _modelled_rows(monkeypatch, True, _MODELLED_GRID)
    assert any(action == ACTION_HOLD for action, _ in rows)  # genuine hold stays
    for action, kwh in rows:
        assert not (action == ACTION_HOLD and abs(kwh) >= RAW_COMMAND_EPSILON_KWH)
    # The same grid with the option off does carry the contradiction.
    off = _modelled_rows(monkeypatch, False, _MODELLED_GRID)
    assert any(a == ACTION_HOLD and abs(k) >= RAW_COMMAND_EPSILON_KWH for a, k in off)


@pytest.mark.parametrize(("option", "leaks"), [(True, False), (False, True)])
def test_modelled_hold_is_counted_as_a_hold_leak_only_with_the_option_off(
    monkeypatch, option, leaks
) -> None:
    ((action, kwh),) = _modelled_rows(monkeypatch, option, [-0.40])
    quarter = _leak(action=action, planned=kwh, kwh=-0.40).traces[-1]
    assert (hold_leak_kwh(action, quarter) is not None) is leaks


# --- hold_discharge_commanded (commanded hold quarters that discharged) -------


def _commanded(
    command=True, action="hold", active=False, kwh=-0.4, reserve=10.0, soc=(69.0, 67.0)
):
    trace = pe.PlanExecutionTrace()
    slot = T0
    trace.plan(slot, 0.0, no_command=not command, action=action, price=0.3)
    if command:
        trace.command(slot, 1.0)
    for at, pct in ((slot, soc[0]), (slot + pe.QUARTER, soc[1])):
        trace.sample(
            at, 0.0, 1000.0, soc_pct=pct, reserve_pct=reserve, hold_active=active
        )
    trace.resolve(slot, -1.6, kwh, "integrated", None, 1.0, 1.6)
    return trace


def _commanded_count(trace):
    day = trace.hold_discharge_commanded()["days"].get(T0.date().isoformat())
    return 0 if day is None else day["count"]


def test_commanded_hold_discharge_is_recorded_and_hold_leak_stays_empty() -> None:
    trace = _commanded()
    block = trace.summary()["hold_discharge_commanded"]
    day = block["days"][T0.date().isoformat()]
    assert day["count"] == 1 and day["kwh_lost_total"] == pytest.approx(0.4)
    assert day["quarters"][0]["price_eur_kwh"] == 0.3
    assert block["kwh_threshold"] == HOLD_LEAK_KWH_THRESHOLD
    assert _flagged(trace) == 0


def test_no_command_hold_leak_is_not_in_the_commanded_record() -> None:
    trace = _commanded(command=False)
    assert _flagged(trace) == 1 and _commanded_count(trace) == 0


@pytest.mark.parametrize(
    "kwargs",
    [
        {"action": "self_consume"},
        {"active": True},
        {"active": None},
        {"kwh": 0.4},
        {"kwh": -0.05},
        {"reserve": None},
        {"soc": (11.0, 10.5)},
    ],
)
def test_commanded_hold_discharge_gates(kwargs) -> None:
    assert _commanded_count(_commanded(**kwargs)) == 0


def test_window_commanded_counts_complete_windows_only() -> None:
    slots = [T0, T0 + pe.QUARTER]
    trace = _wl_trace_obj(slots)
    q = _wl_leak(slots[1], 0.3)
    trace._hold_commanded[T0.date()] = [q]
    got = trace.window_commanded(T0.isoformat(), (T0 + 2 * pe.QUARTER).isoformat())
    assert got.complete and got.quarters == ((slots[1].isoformat(), 0.3, None),)
    empty = trace.window_commanded(T0.isoformat(), slots[1].isoformat())
    assert empty.complete and empty.quarters == ()
    late = trace.window_commanded(T0.isoformat(), (T0 + 3 * pe.QUARTER).isoformat())
    assert not late.complete and late.reason == pe.REASON_WINDOW_UNRESOLVED


def _commanded_adj(kwh, source, over, price=0.3):
    trace = PlanExecutionTrace()
    trace.plan(T0, 0.0, no_command=False, action="hold", price=price)
    trace.command(T0, 1.0)
    for at, pct in ((T0, 69.0), (T0 + pe.QUARTER, 67.0)):
        trace.sample(at, 0.0, 1000.0, soc_pct=pct, reserve_pct=40.0, hold_active=False)
    trace.resolve(
        T0,
        -1.6,
        kwh,
        source,
        None,
        1.0,
        1.6,
        over_limit=(
            (1, over, 0.0, 11000.0, None)
            if over is not None
            else (None, None, None, None, "raw_coverage_low")
        ),
    )
    return trace


@pytest.mark.parametrize(
    ("kwh", "source", "over", "lost", "excluded", "adjustment"),
    [
        (-0.3, "integrated", 0.05, 0.25, 0.05, "applied"),
        (-0.12, "integrated", 0.12, None, None, None),  # adjusted loss 0
        (-0.3, "integrated", 0.5, None, None, None),  # clamped to 0
        (-0.3, "counter", 0.2, 0.3, 0.0, "counter_basis"),
        (-0.3, "integrated", None, 0.3, 0.0, "no_over_limit_data"),
    ],
)
def test_commanded_hold_discharge_excludes_over_limit_energy(
    kwh, source, over, lost, excluded, adjustment
) -> None:
    trace = _commanded_adj(kwh, source, over)
    day = trace.hold_discharge_commanded()["days"].get(T0.date().isoformat())
    assert _flagged(trace) == 0
    if lost is None:
        assert day is None
        return
    (q,) = day["quarters"]
    assert q["kwh_lost"] == pytest.approx(lost)
    assert q["kwh_excluded"] == pytest.approx(excluded)
    assert q["adjustment"] == adjustment
    assert day["kwh_excluded_total"] == pytest.approx(excluded)


def test_commanded_hold_discharge_keeps_an_unknown_price_as_none() -> None:
    trace = _commanded_adj(-0.3, "counter", None, price=None)
    (q,) = trace.hold_discharge_commanded()["days"][T0.date().isoformat()]["quarters"]
    assert q["price_eur_kwh"] is None
    window = trace.window_commanded(T0.isoformat(), (T0 + pe.QUARTER).isoformat())
    assert window.complete and window.quarters == ((T0.isoformat(), 0.3, None),)


def _solved_quarter(actions: list[str | None]) -> tuple[_Metered, QuarterTrace]:
    trace = _Metered()
    for action in actions:
        trace.plan(T0, 0.0, no_command=True, import_kwh=0.5, action=action)
    for m in range(15):
        trace.sample(T0 + timedelta(minutes=m), 2000.0, 0.0, grid_import_w=0.0)
    trace.close(T0 + timedelta(minutes=15))
    return trace, trace.traces[-1]


def test_first_action_and_solve_count_after_a_replan() -> None:
    trace, quarter = _solved_quarter(["charge", "hold"])
    assert quarter.first_planned_action == "charge"
    assert quarter.planned_action == "hold"
    assert quarter.plan_solve_count == 2
    # the hold evidence and divergence follow the last solve, as before
    single, single_q = _solved_quarter(["hold"])
    assert pe.hold_leak_evidence("hold", quarter) == pe.hold_leak_evidence(
        "hold", single_q
    )
    assert trace.hold_divergence() == single.hold_divergence()
    assert trace.hold_leak() == single.hold_leak()


def test_single_solve_has_count_one_and_equal_first_action() -> None:
    _, quarter = _solved_quarter(["hold"])
    assert quarter.plan_solve_count == 1
    assert quarter.first_planned_action == quarter.planned_action == "hold"


def test_three_solves_keep_the_first_action() -> None:
    _, quarter = _solved_quarter(["charge", "hold", "discharge"])
    assert quarter.first_planned_action == "charge"
    assert quarter.planned_action == "discharge"
    assert quarter.plan_solve_count == 3


def test_quarter_without_record_has_no_first_action_or_count() -> None:
    trace = PlanExecutionTrace()
    for m in range(15):
        trace.sample(T0 + timedelta(minutes=m), 2000.0, 0.0)
    trace.close(T0 + timedelta(minutes=15))
    if trace.traces:
        assert trace.traces[-1].first_planned_action is None
        assert trace.traces[-1].plan_solve_count is None


# -- hold-leak persistence (record-only) -------------------------------------


def _persist_trace():
    trace = _leak()
    _leak(trace=trace, slot=T0 + timedelta(minutes=15))
    return trace


def _json_round(payload):
    import json

    return json.loads(json.dumps(payload))


def test_leaks_round_trip_through_json_keeps_date_keys() -> None:  # AC-1
    from datetime import date

    trace = _persist_trace()
    fresh = PlanExecutionTrace()
    fresh.restore_leaks(_json_round(trace.export_leaks()))
    assert fresh.hold_leak() == trace.hold_leak()
    assert all(type(k) is date for k in fresh._hold_leaks)
    # The trace ring is not persisted; the measured quarters are given back to
    # it here as a restarted tracker would see them again.
    window = (T0.isoformat(), (T0 + 2 * pe.QUARTER).isoformat())
    for slot in (T0, T0 + pe.QUARTER):
        fresh.traces.append(_wl_trace(slot))
        trace.traces.append(_wl_trace(slot))
    assert fresh.window_leak(*window) == trace.window_leak(*window)  # AC-4
    assert fresh.window_leak(*window).quarters


def test_restore_leaks_ignores_malformed_payloads() -> None:  # AC-2
    good = _persist_trace().export_leaks()
    day = T0.date().isoformat()
    bad = [
        None,
        [],
        "x",
        {"version": 2, "leaks": good["leaks"]},
        {"version": 1, "leaks": []},
        {"version": 1, "leaks": {"not-a-date": good["leaks"][day]}},
        {"version": 1, "leaks": {day: "nope"}},
        {"version": 1, "leaks": {day: [1, {"kwh_lost": "x"}, {}]}},
        {"version": 1, "leaks": {5: []}},
    ]
    for payload in bad:
        fresh = PlanExecutionTrace()
        fresh.restore_leaks(payload)
        assert fresh.hold_leak()["days"] == {}


def test_restore_leaks_keeps_at_most_hold_days_keep_days() -> None:  # AC-2
    from datetime import date

    quarter = _persist_trace().export_leaks()["leaks"][T0.date().isoformat()][0]
    leaks = {
        date(2030, 2, 1 + i).isoformat(): [dict(quarter)]
        for i in range(pe.HOLD_DAYS_KEEP + 3)
    }
    fresh = PlanExecutionTrace()
    fresh.restore_leaks({"version": 1, "leaks": leaks})
    days = sorted(fresh.hold_leak()["days"])
    assert len(days) == pe.HOLD_DAYS_KEEP
    assert days[-1] == sorted(leaks)[-1]


def test_a_save_is_scheduled_only_when_a_leak_quarter_is_added() -> None:  # AC-5
    calls: list[int] = []
    trace = PlanExecutionTrace()
    trace.on_leak_added = lambda: calls.append(1)
    _leak(trace=trace, action="hold", soc=(69.0, 69.0), kwh=0.0)  # no loss: no flag
    assert calls == []
    _leak(trace=trace, slot=T0 + timedelta(minutes=15))
    assert calls == [1]

    def boom():
        raise RuntimeError("save failed")

    trace.on_leak_added = boom
    _leak(trace=trace, slot=T0 + timedelta(minutes=30))  # never raises
    assert _flagged(trace) == 2


# --- issue #5148: dispatch path recording (diagnostics only)
def _close_with(note, *, export_kwh=1.0, planned=True):
    trace = PlanExecutionTrace()
    if planned:
        trace.plan(T0, -1.0, grid_export_target_kwh=export_kwh)
    trace.sample(T0, 1000.0, 0.0)
    note(trace)
    return trace.sample(T0 + timedelta(minutes=15), 1000.0, 0.0)


def test_note_dispatch_records_path_without_a_clamp() -> None:
    closed = _close_with(
        lambda t: t.note_dispatch(
            T0, "none", 0.0, path="fallback", fallback_reason="no_quarter"
        )
    )
    assert closed.dispatch_path == "fallback"
    assert closed.dispatch_fallback_reason == "no_quarter"
    assert closed.dispatch_limit_reason is None
    assert closed.direction_gate_on_planned_export is False
    closed = _close_with(lambda t: t.note_dispatch(T0, None, None, path="quarter"))
    assert closed.dispatch_path == "quarter"
    assert closed.dispatch_fallback_reason is None


def test_positional_call_and_old_rows_read_as_none() -> None:
    closed = _close_with(lambda t: t.note_dispatch(T0, "grid_limit", -3.0))
    assert closed.dispatch_limit_reason == "grid_limit"
    assert closed.dispatch_path is None
    assert closed.dispatch_fallback_reason is None
    assert closed.direction_gate_on_planned_export is None


def test_direction_gate_on_planned_export_flag() -> None:
    def gate(t):
        t.note_dispatch(
            T0, "direction_gate", 0.0, path="fallback", fallback_reason="no_quarter"
        )

    assert _close_with(gate).direction_gate_on_planned_export is True
    assert _close_with(gate, export_kwh=0.0).direction_gate_on_planned_export is False
    assert _close_with(gate, export_kwh=None).direction_gate_on_planned_export is False

    def other(t):
        t.note_dispatch(
            T0, "grid_limit", -3.0, path="fallback", fallback_reason="no_quarter"
        )

    assert _close_with(other).direction_gate_on_planned_export is False

    def sticky(t):
        gate(t)
        t.note_dispatch(T0, "none", 0.0, path="quarter")

    closed = _close_with(sticky)
    assert closed.direction_gate_on_planned_export is True
    assert closed.dispatch_path == "quarter"


def test_direction_gate_literal_matches_the_dispatch_constant() -> None:
    from custom_components.alpha_ems_manager.const import DISPATCH_LIMIT_DIRECTION_GATE
    from custom_components.alpha_ems_manager.ems.insight import plan_execution

    assert plan_execution._DIRECTION_GATE == DISPATCH_LIMIT_DIRECTION_GATE


def _report(
    state: str = "running",
    intent: str | None = "net_export",
    start: datetime = T0,
    executable: bool = True,
) -> dict:
    return {
        "state": state,
        "quarter": {"intent": intent},
        "admitted_plan": {
            "rows": [
                {
                    "start": start.isoformat(),
                    "end": (start + pe.QUARTER).isoformat(),
                    "battery_kwh": 0.99,
                    "executable": executable,
                }
            ]
        },
    }


def _late_replan(admitted: tuple[str, float] | None) -> tuple[_Metered, QuarterTrace]:
    """First solve exports; the late re-plan re-solves a self-consume row."""
    trace = _Metered()
    trace.plan(T0, -0.99, action="export", lp_row_action="export", lp_row_kwh=-0.99)
    kwargs = {} if admitted is None else {"action": admitted[0]}
    trace.plan(
        T0,
        -0.40 if admitted is None else admitted[1],
        **({"action": "self_consume"} if admitted is None else kwargs),
        lp_row_action="self_consume",
        lp_row_kwh=-0.40,
    )
    for m in range(15):
        trace.sample(T0 + timedelta(minutes=m), 0.0, 3960.0, grid_import_w=0.0)
    trace.close(T0 + timedelta(minutes=15))
    return trace, trace.traces[-1]


def test_replan_late_in_quarter_keeps_admitted_export_target() -> None:
    target = pe.admitted_target_for_quarter(_report(), T0)
    assert target == ("export", -0.99)
    _, quarter = _late_replan(target)
    assert quarter.planned_action == "export"
    assert quarter.planned_battery_kwh == pytest.approx(-0.99)
    assert quarter.lp_row_action == "self_consume"
    assert quarter.lp_row_kwh == pytest.approx(-0.40)
    assert quarter.first_planned_action == "export"
    assert quarter.plan_solve_count == 2


def test_no_admitted_target_records_lp_row() -> None:
    for report in (
        _report(state="idle"),
        _report(state="armed"),
        _report(state="stopping"),
        _report(intent="hold"),
        _report(executable=False),
        _report(start=T0 + pe.QUARTER),
        None,
        {},
    ):
        assert pe.admitted_target_for_quarter(report, T0) is None
    assert pe.admitted_target_for_quarter(_report(intent="grid_charge"), T0) == (
        "charge",
        0.99,
    )
    _, quarter = _late_replan(None)
    assert quarter.planned_action == "self_consume"
    assert quarter.planned_battery_kwh == pytest.approx(-0.40)
    assert quarter.lp_row_action == "self_consume"
    assert quarter.lp_row_kwh == pytest.approx(-0.40)


def test_admitted_target_changes_planned_vs_measured_totals() -> None:
    before_trace, before = _late_replan(None)
    after_trace, after = _late_replan(pe.admitted_target_for_quarter(_report(), T0))
    assert before.measured_battery_kwh == pytest.approx(-0.99)
    assert after.measured_battery_kwh == pytest.approx(-0.99)
    # before: -0.40 planned against -0.99 measured; after: -0.99 against the target
    assert before.planned_battery_kwh == pytest.approx(-0.40)
    assert after.planned_battery_kwh == pytest.approx(-0.99)
    assert before.planned_action == "self_consume"
    assert after.planned_action == "export"
    # planned-versus-measured sums (measured minus planned) over the quarter
    b = before_trace.summary()
    a = after_trace.summary()
    assert b["mean_signed_bias_kwh"] == pytest.approx(-0.59)
    assert b["mean_abs_deviation_kwh"] == pytest.approx(0.59)
    assert a["mean_signed_bias_kwh"] == pytest.approx(0.0)
    assert a["mean_abs_deviation_kwh"] == pytest.approx(0.0)
    # hold-leak evidence: neither plan is a hold, so none is booked either way
    assert pe.hold_leak_evidence(before.planned_action, before) is None
    assert pe.hold_leak_evidence(after.planned_action, after) is None
    assert before.lp_row_action == after.lp_row_action == "self_consume"


def _swing(
    measured: float | None = 0.0, soc: float | None = 30.0
) -> list[QuarterTrace]:
    """P-2584 AC-1 fixture: four discharge quarters of -2.0 kWh from 30 % SoC."""
    return [
        replace(_nq(i, -2.0, measured), soc_start_pct=soc if i == 0 else None)
        for i in range(4)
    ]


def _cycle(measured: float) -> list[QuarterTrace]:
    """P-2584 AC-2 fixture (discharge, charge, charge, discharge), feasible."""
    plan = [(-3.0, 50.0), (3.0, 16.7), (3.0, 43.7), (-3.0, 70.7)]
    return [
        replace(_nq(i, p, measured * (1 if p > 0 else -1)), soc_start_pct=soc)
        for i, (p, soc) in enumerate(plan)
    ]


def test_not_executed_gap_is_capped_to_the_feasible_maximum() -> None:  # AC-1
    out = daily_not_executed(_swing(), T0.date(), UTC, _SPEC)
    assert out["discharge"]["gap_kwh"] == pytest.approx(1.8)
    assert out["discharge"]["gap_raw_kwh"] == pytest.approx(8.0)
    assert out["discharge"]["gap_reason"] is None


def test_not_executed_gap_without_soc_or_battery_is_unknown() -> None:  # AC-2
    for spec, soc in ((_SPEC, None), (None, 30.0)):
        out = daily_not_executed(_swing(soc=soc), T0.date(), UTC, spec)
        assert out["discharge"]["gap_kwh"] is None
        assert out["discharge"]["gap_reason"] == "cap_unknown"
        assert out["discharge"]["gap_raw_kwh"] == pytest.approx(8.0)
        assert out["charge"]["gap_kwh"] == 0.0  # nothing not executed there


def test_not_executed_gap_of_a_feasible_multi_cycle_day_is_unchanged() -> None:  # AC-4
    out = daily_not_executed(_cycle(0.0), T0.date(), UTC, _SPEC)
    for key in ("charge", "discharge"):
        assert out[key]["gap_kwh"] == pytest.approx(6.0)
        assert out[key]["gap_raw_kwh"] == pytest.approx(6.0)


def test_summary_daily_not_executed_uses_the_runner_battery_spec() -> None:  # AC-1
    trace = PlanExecutionTrace()
    trace.battery_spec = _SPEC
    trace._last_day, trace._tz = T0.date(), UTC
    trace.traces.extend(_swing())
    summary = trace.summary()
    assert summary["daily_not_executed"]["discharge"]["gap_kwh"] == pytest.approx(1.8)
    trace.battery_spec = None
    assert trace.summary()["daily_not_executed"]["discharge"]["gap_kwh"] is None


def test_summary_means_name_their_per_quarter_basis() -> None:  # AC-5
    trace = PlanExecutionTrace()
    trace.traces.extend([_nq(0, 1.0, 0.5), _nq(1, 1.0, 1.5)])
    summary = trace.summary()
    assert summary["mean_basis"] == "per_quarter"
    assert summary["mean_abs_deviation_kwh"] == pytest.approx(0.5)
    assert summary["mean_signed_bias_kwh"] == pytest.approx(0.0)


def test_planned_vs_ceiling_caps_the_window_total_and_keeps_raw() -> None:  # AC-6
    traces = [
        replace(_nq(i, -2.0, 0.0), soc_start_pct=30.0 if i == 0 else None)
        for i in range(4)
    ]
    ceil = lambda _t, _d: 4.0  # 1.0 kWh per quarter  # noqa: E731
    out = pe.planned_vs_ceiling(traces, ceil, T0.date(), UTC, spec=_SPEC)
    assert out["planned_kwh_above_ceiling_raw"] == pytest.approx(8.0)
    assert out["planned_kwh_above_ceiling"] == pytest.approx(1.8)
    assert out["excess_kwh"] == pytest.approx(4.0)  # per-quarter figures unchanged
    nospec = pe.planned_vs_ceiling(traces, ceil, T0.date(), UTC)
    assert nospec["planned_kwh_above_ceiling"] == pytest.approx(8.0)
