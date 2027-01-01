"""Insight sensors: values, units, classes and the ``last_reset`` hook."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from freezegun import freeze_time
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import CURRENCY_EURO, EntityCategory
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager.const import (
    CONF_AIRCO_PLANNING_ENABLED,
    ECONOMIC_ACTION_OPTIONS,
    NG_ACTION_OPTIONS,
)
from custom_components.alpha_ems_manager.ems.insight.accounting import NetReturn
from custom_components.alpha_ems_manager.ems.insight.explain import (
    REASON_KEYS,
    Action,
    Explanation,
)
from custom_components.alpha_ems_manager.ems.insight.snapshot import InsightSnapshot
from custom_components.alpha_ems_manager.ems_runner import NetReturnAccumulator
from custom_components.alpha_ems_manager.sensor import (
    _NG_NET_RETURN_BASIS_NOTE as NG_BASIS_NOTE,
)
from custom_components.alpha_ems_manager.sensor import (
    SENSORS,
    AlphaEmsSensor,
)

AMS = ZoneInfo("Europe/Amsterdam")
NG = {d.key: d for d in SENSORS if d.key.startswith("ng_")}
NET = NetReturn(1.0, 2.0, -0.5, 0.25, 2.75)


def _snapshot(**over) -> InsightSnapshot:
    base = {
        "plan_horizon_end": None,
        "plan_horizon_h": 24.0,
        "next_action": Action.CHARGE,
        "next_action_reason": Explanation(
            Action.CHARGE,
            "charge_pv_surplus",
            (("price", 0.2), ("value", 0.1)),
            ("soc_max",),
        ),
        "plan_net_cost_eur": -1.5,
        "plan_terminal_value_eur": 0.4,
        "solve_time_ms": 120.0,
        "active_strategy": "lp",
        "fallback_reason": None,
        "net_today_eur": 2.75,
        "net_month_eur": 10.0,
        "net_today": NET,
        "net_month": NET,
    }
    base.update(over)
    return InsightSnapshot(**base)


def _sensor(key: str, insight, plan=None) -> AlphaEmsSensor:
    coordinator = SimpleNamespace(
        insight=insight,
        battery_plan=plan,
        hass=SimpleNamespace(data={}),
        last_update_success=True,
        entry=SimpleNamespace(entry_id="e1", title="t"),
    )
    return AlphaEmsSensor(coordinator, NG[key])


@pytest.mark.parametrize(("extended", "maximum"), [(None, 48.0), (True, 96.0)])
def test_plan_horizon_attribute_follows_the_extended_option(extended, maximum) -> None:
    options = {} if extended is None else {"horizon_extended_enabled": extended}
    coordinator = SimpleNamespace(
        insight=_snapshot(),
        last_update_success=True,
        entry=SimpleNamespace(entry_id="e1", title="t", data={}, options=options),
    )
    sensor = AlphaEmsSensor(coordinator, NG["ng_plan_horizon"])
    assert sensor.native_value == 24.0
    assert sensor.extra_state_attributes["max_horizon_h"] == maximum


def test_twelve_unique_sensors() -> None:
    assert len(NG) == 15
    ids = {_sensor(k, None).unique_id for k in NG}
    assert ids == {f"e1_{k}" for k in NG}


@pytest.mark.parametrize("key", sorted(NG))
def test_no_snapshot_reports_none(key: str) -> None:
    for insight in (None,):
        s = _sensor(key, insight)
        assert s.native_value is None
        assert s.last_reset is None
        assert isinstance(s.extra_state_attributes, dict)
    # A coordinator without the attribute at all behaves the same.
    bare = AlphaEmsSensor(
        SimpleNamespace(
            hass=SimpleNamespace(data={}),
            entry=SimpleNamespace(entry_id="e1", title="t"),
        ),
        NG[key],
    )
    assert bare.native_value is None


def test_values_units_and_classes() -> None:
    snap = _snapshot()
    expect = {
        "ng_next_action": "charge",
        "ng_decision_reason": "charge_pv_surplus",
        "ng_plan_horizon": 24.0,
        "ng_plan_net_cost": -1.5,
        "ng_solve_time": 120.0,
        "ng_active_strategy": "lp",
        "ng_fallback_reason": "none",
        "ng_net_return_today": 2.75,
        "ng_net_return_month": 10.0,
    }
    for key, value in expect.items():
        assert _sensor(key, snap).native_value == value, key
    assert NG["ng_plan_horizon"].device_class == SensorDeviceClass.DURATION
    assert NG["ng_plan_horizon"].native_unit_of_measurement == "h"
    assert NG["ng_plan_net_cost"].device_class == SensorDeviceClass.MONETARY
    assert NG["ng_plan_net_cost"].native_unit_of_measurement == CURRENCY_EURO
    assert NG["ng_plan_net_cost"].state_class is None
    assert NG["ng_solve_time"].native_unit_of_measurement == "ms"
    assert NG["ng_solve_time"].state_class == SensorStateClass.MEASUREMENT
    for key in ("ng_net_return_today", "ng_net_return_month"):
        assert NG[key].state_class == SensorStateClass.TOTAL
        assert NG[key].device_class == SensorDeviceClass.MONETARY
        attrs = _sensor(key, snap).extra_state_attributes
        assert attrs["total_eur"] == 2.75 and attrs["wear_eur"] == -0.5
    attrs = _sensor("ng_decision_reason", snap).extra_state_attributes
    assert attrs["binding"] == ["soc_max"] and attrs["price"] == 0.2


def test_net_return_attributes_expose_discharge_basis() -> None:
    snap = _snapshot(
        net_today=NetReturn(1.0, 2.0, -0.5, 0.25, 2.75, 20.12345, None, 7.65432),
        net_month=NetReturn(1.0, 2.0, -0.5, 0.25, 2.75, 20.12345, None, 7.65432),
    )
    for key in ("ng_net_return_today", "ng_net_return_month"):
        attrs = _sensor(key, snap).extra_state_attributes
        assert attrs["discharge_dc_kwh"] == 7.654
        assert attrs["throughput_dc_kwh"] == 20.123
        assert "equal split" in attrs["wear_basis_note"]
        assert attrs["wear_eur"] == -0.5
    old = _snapshot(net_today=NET)
    attrs = _sensor("ng_net_return_today", old).extra_state_attributes
    assert attrs["discharge_dc_kwh"] is None
    assert attrs["throughput_dc_kwh"] is None
    assert _sensor("ng_net_return_today", old).native_value == 2.75


def test_plan_cost_and_solve_time_go_unknown_after_a_failed_round() -> None:
    live = _snapshot(plan_net_cost_eur=-1.5, solve_time_ms=120.0)
    assert _sensor("ng_plan_net_cost", live).native_value == -1.5
    assert _sensor("ng_solve_time", live).native_value == 120.0
    cleared = replace(live, plan_net_cost_eur=None, solve_time_ms=None)
    assert _sensor("ng_plan_net_cost", cleared).native_value is None
    assert _sensor("ng_solve_time", cleared).native_value is None
    recovered = replace(cleared, plan_net_cost_eur=-2.5, solve_time_ms=80.0)
    assert _sensor("ng_plan_net_cost", recovered).native_value == -2.5
    assert _sensor("ng_solve_time", recovered).native_value == 80.0


def test_unknown_values_are_none_not_zero() -> None:
    snap = _snapshot(
        plan_horizon_h=None,
        solve_time_ms=None,
        net_today_eur=None,
        next_action=None,
        next_action_reason=None,
        net_today=None,
    )
    for key in ("ng_plan_horizon", "ng_solve_time", "ng_net_return_today"):
        assert _sensor(key, snap).native_value is None
    assert _sensor("ng_next_action", snap).native_value is None
    assert _sensor("ng_decision_reason", snap).native_value is None
    assert _sensor("ng_net_return_today", snap).extra_state_attributes == {
        "incomplete_minutes": 0.0,
        "baseline": "house_without_battery",
        "basis_note": NG_BASIS_NOTE,
        "unavailable_reason": "no_day_data",
        "unavailable_reason_text": (
            "The ledger has no data for this period yet, so there is no value to show."
        ),
    }


def test_values_outside_the_options_are_none() -> None:
    snap = _snapshot(next_action="bogus", fallback_reason="weird", active_strategy="x")
    assert _sensor("ng_next_action", snap).native_value is None
    assert _sensor("ng_fallback_reason", snap).native_value is None
    assert _sensor("ng_active_strategy", snap).native_value is None


def test_action_options_are_the_four_actions_and_economic_is_untouched() -> None:
    assert tuple(NG["ng_next_action"].options) == NG_ACTION_OPTIONS
    # ``export`` is the display of an executing net_export target (#5242).
    assert set(NG_ACTION_OPTIONS) == {a.value for a in Action} | {"native", "export"}
    assert tuple(NG["ng_decision_reason"].options) == REASON_KEYS
    assert len(ECONOMIC_ACTION_OPTIONS) > 4


def test_existing_sensors_have_no_last_reset() -> None:
    with_reset = ("ng_net_return", "ng_equivalent_cycles")
    for d in SENSORS:
        if not d.key.startswith(with_reset):
            assert d.last_reset_fn is None


@pytest.fixture
def ams_tz():
    old = dt_util.DEFAULT_TIME_ZONE
    dt_util.set_default_time_zone(AMS)
    yield
    dt_util.set_default_time_zone(old)


def _snapshot_at(now_utc: datetime, **over) -> InsightSnapshot:
    """A snapshot whose reset moments come from an accumulator cycle at ``now``."""
    acc = NetReturnAccumulator()
    flows = SimpleNamespace(
        house_load_w=1000.0,
        pv_w=0.0,
        grid_import_w=1000.0,
        grid_export_w=0.0,
        battery_charge_w=0.0,
        battery_discharge_w=0.0,
    )
    acc.add(now_utc - timedelta(minutes=5), flows, 5.0, (0.3, 0.1), AMS, 0.0)
    acc.add(now_utc, flows, 5.0, (0.3, 0.1), AMS, 0.0)
    return _snapshot(**{**acc.snapshot_fields(), **over})


@pytest.mark.parametrize(
    ("now_utc", "day", "month"),
    [
        # DST ends on Sunday 2026-10-25 (25 hours long).
        (
            datetime(2026, 10, 25, 12, 0, tzinfo=ZoneInfo("UTC")),
            datetime(2026, 10, 25, 0, 0, tzinfo=AMS),
            datetime(2026, 10, 1, 0, 0, tzinfo=AMS),
        ),
        # Month boundary: 23:59 on the 31st versus 00:01 on the 1st (local).
        (
            datetime(2026, 10, 31, 22, 59, tzinfo=ZoneInfo("UTC")),
            datetime(2026, 10, 31, 0, 0, tzinfo=AMS),
            datetime(2026, 10, 1, 0, 0, tzinfo=AMS),
        ),
        (
            datetime(2026, 10, 31, 23, 1, tzinfo=ZoneInfo("UTC")),
            datetime(2026, 11, 1, 0, 0, tzinfo=AMS),
            datetime(2026, 11, 1, 0, 0, tzinfo=AMS),
        ),
    ],
)
def test_last_reset_is_local_midnight(ams_tz, now_utc, day, month) -> None:
    snap = _snapshot_at(now_utc)
    today = _sensor("ng_net_return_today", snap).last_reset
    this_month = _sensor("ng_net_return_month", snap).last_reset
    assert today.tzinfo is not None and this_month.tzinfo is not None
    assert today == day and this_month == month
    assert today.utcoffset() == day.utcoffset()
    assert this_month.utcoffset() == month.utcoffset()


def test_last_reset_does_not_depend_on_the_clock_at_read_time(ams_tz) -> None:
    """Just after midnight an old value must not carry the new ``last_reset``."""
    snap = _snapshot_at(datetime(2026, 10, 31, 22, 55, tzinfo=ZoneInfo("UTC")))
    sensor = _sensor("ng_net_return_today", snap)
    with freeze_time(datetime(2026, 11, 1, 0, 5, tzinfo=ZoneInfo("UTC"))):
        assert sensor.last_reset == datetime(2026, 10, 31, 0, 0, tzinfo=AMS)
    assert _sensor("ng_net_return_today", _snapshot()).last_reset is None


def test_net_return_sensors_expose_the_soc_revaluation_as_attribute() -> None:
    snap = _snapshot(soc_revaluation_today_eur=-0.2, soc_revaluation_month_eur=0.3)
    today = _sensor("ng_net_return_today", snap).extra_state_attributes
    month = _sensor("ng_net_return_month", snap).extra_state_attributes
    assert today["soc_revaluation_eur"] == -0.2
    assert month["soc_revaluation_eur"] == 0.3
    bare = _sensor("ng_net_return_today", _snapshot()).extra_state_attributes
    assert "soc_revaluation_eur" not in bare


def test_net_return_sensors_show_cash_stored_value_and_their_sum() -> None:
    snap = _snapshot(net_today_eur=-0.5, soc_revaluation_today_eur=0.669)
    attrs = _sensor("ng_net_return_today", snap).extra_state_attributes
    assert attrs["cash_result_eur"] == -0.5
    assert attrs["soc_revaluation_eur"] == 0.669
    assert attrs["net_incl_stored_value_eur"] == pytest.approx(0.169)


def test_net_return_sum_is_absent_without_revaluation() -> None:
    snap = _snapshot(net_today_eur=-0.5)
    attrs = _sensor("ng_net_return_today", snap).extra_state_attributes
    assert "net_incl_stored_value_eur" not in attrs
    assert "cash_result_eur" not in attrs


def test_net_return_state_is_unknown_without_data() -> None:
    snap = _snapshot(net_today_eur=None, net_month_eur=None, net_today=None)
    assert _sensor("ng_net_return_today", snap).native_value is None
    assert _sensor("ng_net_return_month", snap).native_value is None


def test_start_advice_sensor_state_attributes_and_reason() -> None:
    from datetime import timedelta

    from custom_components.alpha_ems_manager.ems.insight.start_advice import (
        StartAdvice,
    )

    t0 = datetime(2026, 1, 1, 12, 0, tzinfo=AMS)
    advice = StartAdvice(4, 6, 0.2, 0.4)
    snap = _snapshot(start_advice=advice, start_advice_at=t0 + timedelta(minutes=60))
    s = _sensor("ng_start_advice_time", snap)
    assert s.native_value == t0 + timedelta(minutes=60)
    attrs = s.extra_state_attributes
    assert attrs["end"] == t0 + timedelta(minutes=90)
    assert attrs["cost_eur"] == 0.2 and attrs["saving_eur"] == 0.4
    assert s.available is True
    assert s.entity_description.device_class == SensorDeviceClass.TIMESTAMP
    assert s.entity_description.entity_category == EntityCategory.DIAGNOSTIC
    assert s.unique_id == "e1_ng_start_advice_time"
    for snap in (None, _snapshot()):
        gone = _sensor("ng_start_advice_time", snap)
        assert gone.available is True
        assert gone.native_value is None
        assert (
            gone.extra_state_attributes["unavailable_reason"] == "no_deferrable_device"
        )


def _wear_snapshot(throughput):
    return _snapshot(net_today=NetReturn(1.0, 2.0, -0.5, 0.25, 2.75, throughput))


def _plan(capacity_kwh, usable_energy_kwh=4.0):
    return SimpleNamespace(
        inputs=SimpleNamespace(capacity_kwh=capacity_kwh),
        usable_energy_kwh=usable_energy_kwh,
    )


def test_cycles_do_not_change_with_the_reserve() -> None:
    snap = _wear_snapshot(20.0)
    for usable in (2.0, 4.5):
        cycles = _sensor("ng_equivalent_cycles_today", snap, _plan(5.0, usable))
        assert cycles.native_value == 2.0


def test_throughput_and_cycles_from_nominal_capacity() -> None:
    snap = _wear_snapshot(20.0)
    plan = _plan(5.0)
    assert _battery_throughput(snap, plan).native_value == 20.0
    cycles = _sensor("ng_equivalent_cycles_today", snap, plan)
    assert cycles.native_value == 2.0
    assert cycles.extra_state_attributes == {
        "nominal_capacity_kwh": 5.0,
        "unavailable_reason": None,
        "unavailable_reason_text": None,
    }


def test_cycles_unknown_without_plan_but_throughput_stays() -> None:
    snap = _wear_snapshot(20.0)
    assert _battery_throughput(snap, None).native_value == 20.0
    assert _sensor("ng_equivalent_cycles_today", snap, None).native_value is None
    for usable in (None, 0.0, -1.0):
        plan = _plan(usable)
        assert _sensor("ng_equivalent_cycles_today", snap, plan).native_value is None


def test_wear_sensors_unavailable_without_throughput_or_snapshot() -> None:
    plan = _plan(5.0)
    for key in ("ng_equivalent_cycles_today", "battery_throughput"):
        make = (
            _battery_throughput
            if key == "battery_throughput"
            else lambda snap, plan, key=key: _sensor(key, snap, plan)
        )
        assert make(None, plan).native_value is None
        assert make(_wear_snapshot(None), plan).native_value is None
        assert make(_snapshot(net_today=None), plan).native_value is None


@pytest.mark.parametrize(
    ("now_utc", "day", "month"),
    [
        # Ordinary day.
        (
            datetime(2026, 6, 15, 10, 0, tzinfo=ZoneInfo("UTC")),
            datetime(2026, 6, 15, 0, 0, tzinfo=AMS),
            datetime(2026, 6, 1, 0, 0, tzinfo=AMS),
        ),
        # DST starts on Sunday 2026-03-29 (23 hours long).
        (
            datetime(2026, 3, 29, 12, 0, tzinfo=ZoneInfo("UTC")),
            datetime(2026, 3, 29, 0, 0, tzinfo=AMS),
            datetime(2026, 3, 1, 0, 0, tzinfo=AMS),
        ),
        # DST ends on Sunday 2026-10-25 (25 hours long).
        (
            datetime(2026, 10, 25, 23, 30, tzinfo=ZoneInfo("UTC")),
            datetime(2026, 10, 26, 0, 0, tzinfo=AMS),
            datetime(2026, 10, 1, 0, 0, tzinfo=AMS),
        ),
    ],
)
def test_daily_financial_sensors_pin_total_units_and_reset(
    ams_tz, now_utc, day, month
) -> None:
    pinned = {
        "ng_net_return_today": (SensorStateClass.TOTAL, CURRENCY_EURO, day),
        "ng_net_return_month": (SensorStateClass.TOTAL, CURRENCY_EURO, month),
        "ng_equivalent_cycles_today": (SensorStateClass.TOTAL, "cycles", day),
    }
    snap = _snapshot_at(now_utc, net_today=NetReturn(0, 0, 0, 0, 0, 1.0))
    plan = _plan(3.0)
    for key, (state_class, unit, reset) in pinned.items():
        assert NG[key].state_class == state_class, key
        assert NG[key].native_unit_of_measurement == unit, key
        got = _sensor(key, snap, plan).last_reset
        assert got == reset and got.utcoffset() == reset.utcoffset(), key


def test_wear_sensors_rounding_category_and_class() -> None:
    plan = _plan(3.0)
    snap = _wear_snapshot(1.23456)
    assert _battery_throughput(snap, plan).native_value == 1.235
    assert _sensor("ng_equivalent_cycles_today", snap, plan).native_value == 0.206
    key = "ng_equivalent_cycles_today"
    assert NG[key].entity_category == EntityCategory.DIAGNOSTIC
    assert NG[key].state_class == SensorStateClass.TOTAL
    assert NG[key].last_reset_fn is not None
    assert NG["ng_equivalent_cycles_today"].native_unit_of_measurement == "cycles"


def _measured_idle(incomplete=0.0, throughput=0.0):
    return replace(_wear_snapshot(throughput), incomplete_minutes_today=incomplete)


def _at_local(hour, minute):
    return freeze_time(
        datetime(2026, 6, 15, hour, minute, 30, tzinfo=AMS).astimezone(UTC)
    )


def test_idle_measured_day_is_zero_not_unknown(ams_tz) -> None:
    plan = _plan(5.0)
    with _at_local(10, 0):
        snap = _measured_idle()
        assert _battery_throughput(snap, plan).native_value == 0.0
        cycles = _sensor("ng_equivalent_cycles_today", snap, plan)
        assert cycles.native_value == 0.0
        assert cycles.extra_state_attributes["unavailable_reason"] is None


@pytest.mark.parametrize(
    ("incomplete", "measured"), [(59.0, True), (60.0, False), (75.0, False)]
)
def test_minute_boundary_of_no_measured_minute(ams_tz, incomplete, measured) -> None:
    plan = _plan(5.0)
    with _at_local(1, 0):  # 60 whole minutes elapsed
        snap = _measured_idle(incomplete)
        throughput = _battery_throughput(snap, plan)
        cycles = _sensor("ng_equivalent_cycles_today", snap, plan)
        if measured:
            assert throughput.native_value == 0.0
            assert cycles.native_value == 0.0
        else:
            assert throughput.native_value is None
            assert cycles.native_value is None
            assert cycles.extra_state_attributes["unavailable_reason"] == "no_day_data"
            assert (
                throughput.extra_state_attributes.get("unavailable_reason")
                == "no_day_data"
            )


def test_unmeasured_day_at_local_midnight_is_unknown(ams_tz) -> None:
    with _at_local(0, 0):
        snap = _measured_idle()
        assert _battery_throughput(snap, _plan(5.0)).native_value is None


def test_normal_day_with_some_incomplete_minutes_keeps_its_value(ams_tz) -> None:
    with _at_local(12, 0):
        snap = _measured_idle(incomplete=30.0, throughput=20.0)
        assert _battery_throughput(snap, _plan(5.0)).native_value == 20.0
        cycles = _sensor("ng_equivalent_cycles_today", snap, _plan(5.0))
        assert cycles.native_value == 2.0


def _battery_throughput(snap, plan):
    coordinator = SimpleNamespace(
        insight=snap,
        battery_plan=plan,
        last_update_success=True,
        entry=SimpleNamespace(entry_id="e1", title="t"),
    )
    desc = next(d for d in SENSORS if d.key == "battery_throughput")
    return AlphaEmsSensor(coordinator, desc)


def test_battery_throughput_has_no_energy_class_and_no_state_class() -> None:
    desc = next(d for d in SENSORS if d.key == "battery_throughput")
    assert desc.device_class is None
    assert desc.state_class is None
    assert desc.native_unit_of_measurement == "kWh"


def test_battery_throughput_carries_cycles() -> None:
    snap = _wear_snapshot(20.0)
    plan = _plan(5.0)
    new = _battery_throughput(snap, plan)
    assert new.native_value == 20.0
    assert new.extra_state_attributes == {
        "equivalent_cycles": 2.0,
        "nominal_capacity_kwh": 5.0,
        "unavailable_reason": None,
        "unavailable_reason_text": None,
    }
    assert _battery_throughput(None, None).native_value is None


def test_duplicate_throughput_today_sensor_is_retired() -> None:
    from custom_components.alpha_ems_manager.ems_runtime.deprecation_notices import (
        RETIRED_SENSORS,
    )

    assert "ng_throughput_today" in RETIRED_SENSORS
    assert "ng_throughput_today" not in NG
    assert [
        d.key for d in SENSORS if d.value_fn.__name__ == "_ng_throughput_today"
    ] == ["battery_throughput"]


def test_net_return_sensors_expose_incomplete_minutes() -> None:
    snap = replace(
        _snapshot(net_today=None),
        incomplete_minutes_today=12.5,
        incomplete_minutes_month=40.0,
    )
    assert _sensor("ng_net_return_today", snap).extra_state_attributes == {
        "incomplete_minutes": 12.5,
        "baseline": "house_without_battery",
        "basis_note": NG_BASIS_NOTE,
        "unavailable_reason": None,
        "unavailable_reason_text": None,
    }
    month = _sensor("ng_net_return_month", snap).extra_state_attributes
    assert month["incomplete_minutes"] == 40.0
    assert (
        _sensor("ng_net_return_today", _snapshot()).extra_state_attributes[
            "incomplete_minutes"
        ]
        == 0.0
    )


def test_month_sensor_shows_no_campaign_result_without_a_campaign() -> None:
    for coordinator in (
        SimpleNamespace(insight=None, entry=SimpleNamespace(entry_id="e1", title="t")),
        SimpleNamespace(
            insight=_snapshot(),
            _last_campaign_result=None,
            entry=SimpleNamespace(entry_id="e1", title="t"),
        ),
    ):
        attrs = NG["ng_net_return_month"].attributes_fn(coordinator)
        assert attrs["last_campaign_trade_result_eur"] is None
        assert attrs["last_campaign_ended_at"] is None
    # The day sensor does not carry the campaign figure.
    today = NG["ng_net_return_today"].attributes_fn(coordinator)
    assert "last_campaign_trade_result_eur" not in today


@pytest.mark.parametrize(
    "reason",
    [
        "plan_missing",
        "recovering",
        "recovery_timed_out",
        "gate_pending",
        "selector_error",
        "unknown_fallback",
    ],
)
def test_fallback_reason_sensor_shows_new_options(reason):
    snap = _snapshot(
        next_action="export", fallback_reason=reason, active_strategy="native"
    )
    assert _sensor("ng_fallback_reason", snap).native_value == reason


def test_fallback_reason_carries_the_recovery_cause_only_when_timed_out():
    cause = SimpleNamespace(ok_solves=2, reloads=1, last_failure="lp_infeasible")
    coordinator = SimpleNamespace(
        insight=_snapshot(fallback_reason="recovery_timed_out"),
        ems_live=SimpleNamespace(recovery_cause=cause),
        entry=SimpleNamespace(entry_id="e1", title="t"),
    )
    attrs = NG["ng_fallback_reason"].attributes_fn(coordinator)
    assert attrs == {"ok_solves": 2, "reloads": 1, "last_failure": "lp_infeasible"}
    coordinator.insight = _snapshot(fallback_reason="recovering")
    assert NG["ng_fallback_reason"].attributes_fn(coordinator) == {}
    coordinator.insight = _snapshot(fallback_reason="recovery_timed_out")
    coordinator.ems_live = SimpleNamespace(recovery_cause=None)
    assert NG["ng_fallback_reason"].attributes_fn(coordinator) == {}


# --- forecast error trend sensors (#910), synthetic data only ---------------


def _trend_sensor(quantity: str, trend) -> AlphaEmsSensor:
    from custom_components.alpha_ems_manager.sensor import (
        FORECAST_ERROR_TREND_SENSORS,
    )

    desc = next(
        d for d in FORECAST_ERROR_TREND_SENSORS if d.key.endswith(f"_{quantity}")
    )
    coordinator = SimpleNamespace(
        forecast_error_trend=trend,
        last_update_success=True,
        entry=SimpleNamespace(entry_id="e1", title="t"),
    )
    return AlphaEmsSensor(coordinator, desc)


def _filled_trend():
    from datetime import timedelta

    from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
        ErrorTrend,
    )
    from custom_components.alpha_ems_manager.ems.forecast.score import ForecastScore

    trend = ErrorTrend()
    today = datetime.now(AMS).date()
    for i in range(1, 100):
        trend.record(
            "load",
            "load_champion",
            today - timedelta(days=i % 40),
            ForecastScore(1.0 + (i % 3), 2.0, 0.1, 0.1, 0.1, 0.8, 24),
        )
    trend.set_active("load", "load_champion")
    return trend


def test_trend_sensors_exist_for_load_pv_and_cop() -> None:
    from custom_components.alpha_ems_manager.sensor import (
        FORECAST_ERROR_TREND_SENSORS,
    )

    assert [d.key for d in FORECAST_ERROR_TREND_SENSORS] == [
        "forecast_error_trend_load",
        "forecast_error_trend_pv",
        "forecast_error_trend_cop",
    ]


@pytest.mark.parametrize(
    ("options", "cop"),
    [
        ({}, False),
        ({CONF_AIRCO_PLANNING_ENABLED: False}, False),
        ({CONF_AIRCO_PLANNING_ENABLED: "yes"}, False),
        ({CONF_AIRCO_PLANNING_ENABLED: True}, True),
    ],
)
def test_cop_trend_sensor_registers_only_with_airco_planning(options, cop) -> None:
    from custom_components.alpha_ems_manager.sensor import _trend_descriptions

    keys = [d.key for d in _trend_descriptions(options)]
    assert keys[:2] == ["forecast_error_trend_load", "forecast_error_trend_pv"]
    assert ("forecast_error_trend_cop" in keys) is cop


def test_trend_sensors_are_unknown_with_too_little_data() -> None:
    from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
        ErrorTrend,
    )

    for trend in (None, ErrorTrend()):
        for q in ("load", "pv", "cop"):
            sensor = _trend_sensor(q, trend)
            assert sensor.native_value is None
            attrs = sensor.extra_state_attributes
            assert attrs["forecasters"] == {}
    # data for load only: pv stays unknown
    assert _trend_sensor("pv", _filled_trend()).native_value is None


def test_trend_sensor_state_and_attributes_are_bounded() -> None:
    sensor = _trend_sensor("load", _filled_trend())
    assert sensor.native_value is not None and sensor.native_value > 0
    attrs = sensor.extra_state_attributes
    assert attrs["active_forecaster"] == "load_champion"
    entry = attrs["forecasters"]["load_champion"]
    assert set(entry) == {"24h", "7d", "30d", "weekly"}
    assert entry["7d"]["samples"] > 0
    assert 0 < len(entry["weekly"]) <= 12
    assert entry["7d"]["mae_kwh"] == sensor.native_value


def _explanation_sensor(language: str, found) -> AlphaEmsSensor:
    coordinator = SimpleNamespace(
        insight=None,
        decision_explanation=found,
        hass=SimpleNamespace(config=SimpleNamespace(language=language)),
        last_update_success=True,
        entry=SimpleNamespace(entry_id="e1", title="t"),
    )
    return AlphaEmsSensor(coordinator, NG["ng_decision_explanation"])


def _explanation(confirmed: bool):
    from custom_components.alpha_ems_manager.ems.insight.decision_text import (
        explain_decision,
    )
    from custom_components.alpha_ems_manager.ems.optimizer.result import StepPlan
    from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
        TariffAssessment,
    )

    step = StepPlan(0, 0.0, 2e-6, 0.0, 1.0, 0.0, 0.0, 0.0, 4.0, 0.0)
    return explain_decision(
        Action.DISCHARGE,
        step,
        TariffAssessment(confirmed, () if confirmed else ("energy_tax_unconfirmed",)),
        soc0_kwh=5.0,
        import_price=0.3,
        export_price=0.1,
        wear_eur_per_ac_kwh=0.0,
    )


@pytest.mark.parametrize(("language", "word"), [("nl", "voordeel"), ("en", "benefit")])
def test_decision_explanation_follows_the_ha_language(language, word) -> None:
    sensor = _explanation_sensor(language, _explanation(True))
    assert word in sensor.native_value and len(sensor.native_value) <= 255
    attrs = sensor.extra_state_attributes
    assert attrs["benefit_eur"] == 0.3 and attrs["estimate"] is True
    assert attrs["tariffs_confirmed"] is True and attrs["alternative"] == "hold"
    assert set(attrs) == {
        "action",
        "benefit_eur",
        "alternative",
        "estimate",
        "tariffs_confirmed",
        "reasons",
        "chosen_cost_eur",
        "alternative_cost_eur",
        "best_alternative",
        "best_alternative_benefit_eur",
        "best_alternative_cost_eur",
        "best_alternative_reason",
        "text_en",
        "text_nl",
        "text_full_en",
        "text_full_nl",
        "recovery_mode",
        "reserve_level",
        "level_source",
        "held_at_reserve",
        "purchase_value",
        "executed_action",
        "executed_reason",
        "planned_action",
        "plan_differs",
        "reserve_readback_pct",
        "write_floor_pct",
    }
    assert attrs["text_full_en"] == attrs["text_en"]
    assert attrs["text_full_nl"] == attrs["text_nl"]
    assert attrs["held_at_reserve"] is False
    assert attrs["recovery_mode"] is None
    assert attrs["reserve_level"] is None and attrs["level_source"] is None


def _runner_explanation(reserve, source):
    """Drive the runner's own ``_set_decision_explanation`` call site."""
    from custom_components.alpha_ems_manager import ems_runner
    from custom_components.alpha_ems_manager.ems.optimizer.result import StepPlan
    from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
        TariffAssessment,
    )

    battery = SimpleNamespace(wear_eur_per_dc_kwh=0.0, discharge_segments=lambda _h: [])
    problem = SimpleNamespace(
        battery=battery,
        step_h=0.25,
        soc0_kwh=5.0,
        import_price=[0.3],
        export_price=[0.1],
    )
    step = StepPlan(0, 0.0, 2e-6, 0.0, 1.0, 0.0, 0.0, 0.0, 4.0, 0.0)
    coordinator = SimpleNamespace(
        insight=SimpleNamespace(next_action=Action.DISCHARGE),
        emergency_reserve=reserve,
        decision_explanation=None,
    )
    runner = SimpleNamespace(
        tariff_assessment=TariffAssessment(True),
        _emergency=SimpleNamespace(reserve_source=source),
        _track_floor_minutes=lambda *_a, **_k: None,
    )
    ems_runner.ShadowRunner._set_decision_explanation(
        runner,
        coordinator,
        SimpleNamespace(problem=problem),
        SimpleNamespace(plan=SimpleNamespace(steps=[step], simultaneous_steps=())),
    )
    return coordinator.decision_explanation


