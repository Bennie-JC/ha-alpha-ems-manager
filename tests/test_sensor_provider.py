"""Household load provider: total includes EV, sum invariant, no double count."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from custom_components.alpha_ems_manager.sensor_provider import (
    HouseholdLoad,
    household_load_from_record,
    household_load_today,
)
from custom_components.alpha_ems_manager.storage import DayRecord

DAY = date(2026, 6, 1)


def make_day(measured, ev, ev_expected=True):
    record = DayRecord(day=DAY, tz_key="Europe/Amsterdam")
    record.measured = list(measured) + [None] * (96 - len(measured))
    record.ev = list(ev) + [None] * (96 - len(ev))
    record.ev_expected = [ev_expected] * 96
    record.pv = [None] * 96
    return record


def assert_invariant(load):
    parts = load.base_kwh + load.ev_kwh + sum(load.components_kwh.values())
    assert load.total_kwh == pytest.approx(parts + load.residual_kwh, abs=1e-6)
    assert load.sums_ok is True


def test_ev_less_day():
    load = household_load_from_record(make_day([0.2] * 8, [0.0] * 8))
    assert load.total_kwh == pytest.approx(1.6)
    assert load.base_kwh == pytest.approx(1.6)
    assert load.ev_kwh == pytest.approx(0.0)
    assert_invariant(load)


def test_ev_only_day():
    load = household_load_from_record(make_day([1.5] * 4, [1.5] * 4))
    assert load.total_kwh == pytest.approx(6.0)
    assert load.base_kwh == pytest.approx(0.0)
    assert load.ev_kwh == pytest.approx(6.0)
    assert_invariant(load)


def test_house_meter_containing_ev_counts_ev_once():
    # meter reads 0.3 base + 1.2 EV per quarter: total is the meter, not meter+EV
    load = household_load_from_record(make_day([1.5] * 4, [1.2] * 4))
    assert load.total_kwh == pytest.approx(6.0)
    assert load.base_kwh == pytest.approx(1.2)
    assert load.ev_kwh == pytest.approx(4.8)
    assert load.base_kwh + load.ev_kwh == pytest.approx(load.total_kwh)
    assert_invariant(load)


def test_no_ev_configured_is_not_corrected():
    # ev_expected False and no EV series: base equals the measurement, no subtraction
    record = make_day([0.4] * 4, [None] * 4, ev_expected=False)
    load = household_load_from_record(record)
    assert load.base_kwh == pytest.approx(1.6)
    assert load.total_kwh == pytest.approx(1.6)
    assert_invariant(load)


def test_missing_ev_reading_quarter_is_excluded_everywhere():
    record = make_day([0.5, 0.5, 0.5], [0.1, None, 0.1])
    load = household_load_from_record(record)
    assert load.total_kwh == pytest.approx(1.0)
    assert load.base_kwh + load.ev_kwh == pytest.approx(load.total_kwh)


def test_noise_clamp_keeps_sum():
    load = household_load_from_record(make_day([0.50, 0.50], [0.505, 0.0]))
    assert load.sums_ok is True
    assert load.total_kwh == pytest.approx(
        load.base_kwh + load.ev_kwh + load.residual_kwh
    )


def test_missing_sources_give_none_not_exception():
    assert household_load_from_record(None) == HouseholdLoad()
    assert household_load_from_record(make_day([], [])) == HouseholdLoad()
    assert household_load_today(SimpleNamespace()) == HouseholdLoad()
    broken = SimpleNamespace(
        store=SimpleNamespace(days=None),
        lp_plan_view=lambda: 1 / 0,
        display_plan_view=lambda: 1 / 0,
    )
    assert household_load_today(broken) == HouseholdLoad()


def test_today_uses_record_and_lp_remainder():
    record = make_day([1.5] * 4, [1.2] * 4)
    day = SimpleNamespace(total_kwh=7.5, components_kwh={"ev": 2.0})
    view = SimpleNamespace(expectation=SimpleNamespace(today=day))
    coordinator = SimpleNamespace(
        store=SimpleNamespace(days={DAY: record}),
        lp_plan_view=lambda: view,
        display_plan_view=lambda: view,
    )
    with patch(
        "custom_components.alpha_ems_manager.sensor_provider.dt_util.now"
    ) as now:
        now.return_value.date.return_value = DAY
        load = household_load_today(coordinator)
    assert load.total_kwh == pytest.approx(6.0)
    assert load.lp_remainder_kwh == 7.5
    assert load.lp_components_kwh == {"ev": 2.0}
    assert_invariant(load)


def test_adapt_today_has_no_measured_total_parameter():
    import inspect

    from custom_components.alpha_ems_manager.forecast import adapt_today

    params = inspect.signature(adapt_today).parameters
    assert "measured_total_kwh" not in params
    assert "baseline_so_far_kwh" in params
    assert "measured_total_kwh" not in inspect.getsource(adapt_today)
