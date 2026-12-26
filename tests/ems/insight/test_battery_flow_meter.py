"""Per-quarter battery flow meter (#2493). Invented numbers only."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.const import MIN_QUARTER_COVERAGE
from custom_components.alpha_ems_manager.ems.insight.battery_flow_meter import (
    RETENTION,
    BatteryFlowMeter,
    MeasuredQuarter,
    floor_battery_power_noise,
    no_meter_measurement,
    resolve_quarter_measurement,
)
from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
    PlanExecutionTrace,
)

Q0 = datetime(2026, 8, 19, 10, 0, tzinfo=UTC)
Q1 = Q0 + timedelta(minutes=15)


def at(minutes: float, base: datetime = Q0) -> datetime:
    return base + timedelta(minutes=minutes)


def test_irregular_samples_match_held_value_integral() -> None:
    meter = BatteryFlowMeter(UTC)
    # (minute, power): held value until the next sample.
    series = [(0, 1000.0), (2.5, 3000.0), (7, 500.0), (11.25, 2000.0), (15, 0.0)]
    for minute, power in series:
        meter.add_sample(at(minute), power)
    expected = (1000 * 2.5 + 3000 * 4.5 + 500 * 4.25 + 2000 * 3.75) / 60 / 1000
    closed = meter.closed_quarter(Q0)
    assert closed is not None
    assert closed.charge_kwh == pytest.approx(expected, abs=1e-9)
    assert closed.discharge_kwh == 0.0
    assert closed.coverage == pytest.approx(1.0)


def test_charge_and_discharge_are_kept_separate() -> None:
    meter = BatteryFlowMeter(UTC)
    for minute, power in [(0, 2000.0), (5, -1200.0), (10, 0.0), (15, 0.0)]:
        meter.add_sample(at(minute), power)
    closed = meter.closed_quarter(Q0)
    assert closed is not None
    assert closed.charge_kwh == pytest.approx(2000 * 5 / 60 / 1000, abs=1e-9)
    assert closed.discharge_kwh == pytest.approx(1200 * 5 / 60 / 1000, abs=1e-9)


def test_gap_beyond_limit_reduces_coverage_and_invents_no_energy() -> None:
    meter = BatteryFlowMeter(UTC)
    meter.add_sample(at(0), 1000.0)
    meter.add_sample(at(2), 1000.0)
    meter.add_sample(at(12), -1000.0)  # 10 min gap: beyond the 300 s limit
    meter.add_sample(at(15), 0.0)
    closed = meter.closed_quarter(Q0)
    assert closed is not None
    assert closed.coverage < MIN_QUARTER_COVERAGE
    assert closed.charge_kwh <= 1000 * 5 / 60 / 1000 + 1e-9
    assert closed.discharge_kwh <= 1000 * 3 / 60 / 1000 + 1e-9


def test_none_sample_marks_source_unusable() -> None:
    meter = BatteryFlowMeter(UTC)
    meter.add_sample(at(0), 1000.0)
    meter.add_sample(at(3), None)
    meter.add_sample(at(15), None)
    closed = meter.closed_quarter(Q0)
    assert closed is not None
    assert closed.charge_kwh == pytest.approx(1000 * 3 / 60 / 1000, abs=1e-9)
    assert closed.coverage < MIN_QUARTER_COVERAGE


def test_duplicate_and_late_samples_do_not_double_count() -> None:
    meter = BatteryFlowMeter(UTC)
    for minute, power in [
        (0, 1000.0),
        (5, 1000.0),
        (5, 1000.0),
        (3, 1000.0),
        (10, 1000.0),
    ]:
        meter.add_sample(at(minute), power)
    meter.add_sample(at(15), 0.0)
    closed = meter.closed_quarter(Q0)
    assert closed is not None
    # Held 1000 W for the first 5 min, repeated and late samples add nothing; the held
    # value carries to the boundary.
    assert closed.charge_kwh == pytest.approx(1000 * 15 / 60 / 1000, abs=1e-9)


def test_closed_quarters_older_than_48h_are_pruned() -> None:
    meter = BatteryFlowMeter(UTC)
    meter.add_sample(at(0), 1000.0)
    meter.add_sample(at(15), 1000.0)
    assert meter.closed_quarter(Q0) is not None
    later = Q0 + RETENTION + timedelta(minutes=1)
    meter.add_sample(later, 1000.0)
    assert meter.closed_quarter(Q0) is None
    assert meter.closed_quarter(Q1) is None or later - Q1 <= RETENTION


# --- quarter measurement resolution (#2855) ---


def test_resolve_quarter_measurement_integrates_charge_minus_discharge() -> None:
    m = resolve_quarter_measurement(MeasuredQuarter(0.5, 1.5, 0.95), 0.8)
    assert m.kwh == pytest.approx(-1.0)
    assert m.kw == pytest.approx(-4.0)
    assert m.abs_kw == pytest.approx(8.0)
    assert (m.source, m.reason, m.coverage) == ("integrated", None, 0.95)


def test_resolve_quarter_measurement_reasons() -> None:
    missing = resolve_quarter_measurement(None, 0.8)
    assert (missing.kw, missing.kwh, missing.reason) == (None, None, "no_samples")
    low = resolve_quarter_measurement(MeasuredQuarter(1.0, 0.0, 0.79), 0.8)
    assert (low.kw, low.kwh, low.reason, low.coverage) == (
        None,
        None,
        "low_coverage",
        0.79,
    )
    none = no_meter_measurement()
    assert (none.kw, none.kwh, none.reason) == (None, None, "no_meter")


def test_step_from_4_to_10_kw_gives_the_integral_not_the_instant_mean() -> None:
    """AC-2: 60 s meter samples; the refresh only sees three instants."""
    meter = BatteryFlowMeter(UTC)
    trace = PlanExecutionTrace()
    trace.plan(Q0, -2.0)
    for minute in range(16):
        power = -4000.0 if minute < 5 else -10000.0
        meter.add_sample(at(minute), power)
    # the refresh samples at 0, 5 and 10 min (instants -4, -4, -10 kW)
    for minute, power in ((0, -4000.0), (4, -4000.0), (10, -10000.0)):
        trace.sample(at(minute), 0.0, -power)
    closed = trace.sample(at(15), 0.0, 10000.0)
    m = resolve_quarter_measurement(
        meter.closed_quarter(closed.slot_start), MIN_QUARTER_COVERAGE
    )
    q = trace.resolve(Q0, m.kw, m.kwh, m.source, m.reason, m.coverage, m.abs_kw)
    integral_kwh = -(4.0 * 5 + 10.0 * 10) / 60
    assert q.measured_battery_kwh == pytest.approx(integral_kwh)
    assert q.measured_battery_kw == pytest.approx(integral_kwh / 0.25)
    instant_mean_kw = (-4.0 - 4.0 - 10.0) / 3
    assert q.measured_battery_kw != pytest.approx(instant_mean_kw, abs=0.5)


def test_one_held_sample_and_a_long_gap_are_not_measured() -> None:
    """AC-5: a constant held sample never fills two quarters."""
    meter = BatteryFlowMeter(UTC)
    meter.add_sample(at(0), -831.0)
    meter.add_sample(at(40), -831.0)  # next sample 40 min later
    for start in (Q0, Q1):
        m = resolve_quarter_measurement(
            meter.closed_quarter(start), MIN_QUARTER_COVERAGE
        )
        assert m.kw is None
        assert m.kwh is None
        assert m.reason in {"low_coverage", "no_samples"}


@pytest.mark.parametrize(
    ("power", "expected"),
    [
        (0.0, 0.0),
        (120.0, 0.0),
        (-120.0, 0.0),
        (-59.0, 0.0),
        (121.0, 121.0),
        (-121.0, -121.0),
        (500.0, 500.0),
        (None, None),
    ],
)
def test_floor_battery_power_noise_edges(power, expected) -> None:
    assert floor_battery_power_noise(power, 120) == expected


def test_unfloored_meter_counts_50w_the_floored_meter_drops() -> None:
    """AC-1/AC-2 at meter level: the raw instance sees below-floor power."""
    raw = BatteryFlowMeter(UTC)
    floored = BatteryFlowMeter(UTC)
    for minute in range(0, 16):
        moment = at(minute)
        power = 50.0
        raw.add_sample(moment, power)
        floored.add_sample(moment, floor_battery_power_noise(power, 120.0))
    q = raw.closed_quarter(Q0)
    assert q is not None and q.charge_kwh == pytest.approx(0.0125)
    f = floored.closed_quarter(Q0)
    assert f is not None and f.charge_kwh == 0.0


def test_source_reports_entity_and_last_sample() -> None:
    meter = BatteryFlowMeter(UTC, source_entity_id="sensor.battery_power_placeholder")
    assert meter.source() == ("sensor.battery_power_placeholder", None, None)
    t = datetime(2030, 1, 1, 10, 0, tzinfo=UTC)
    meter.add_sample(t, -500.0)
    meter.add_sample(t + timedelta(seconds=30), None)
    meter.add_sample(t + timedelta(seconds=60), 250.0)
    assert meter.source() == (
        "sensor.battery_power_placeholder",
        250.0,
        t + timedelta(seconds=60),
    )


def test_source_without_entity_id_is_none() -> None:
    assert BatteryFlowMeter(UTC).source() == (None, None, None)


LIMITS_W = (10_000.0, 8_075.0)


def _spike_meter(limits=LIMITS_W) -> BatteryFlowMeter:
    """Held 0 W with one 40 s sample at -11.15 kW, then the next quarter opens."""
    meter = BatteryFlowMeter(UTC, None, limits)
    for minute in range(0, 14):
        meter.add_sample(at(minute), 0.0)
    meter.add_sample(at(14), -11_150.0)
    meter.add_sample(at(14, Q0) + timedelta(seconds=40), 0.0)
    for minute in range(15, 31):
        meter.add_sample(at(minute), 0.0)
    return meter


def test_over_limit_discharge_spike_is_counted_with_its_energy_and_peak() -> None:
    quarter = _spike_meter().closed_quarter(Q0)
    assert quarter is not None
    assert quarter.over_limit_samples == 1
    assert quarter.over_limit_discharge_kwh == pytest.approx(11_150.0 * 40 / 3.6e6)
    assert quarter.over_limit_charge_kwh == 0.0
    assert quarter.peak_w == 11_150.0


def test_over_limit_charge_spike_uses_the_charge_limit() -> None:
    meter = BatteryFlowMeter(UTC, None, LIMITS_W)
    meter.add_sample(at(0), 0.0)
    meter.add_sample(at(1), 9_000.0)  # above the 8.075 kW charge limit
    meter.add_sample(at(1.5), -9_000.0)  # below the 10 kW discharge limit
    meter.add_sample(at(16), 0.0)
    quarter = meter.closed_quarter(Q0)
    assert quarter is not None
    assert quarter.over_limit_samples == 1
    assert quarter.over_limit_charge_kwh == pytest.approx(9_000.0 * 30 / 3.6e6)
    assert quarter.over_limit_discharge_kwh == 0.0
    assert quarter.peak_w == 9_000.0


def test_no_spike_reports_zero_samples_and_zero_peak() -> None:
    meter = BatteryFlowMeter(UTC, None, LIMITS_W)
    for minute in range(0, 17):
        meter.add_sample(at(minute), -3_000.0)
    quarter = meter.closed_quarter(Q0)
    assert quarter is not None
    assert (quarter.over_limit_samples, quarter.peak_w) == (0, 0.0)
    assert quarter.over_limit_discharge_kwh == 0.0


def test_no_limits_leaves_every_over_limit_field_none() -> None:
    quarter = _spike_meter(None).closed_quarter(Q0)
    assert quarter is not None
    assert quarter.over_limit_samples is None
    assert quarter.over_limit_discharge_kwh is None
    assert quarter.over_limit_charge_kwh is None
    assert quarter.peak_w is None


def test_limits_do_not_change_energy_or_coverage() -> None:
    with_limits = _spike_meter().closed_quarter(Q0)
    without = _spike_meter(None).closed_quarter(Q0)
    assert with_limits is not None and without is not None
    assert with_limits.charge_kwh == without.charge_kwh
    assert with_limits.discharge_kwh == without.discharge_kwh
    assert with_limits.coverage == without.coverage


def test_limits_can_be_a_callable_resolved_per_sample() -> None:
    state = {"limits": None}
    meter = BatteryFlowMeter(UTC, None, lambda: state["limits"])
    meter.add_sample(at(0), 0.0)
    meter.add_sample(at(16), 0.0)
    first = meter.closed_quarter(Q0)
    assert first is not None and first.over_limit_samples is None
    state["limits"] = LIMITS_W
    meter.add_sample(at(17), -12_000.0)
    meter.add_sample(at(31), 0.0)
    second = meter.closed_quarter(Q1)
    assert second is not None and second.over_limit_samples == 1