def _explained_action(step_args, insight_action, recovery=None):
    """The action ``_set_decision_explanation`` publishes for a head step."""
    return _explained(step_args, insight_action, recovery).action


def _explained(
    step_args, insight_action, recovery=None, confirmed=True, held=None, targets=()
):
    """The explanation ``_set_decision_explanation`` publishes for a head step."""
    from custom_components.alpha_ems_manager import ems_runner
    from custom_components.alpha_ems_manager.ems.optimizer.result import StepPlan
    from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
        TariffAssessment,
    )

    battery = SimpleNamespace(wear_eur_per_dc_kwh=0.0, discharge_segments=lambda _h: [])
    problem = SimpleNamespace(
        battery=battery,
        step_h=0.25,
        soc0_kwh=5.0,
        import_price=[0.3],
        export_price=[0.1],
    )
    coordinator = SimpleNamespace(
        insight=SimpleNamespace(next_action=insight_action),
        emergency_reserve=None,
        decision_explanation=None,
        config=SimpleNamespace(allow_grid_charging=True),
        execution_targets=list(targets),
    )
    if held is not None:
        coordinator.battery_held_at_floor = lambda: held
    runner = SimpleNamespace(
        tariff_assessment=TariffAssessment(confirmed),
        _emergency=SimpleNamespace(reserve_source=None),
        _track_floor_minutes=lambda *_a, **_k: None,
        _hold_capture_planned_end=lambda *_a, **_k: None,
    )
    ems_runner.ShadowRunner._set_decision_explanation(
        runner,
        coordinator,
        SimpleNamespace(problem=problem),
        SimpleNamespace(
            plan=SimpleNamespace(steps=[StepPlan(*step_args)], simultaneous_steps=())
        ),
        recovery,
        datetime(2030, 1, 10, 0, 0, tzinfo=UTC),
    )
    return coordinator.decision_explanation


