"""Per-quarter battery flow meter (#2493). Invented numbers only."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.const import MIN_QUARTER_COVERAGE
from custom_components.alpha_ems_manager.ems.insight.battery_flow_meter import (
    RETENTION,
    BatteryFlowMeter,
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
