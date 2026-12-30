"""Option ``learned_base_subtract_airco`` (#5136): baseline_at, counters, definition."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from custom_components.alpha_ems_manager.const import (
    CONF_DEVICE_ROLES,
    CONF_LEARNED_BASE_SUBTRACT_AIRCO,
    DEFAULT_LEARNED_BASE_SUBTRACT_AIRCO,
)
from custom_components.alpha_ems_manager.ems.forecast.device_roles import (
    learned_base_subtract_roles,
)
from custom_components.alpha_ems_manager.forecast import collect_forecast_inputs
from custom_components.alpha_ems_manager.forecast_history import (
    baseline_definition,
    build_outcome,
)

from .synthetic import TZ, empty_day

DAY = date(2026, 8, 18)
AIRCO = ("airco",)


def _record(airco_gap: int | None = None):
    record = empty_day(DAY, TZ)
    for index in range(record.interval_count):
        record.record_interval(
            index,
            measured_kwh=1.0,
            ev_kwh=0.25,
            ev_expected=True,
            role_kwh={"airco": None if index == airco_gap else 0.5},
        )
    return record


def test_default_is_off_and_key_name() -> None:
    assert DEFAULT_LEARNED_BASE_SUBTRACT_AIRCO is False
    assert CONF_LEARNED_BASE_SUBTRACT_AIRCO == "learned_base_subtract_airco"


def test_baseline_at_subtracts_airco_like_the_ev() -> None:
    record = _record()
    assert record.baseline_at(3) == 0.75
    assert record.baseline_at(3, ()) == 0.75
    assert record.baseline_at(3, AIRCO) == pytest.approx(0.25)


def test_baseline_at_clamps_at_zero_and_gaps_are_none() -> None:
    record = _record(airco_gap=5)
    assert record.baseline_at(5) == 0.75  # legacy ignores the airco gap
    assert record.baseline_at(5, AIRCO) is None
    record.role_kwh["airco"][6] = 2.0
    assert record.baseline_at(6, AIRCO) == 0.0
    no_role = empty_day(DAY, TZ)
    no_role.record_interval(0, measured_kwh=1.0, ev_kwh=None, ev_expected=False)
    assert no_role.baseline_at(0, AIRCO) is None


def test_quality_counters_stay_ev_only() -> None:
    record = _record(airco_gap=5)
    count, total = record.baseline_valid_count, record.baseline_total_kwh
    assert count == record.interval_count
    assert total == pytest.approx(0.75 * record.interval_count)
    # The option-aware total is a separate method and drops the gap.
    assert record.baseline_total_for(()) == total
    assert record.baseline_total_for(AIRCO) == pytest.approx(
        0.25 * (record.interval_count - 1)
    )
    # Counters are unchanged by anything the option does.
    assert record.baseline_valid_count == count
    assert record.baseline_total_kwh == total


def test_usable_day_gate_is_ev_only() -> None:
    # Every airco sample is missing: with the option on the buckets are empty,
    # but the day is still "usable" (gated on the EV-only count).
    record = empty_day(DAY, TZ)
    for index in range(record.interval_count):
        record.record_interval(index, measured_kwh=1.0, ev_kwh=0.0, ev_expected=True)
    reference = date(2026, 8, 19)
    off = collect_forecast_inputs([record], reference)
    on = collect_forecast_inputs([record], reference, AIRCO)
    assert off.usable == on.usable == [record]
    assert off.buckets and not on.buckets


def test_buckets_use_the_subtracted_base() -> None:
    reference = date(2026, 8, 19)
    off = collect_forecast_inputs([_record()], reference)
    on = collect_forecast_inputs([_record()], reference, AIRCO)
    assert {v for obs in off.buckets.values() for _, _, v in obs} == {0.75}
    assert {v for obs in on.buckets.values() for _, _, v in obs} == {0.25}


def test_outcome_actual_uses_the_same_definition() -> None:
    kwargs = {
        "finalized_at": datetime(2026, 8, 19, 12, tzinfo=TZ),
        "fallback_tz_key": "Europe/Amsterdam",
        "fallback_interval_count": 96,
    }
    off = build_outcome(DAY, _record(), [], **kwargs)
    on = build_outcome(DAY, _record(), [], subtract_roles=AIRCO, **kwargs)
    assert off.actual[0] == 0.75
    assert on.actual[0] == pytest.approx(0.25)


def test_baseline_definition_suffix() -> None:
    assert baseline_definition("sensor.ev") == "ev:sensor.ev"
    assert baseline_definition("sensor.ev", ()) == "ev:sensor.ev"
    assert baseline_definition("sensor.ev", AIRCO) == "ev:sensor.ev+airco"
    assert baseline_definition(None, AIRCO) == "none+airco"
    assert baseline_definition(None) == "none"


def test_roles_helper_needs_option_and_an_airco_role() -> None:
    roles = {CONF_DEVICE_ROLES: {"sensor.ac": "airco"}}
    assert learned_base_subtract_roles({}) == ()
    assert learned_base_subtract_roles(roles) == ()
    on = {**roles, CONF_LEARNED_BASE_SUBTRACT_AIRCO: True}
    assert learned_base_subtract_roles(on) == AIRCO
    assert learned_base_subtract_roles({CONF_LEARNED_BASE_SUBTRACT_AIRCO: True}) == ()
    boiler = {**on, CONF_DEVICE_ROLES: {"sensor.b": "boiler"}}
    assert learned_base_subtract_roles(boiler) == ()