def test_decision_explanation_shows_self_consume_for_a_self_consume_head_row() -> None:
    # The raw step discharges without export: the plan row is self_consume.
    raw_discharge = (0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 4.0, 0.0)
    assert _explained_action(raw_discharge, Action.DISCHARGE) == "self_consume"


def test_decision_explanation_describes_self_consume_as_own_use() -> None:
    raw_discharge = (0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 4.0, 0.0)
    found = _explained(raw_discharge, Action.DISCHARGE)
    assert found.action == "self_consume"
    assert "discharging the battery for own consumption" in found.text_en
    assert "de batterij ontlaadt voor eigen verbruik" in found.text_nl
    assert "holding" not in found.text_en
    # No euro figure is claimed for it.
    assert found.benefit_eur is None and "€" not in found.text_en


def test_decision_explanation_self_consume_keeps_no_euro_when_unconfirmed() -> None:
    raw_discharge = (0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 4.0, 0.0)
    found = _explained(raw_discharge, Action.DISCHARGE, confirmed=False)
    assert "own consumption" in found.text_en
    assert "not confirmed" in found.text_en and found.benefit_eur is None


def test_decision_explanation_genuine_hold_keeps_the_hold_text() -> None:
    idle = (0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 4.0, 0.0)
    found = _explained(idle, Action.HOLD)
    assert "holding the battery" in found.text_en
    assert "own consumption" not in found.text_en


def test_decision_explanation_shows_discharge_for_an_export_head_row() -> None:
    export_step = (0, 0.0, 0.5, 0.0, 1.0, 0.0, 0.0, 0.0, 4.0, 0.0)
    assert _explained_action(export_step, Action.HOLD) == "discharge"


def test_decision_explanation_keeps_the_insight_action_with_a_recovery_step() -> None:
    from custom_components.alpha_ems_manager.ems.insight.recovery_label import (
        RecoveryStep,
    )

    # Grid charge of 1 kWh: the recovery label keeps the insight's charge.
    charge = (0, 1.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 4.0, 0.0)
    recovery = RecoveryStep(budget_kwh=2.0, remaining_kwh=1.0)
    assert _explained_action(charge, Action.CHARGE, recovery) == "charge"
    # Even where the translated row alone would read hold.
    raw_discharge = (0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 4.0, 0.0)
    assert _explained_action(raw_discharge, Action.CHARGE, recovery) == "charge"


@pytest.mark.parametrize(
    ("state", "level", "source", "expected"),
    [
        ("off", None, None, (None, None, None)),
        ("on_not_raised", "NORMAL", "fresh", ("normal", "normal", "fresh")),
        ("on_raised", "ELEVATED", "fresh", ("elevated_risk", "elevated", "fresh")),
        ("on_raised", "STORM", "last_good", ("elevated_risk", "storm", "last_good")),
        (
            "on_raised",
            "ANNOUNCED",
            "fallback",
            ("outage_imminent", "announced", "fallback"),
        ),
    ],
)
def test_decision_explanation_carries_mode_level_and_source(
    state, level, source, expected
) -> None:
    from custom_components.alpha_ems_manager.ems.emergency_reserve.types import (
        RiskLevel,
    )

    reserve = (
        None
        if level is None
        else SimpleNamespace(risk=SimpleNamespace(level=RiskLevel[level]))
    )
    found = _runner_explanation(reserve, source)
    attrs = _explanation_sensor("en", found).extra_state_attributes
    assert (
        attrs["recovery_mode"],
        attrs["reserve_level"],
        attrs["level_source"],
    ) == expected


def test_decision_explanation_unconfirmed_and_unknown() -> None:
    attrs = _explanation_sensor("en", _explanation(False)).extra_state_attributes
    assert attrs["benefit_eur"] is None and attrs["tariffs_confirmed"] is False
    assert _explanation_sensor("en", None).native_value is None
    assert (
        _explanation_sensor("en", None).extra_state_attributes["unavailable_reason"]
        == "no_plan_yet"
    )


def test_cycles_from_configured_capacity_without_plan() -> None:
    snap = _wear_snapshot(20.0)
    sensor = _sensor("ng_equivalent_cycles_today", snap, None)
    sensor.coordinator.config = SimpleNamespace(battery_capacity_kwh=5.0)
    assert sensor.native_value == 2.0
    assert sensor.extra_state_attributes == {
        "nominal_capacity_kwh": 5.0,
        "unavailable_reason": None,
        "unavailable_reason_text": None,
    }
    sensor.coordinator.config = SimpleNamespace(battery_capacity_kwh=None)
    assert sensor.native_value is None


def test_decision_sensor_exposes_the_recovery_params() -> None:
    reason = Explanation(
        Action.CHARGE,
        "reserve_recovery_buy",
        (("shortfall_kwh", 3.0), ("budget_kwh", 2.0), ("floor_kwh", 4.0)),
        (),
    )
    snap = _snapshot(next_action_reason=reason)
    sensor = _sensor("ng_decision_reason", snap)
    assert sensor.native_value == "reserve_recovery_buy"
    attrs = sensor.extra_state_attributes
    assert (attrs["shortfall_kwh"], attrs["budget_kwh"], attrs["floor_kwh"]) == (
        3.0,
        2.0,
        4.0,
    )


def _held_sensor(key: str, held, reason_key: str = "discharge_high_price"):
    reason = Explanation(
        Action.DISCHARGE, reason_key, (("price", 0.3),), ("soc_floor",)
    )
    sensor = _sensor(key, _snapshot(next_action_reason=reason))
    sensor.coordinator.battery_held_at_floor = lambda: held
    return sensor


def test_discharge_reason_is_held_at_reserve_while_held() -> None:
    sensor = _held_sensor("ng_decision_reason", True)
    assert sensor.native_value == "held_at_reserve"
    assert "held_at_reserve" in REASON_KEYS
    attrs = sensor.extra_state_attributes
    assert attrs["original_reason"] == "discharge_high_price"
    assert attrs["binding"] == ["soc_floor"]
    assert attrs["price"] == 0.3


def test_flat_price_discharge_reason_is_held_at_reserve_while_held() -> None:
    sensor = _held_sensor("ng_decision_reason", True, "self_consume_flat_price")
    assert sensor.native_value == "held_at_reserve"
    assert sensor.extra_state_attributes["original_reason"] == "self_consume_flat_price"
    sensor = _held_sensor("ng_decision_reason", False, "self_consume_flat_price")
    assert sensor.native_value == "self_consume_flat_price"


@pytest.mark.parametrize("held", [False, None])
def test_discharge_reason_unchanged_when_not_held(held) -> None:
    sensor = _held_sensor("ng_decision_reason", held)
    assert sensor.native_value == "discharge_high_price"
    assert "original_reason" not in sensor.extra_state_attributes


def test_other_reasons_unchanged_while_held() -> None:
    sensor = _held_sensor("ng_decision_reason", True, "hold_no_spread")
    assert sensor.native_value == "hold_no_spread"
    assert "original_reason" not in sensor.extra_state_attributes


def test_held_at_reserve_has_en_and_nl_state_texts() -> None:
    import json
    from pathlib import Path

    root = Path(__file__).parents[1] / "custom_components/alpha_ems_manager"
    for lang in ("en", "nl"):
        data = json.loads((root / f"translations/{lang}.json").read_text())
        state = data["entity"]["sensor"]["ng_decision_reason"]["state"]
        assert state["held_at_reserve"]


def test_cycles_and_throughput_follow_the_accumulator_net_return() -> None:
    """The snapshot filled from the accumulator drives the throughput sensors."""
    now = datetime(2027, 1, 5, 12, 0, tzinfo=ZoneInfo("UTC"))
    acc = NetReturnAccumulator()
    flows = SimpleNamespace(
        house_load_w=1000.0,
        pv_w=0.0,
        grid_import_w=0.0,
        grid_export_w=0.0,
        battery_charge_w=0.0,
        battery_discharge_w=1000.0,
    )
    acc.add(now - timedelta(minutes=15), flows, 5.0, (0.3, 0.1), AMS, 0.0)
    acc.add(now, flows, 5.0, (0.3, 0.1), AMS, 0.0)
    snap = _snapshot(**acc.snapshot_fields())
    assert snap.net_today.throughput_dc_kwh == pytest.approx(0.25)
    assert snap.net_today.import_saving_eur == pytest.approx(0.25 * 0.3)


def test_battery_throughput_shows_estimated_quarters_only_when_positive() -> None:
    plan = _plan(5.0)
    snap = _snapshot(net_today=NetReturn(1.0, 2.0, -0.5, 0.25, 2.75, 20.0, 3))
    attrs = _battery_throughput(snap, plan).extra_state_attributes
    assert attrs["estimated_quarters"] == 3
    for estimated in (None, 0):
        snap = _snapshot(
            net_today=NetReturn(1.0, 2.0, -0.5, 0.25, 2.75, 20.0, estimated)
        )
        attrs = _battery_throughput(snap, plan).extra_state_attributes
        assert "estimated_quarters" not in attrs


# --- held at the emergency reserve (#2988) ---------------------------------

_RAW_DISCHARGE = (0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 4.0, 0.0)
_CHARGE_ROW = (0, 1.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 4.0, 0.0)
_LP_TARGET = {
    "plan_source": "lp",
    "intent": "grid_charge",
    "window_start": "2030-01-10T03:00:00+00:00",
}


def _soc_coordinator(soc, floor):
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    fake = SimpleNamespace(
        _read_soc_percent=lambda: soc,
        _floor_hold_percent=lambda: floor,
        _floor_hold_margin_percent=lambda: 2.0,
    )
    return AlphaEmsCoordinator.battery_held_at_floor(fake)


@pytest.mark.parametrize(
    ("soc", "floor", "expected"),
    [
        (30.2, 30, True),
        (32.0, 30, True),
        (32.1, 30, False),
        (None, 30, False),
        (30.2, None, False),
        (60.0, 30, False),
    ],
)
def test_battery_held_at_floor_follows_the_published_threshold(
    soc, floor, expected
) -> None:
    assert _soc_coordinator(soc, floor) is expected


@pytest.mark.parametrize("insight", [Action.DISCHARGE, Action.HOLD])
def test_held_discharge_row_is_explained_as_held_at_the_reserve(insight) -> None:
    found = _explained(_RAW_DISCHARGE, insight, held=True)
    assert found.action == "hold" and found.held_at_reserve is True
    assert found.alternative == "hold" and found.benefit_eur is None
    for text in (found.text_en, found.text_nl):
        assert len(text) <= 255 and "ontlaadt" not in text
    assert "discharg" not in found.text_en
    assert "emergency reserve" in found.text_en
    assert "Next planned" not in found.text_en


def test_held_explanation_names_the_next_executable_moment() -> None:
    found = _explained(
        _RAW_DISCHARGE, Action.DISCHARGE, held=True, targets=[_LP_TARGET]
    )
    assert "Next planned battery action: 2030-01-" in found.text_en
    assert "Volgende geplande batterijactie" in found.text_nl
    past = {**_LP_TARGET, "window_start": "2030-01-09T03:00:00+00:00"}
    found = _explained(_RAW_DISCHARGE, Action.DISCHARGE, held=True, targets=[past])
    assert "Next planned" not in found.text_en


def test_held_charge_row_keeps_its_explanation() -> None:
    held = _explained(_CHARGE_ROW, Action.CHARGE, held=True)
    free = _explained(_CHARGE_ROW, Action.CHARGE, held=False)
    assert held == free and held.held_at_reserve is False


def test_not_held_discharge_keeps_the_self_consume_text() -> None:
    found = _explained(_RAW_DISCHARGE, Action.DISCHARGE, held=False)
    assert found.action == "self_consume" and found.held_at_reserve is False
    assert "own consumption" in found.text_en


def _next_action_coordinator(triple, *, held, targets=()):
    from tests.test_battery_plan_lp_parity import ANCHOR, _coordinator, _view

    view = _view(triple)
    coordinator = _coordinator(view)
    coordinator.display_plan_view = lambda: view
    coordinator.battery_held_at_floor = lambda: held
    coordinator.execution_targets = list(targets)
    coordinator.hold_execution_record = None
    coordinator.ems_live = SimpleNamespace(own_mode_active=False, reason=None)
    return coordinator, ANCHOR


@pytest.fixture
def _frozen_now(monkeypatch):
    from custom_components.alpha_ems_manager import sensor as sensor_module
    from tests.test_battery_plan_lp_parity import ANCHOR

    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: ANCHOR)


@pytest.mark.parametrize("triple", [(0, 0.8, 0), (0, 0.8, 0.5)])
@pytest.mark.usefixtures("_frozen_now")
def test_next_action_is_hold_while_held(triple) -> None:
    from custom_components.alpha_ems_manager import sensor as sensor_module

    coordinator, _ = _next_action_coordinator(triple, held=True)
    assert sensor_module._ng_next_action_value(coordinator) == "hold"
    attrs = sensor_module._ng_next_action_attributes(coordinator)
    assert attrs == {
        "planned_battery_kw": None,
        "held_at_reserve": True,
        "recovery": False,
        "recovery_reason": None,
        "readback_age_s": None,
    }


@pytest.mark.usefixtures("_frozen_now")
def test_next_action_charge_is_unchanged_while_held() -> None:
    from custom_components.alpha_ems_manager import sensor as sensor_module

    coordinator, _ = _next_action_coordinator((1, 0, 0), held=True)
    assert sensor_module._ng_next_action_value(coordinator) == "charge"
    assert (
        sensor_module._ng_next_action_attributes(coordinator)["held_at_reserve"]
        is True  # one verdict with next_planned_action (#4782)
    )


@pytest.mark.usefixtures("_frozen_now")
def test_next_action_not_held_keeps_the_self_consume_power() -> None:
    from custom_components.alpha_ems_manager import sensor as sensor_module

    coordinator, _ = _next_action_coordinator((0, 0.8, 0), held=False)
    assert sensor_module._ng_next_action_value(coordinator) == "self_consume"
    attrs = sensor_module._ng_next_action_attributes(coordinator)
    assert attrs["held_at_reserve"] is False
    assert attrs["planned_battery_kw"] is not None


def test_next_action_attributes_without_a_plan_view() -> None:
    from custom_components.alpha_ems_manager import sensor as sensor_module

    assert sensor_module._ng_next_action_attributes(SimpleNamespace()) == {
        "planned_battery_kw": None,
        "held_at_reserve": False,
        "recovery": False,
        "recovery_reason": None,
        "readback_age_s": None,
    }


@pytest.mark.usefixtures("_frozen_now")
def test_next_planned_action_skips_self_consume_while_held() -> None:
    from custom_components.alpha_ems_manager import sensor as sensor_module

    target = {
        **_LP_TARGET,
        "window_end": "2030-01-10T04:00:00+00:00",
        "battery_target_kwh": 3.0,
    }
    for held, state in ((False, "discharge"), (True, "idle")):
        coordinator, _ = _next_action_coordinator((0, 0.8, 0), held=held)
        assert sensor_module._next_planned_action_value(coordinator) == state
        attrs = sensor_module._next_planned_action_attributes(coordinator)
        assert attrs["held_at_reserve"] is held
    coordinator, _ = _next_action_coordinator((0, 0.8, 0), held=True, targets=[target])
    assert sensor_module._next_planned_action_value(coordinator) == "charge"


def test_net_return_sensors_name_the_baseline_and_call_stored_value_theoretical() -> (
    None
):
    snap = _snapshot(net_today_eur=-0.5, soc_revaluation_today_eur=0.669)
    for key in ("ng_net_return_today", "ng_net_return_month"):
        sensor = _sensor(key, snap)
        attrs = sensor.extra_state_attributes
        assert attrs["baseline"] == "house_without_battery"
        assert attrs["basis_note"] == NG_BASIS_NOTE
        assert "theoretical" in attrs["basis_note"]
        assert "not a cash balance" in attrs["basis_note"]
    today = _sensor("ng_net_return_today", snap)
    assert today.native_value == -0.5
    attrs = today.extra_state_attributes
    assert attrs["cash_result_eur"] == -0.5
    assert attrs["soc_revaluation_eur"] == 0.669
    assert attrs["net_incl_stored_value_eur"] == pytest.approx(0.169)
    assert "soc_adjust_eur" in attrs


def test_net_return_basis_note_is_a_plain_string_not_a_translation_key() -> None:
    import json
    from pathlib import Path

    root = Path(__file__).parents[1] / "custom_components" / "alpha_ems_manager"
    for name in ("strings.json", "translations/en.json"):
        path = root / name
        if path.exists():
            assert "basis_note" not in path.read_text(encoding="utf-8")
    assert isinstance(NG_BASIS_NOTE, str) and NG_BASIS_NOTE
    assert json.dumps(NG_BASIS_NOTE)


# --- planned_kwh is the planned energy, never the target room (#4333) -------


def _charge_stretch_view(pv_used):
    """Real StepPlan rows: three charge quarters that end below a full battery."""
    from custom_components.alpha_ems_manager.ems.optimizer.result import (
        PlanResult,
        StepPlan,
    )
    from custom_components.alpha_ems_manager.ems_plan_view import LpPlanView
    from tests.test_battery_plan_lp_parity import ANCHOR

    soc = (5.0, 9.0, 13.0, 13.0)
    steps = tuple(
        StepPlan(
            step=i,
            import_kwh=4.5 if i < 3 else 0.0,
            export_kwh=0.0,
            charge_ac_kwh=4.5 if i < 3 else 0.0,
            discharge_ac_kwh=0.0,
            pv_used_kwh=pv_used if i < 3 else 0.0,
            curtailed_kwh=0.0,
            spill_kwh=0.0,
            soc_kwh=soc[i],
            stored_energy_value_eur_kwh=0.0,
        )
        for i in range(4)
    )
    return LpPlanView(
        anchor=ANCHOR,
        step_h=0.25,
        plan=PlanResult(
            status="optimal",
            objective_eur=0.0,
            breakdown=None,
            steps=steps,
            simultaneous_steps=(),
            end_soc_kwh=13.0,
            curtailed_kwh=0.0,
            forced_spill_kwh=0.0,
        ),
        load_kwh=[0.0] * 4,
        pv_kwh=[0.0] * 4,
        import_price=[0.2] * 4,
        export_price=[0.05] * 4,
        soc0_kwh=1.0,
    )


@pytest.mark.usefixtures("_frozen_now")
def test_next_planned_action_charge_shows_planned_energy_not_target_room() -> None:
    from custom_components.alpha_ems_manager import sensor as sensor_module
    from custom_components.alpha_ems_manager.ems_plan_view import lp_series_rows

    view = _charge_stretch_view(1.0)
    rows = lp_series_rows(view, None, True)
    planned_ac = sum(r["battery_kw"] * 0.25 for r in rows if r["battery_kw"] > 0)
    assert planned_ac == pytest.approx(13.5)
    coordinator, _ = _next_action_coordinator((1, 0, 0), held=False)
    coordinator.display_plan_view = coordinator.lp_plan_view = lambda: view
    coordinator.execution_targets = [
        {
            **_LP_TARGET,
            "window_start": "2030-01-10T00:00:00+00:00",
            "window_end": "2030-01-10T01:00:00+00:00",
            "battery_target_kwh": 21.8,  # room to full, not the plan
        }
    ]
    attrs = sensor_module._next_planned_action_attributes(coordinator)
    assert sensor_module._next_planned_action_value(coordinator) == "charge"
    # Grid basis: 3 quarters of (4.5 charge - 1.0 PV).
    assert attrs["planned_kwh"] == pytest.approx(10.5)
    assert attrs["battery_kwh_dc"] == pytest.approx(12.0)
    assert attrs["expected_value_eur"] == pytest.approx(-0.2 * 10.5, abs=0.01)
    assert attrs["net_value_eur"] == pytest.approx(-0.2 * 10.5, abs=0.01)
    assert "target room" in attrs["energy_basis"]


@pytest.mark.usefixtures("_frozen_now")
def test_next_planned_action_charge_without_energy_is_none_with_a_reason() -> None:
    from custom_components.alpha_ems_manager import sensor as sensor_module

    view = _charge_stretch_view(1.0)
    coordinator, _ = _next_action_coordinator((1, 0, 0), held=False)
    coordinator.display_plan_view = coordinator.lp_plan_view = lambda: view
    coordinator.execution_targets = [
        {
            **_LP_TARGET,
            "window_start": "2030-01-10T00:45:00+00:00",  # the hold quarter
            "window_end": "2030-01-10T01:00:00+00:00",
            "battery_target_kwh": 21.8,
        }
    ]
    attrs = sensor_module._next_planned_action_attributes(coordinator)
    assert attrs["planned_kwh"] is None
    assert attrs["planned_kwh_reason"] == "no_planned_energy_in_window"
    assert attrs["expected_value_eur"] == 0.0


_LIVE_CAP, _LIVE_ETA, _LIVE_AC = 22.8, 0.94, 12.395
_LIVE_SOC0_FRACTION = 0.404
# Room to 100 % in AC kWh: (1 - start fraction) * capacity / eta.
_LIVE_ROOM_KWH = (1 - _LIVE_SOC0_FRACTION) * _LIVE_CAP / _LIVE_ETA


def _live_shape_view():
    """Real StepPlan rows: 12.395 kWh AC from 40.4 % to 91.65 % of 22.8 kWh.

    The target room to 100 % is (1 - 0.404) * 22.8 / eta kWh AC (see
    ``_LIVE_ROOM_KWH``).
    """
    from custom_components.alpha_ems_manager.ems.optimizer.result import (
        PlanResult,
        StepPlan,
    )
    from custom_components.alpha_ems_manager.ems_plan_view import LpPlanView
    from tests.test_battery_plan_lp_parity import ANCHOR

    cap, eta, ac = _LIVE_CAP, _LIVE_ETA, _LIVE_AC
    soc0 = _LIVE_SOC0_FRACTION * cap
    per_q = ac / 4
    soc, steps = soc0, []
    for i in range(8):
        charging = 1 <= i <= 4
        if charging:
            soc += per_q * eta
        steps.append(
            StepPlan(
                step=i,
                import_kwh=per_q if charging else 0.0,
                export_kwh=0.0,
                charge_ac_kwh=per_q if charging else 0.0,
                discharge_ac_kwh=0.0,
                pv_used_kwh=0.0,
                curtailed_kwh=0.0,
                spill_kwh=0.0,
                soc_kwh=soc,
                stored_energy_value_eur_kwh=0.0,
            )
        )
    view = LpPlanView(
        anchor=ANCHOR,
        step_h=0.25,
        plan=PlanResult(
            status="optimal",
            objective_eur=0.0,
            breakdown=None,
            steps=tuple(steps),
            simultaneous_steps=(),
            end_soc_kwh=soc,
            curtailed_kwh=0.0,
            forced_spill_kwh=0.0,
        ),
        load_kwh=[0.0] * 8,
        pv_kwh=[0.0] * 8,
        import_price=[0.157] * 8,
        export_price=[0.05] * 8,
        soc0_kwh=soc0,
    )
    return view, cap, eta, soc0


def _live_shape_attrs(view, window):
    from datetime import UTC, datetime, timedelta

    from custom_components.alpha_ems_manager import sensor as sensor_module

    coordinator, _ = _next_action_coordinator((1, 0, 0), held=False)
    coordinator.display_plan_view = coordinator.lp_plan_view = lambda: view
    first, last = window
    base = datetime(2030, 1, 10, tzinfo=UTC)
    coordinator.execution_targets = [
        {
            **_LP_TARGET,
            "window_start": (base + timedelta(minutes=15 * first)).isoformat(),
            "window_end": (base + timedelta(minutes=15 * last)).isoformat(),
            "battery_target_kwh": _LIVE_ROOM_KWH,
        }
    ]
    return sensor_module._next_planned_action_attributes(coordinator)


@pytest.mark.usefixtures("_frozen_now")
def test_live_shape_planned_kwh_is_the_lp_energy_not_the_room_to_full() -> None:
    from custom_components.alpha_ems_manager.ems_plan_view import lp_series_rows

    view, cap, eta, soc0 = _live_shape_view()
    rows = lp_series_rows(view, None, True)
    charged = sum(r["battery_kw"] * 0.25 for r in rows if r["battery_kw"] > 0)
    end_pct = 100 * view.plan.steps[4].soc_kwh / cap
    room = (cap - soc0) / eta
    expected_end_pct = 100 * (soc0 + _LIVE_AC * eta) / cap
    assert (round(charged, 3), round(end_pct, 2), round(room, 2)) == (
        round(_LIVE_AC, 3),
        round(expected_end_pct, 2),
        round(_LIVE_ROOM_KWH, 2),
    )
    attrs = _live_shape_attrs(view, (1, 5))
    assert attrs["planned_kwh"] == pytest.approx(_LIVE_AC, abs=0.01)
    assert attrs["expected_value_eur"] == pytest.approx(-0.157 * _LIVE_AC, abs=1e-3)


@pytest.mark.usefixtures("_frozen_now")
def test_live_shape_window_off_the_charge_rows_is_not_the_room_to_full() -> None:
    """A window that misses the plan's charge rows used to show 14.41."""
    view, *_ = _live_shape_view()
    attrs = _live_shape_attrs(view, (6, 7))
    assert attrs["planned_kwh"] is None
    assert attrs["planned_kwh_reason"] == "no_planned_energy_in_window"


def _long_stored_explanation():
    from dataclasses import replace

    long = " ".join(f"Stored sentence {i} is here." for i in range(20))
    return replace(
        _explanation(True),
        text_en=long[:250].rsplit(".", 1)[0] + ".",
        text_nl=long[:250].rsplit(".", 1)[0] + ".",
        text_full_en=long,
        text_full_nl=long,
    )


def test_sensor_overrides_keep_short_and_full_text_in_sync(monkeypatch) -> None:
    """#4586 AC-4: every override replaces the stored full text as well."""
    from custom_components.alpha_ems_manager import sensor as sensor_module

    stored = _long_stored_explanation()
    coord = SimpleNamespace(decision_explanation=stored)
    monkeypatch.setattr(sensor_module, "_lp_not_steering", lambda _c: False)

    monkeypatch.setattr(sensor_module, "_hold_not_executed_now", lambda _c: object())
    held = sensor_module._decision_explanation(coord)
    assert held.text_en == held.text_full_en != stored.text_full_en
    assert held.text_nl == held.text_full_nl != stored.text_full_nl

    monkeypatch.setattr(sensor_module, "_hold_not_executed_now", lambda _c: None)
    monkeypatch.setattr(
        sensor_module,
        "_refused_charge_decision",
        lambda _c: (None, "precautionary_buy_blocked"),
    )
    refused = sensor_module._decision_explanation(coord)
    assert refused.text_en == refused.text_full_en != stored.text_full_en
    assert refused.text_nl == refused.text_full_nl != stored.text_full_nl

    monkeypatch.setattr(sensor_module, "_refused_charge_decision", lambda _c: None)
    monkeypatch.setattr(sensor_module, "_lp_not_steering", lambda _c: True)
    monkeypatch.setattr(sensor_module, "_reserve_held", lambda _c: False)
    native = sensor_module._decision_explanation(coord)
    assert native.action == "native"
    assert native.text_en == native.text_full_en != stored.text_full_en


def test_sensor_exposes_the_full_text_and_state_follows_language() -> None:
    stored = _long_stored_explanation()
    for language in ("nl", "en"):
        sensor = _explanation_sensor(language, stored)
        attrs = sensor.extra_state_attributes
        assert sensor.native_value == attrs[f"text_{language}"]
        assert attrs["text_full_en"] == stored.text_full_en
        assert attrs["text_full_nl"] == stored.text_full_nl
        assert len(sensor.native_value) <= 255
