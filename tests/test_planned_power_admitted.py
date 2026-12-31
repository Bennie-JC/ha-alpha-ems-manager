"""``battery_planned_power`` shows the admitted power next to the LP power."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.const import (
    EXECUTION_INTENT_GRID_CHARGE,
    EXECUTION_INTENT_NET_EXPORT,
)
from custom_components.alpha_ems_manager.ems.execution.decision import QuarterDecision
from custom_components.alpha_ems_manager.execution import AdmittedPlan, QuarterRow

T0 = datetime(2027, 1, 5, 2, 0, tzinfo=UTC)
QUARTER = timedelta(minutes=15)


def _row(start=T0, battery_kwh=0.5, not_executable=None, end=None):
    return QuarterRow(
        start=start,
        end=start + QUARTER if end is None else end,
        battery_kwh=battery_kwh,
        grid_authorised_kwh=0.0,
        grid_export_target_kwh=0.0,
        grid_export_caused_kwh=0.0,
        desired_grid_kw=0.0,
        not_executable=not_executable,
    )


def _admitted(*rows, intent=EXECUTION_INTENT_GRID_CHARGE):
    """Return the published form of a real admitted plan."""
    return AdmittedPlan(
        plan_id="p",
        revision=1,
        run_id="r",
        intent=intent,
        purpose="x",
        admitted_at=T0,
        rows=rows,
    ).as_dict()


def _coordinator(admitted):
    decision = QuarterDecision(T0, "charge", 4.0, "plan", None, 0.0, None)
    return SimpleNamespace(
        current_quarter_decision=lambda: decision,
        data={"control": {"execution": {"admitted_plan": admitted}}},
    )


@pytest.fixture(autouse=True)
def _stubs(monkeypatch):
    monkeypatch.setattr(sensor_module, "_plan_meta", lambda _c: {})
    monkeypatch.setattr(sensor_module, "_display_only_meta", lambda _c: {})
    monkeypatch.setattr(sensor_module, "_self_consume_power_kw", lambda _c: None)


def _sensor():
    return next(d for d in sensor_module.SENSORS if d.key == "battery_planned_power")


def _admitted_power(coordinator):
    return _sensor().attributes_fn(coordinator)["admitted_power_kw"]


@pytest.mark.parametrize(
    ("intent", "expected"),
    [(EXECUTION_INTENT_GRID_CHARGE, 2.0), (EXECUTION_INTENT_NET_EXPORT, -2.0)],
)
def test_signed_average_power_of_the_current_row(intent, expected):
    coord = _coordinator(_admitted(_row(), intent=intent))
    assert _admitted_power(coord) == expected


def test_duration_comes_from_the_row():
    coord = _coordinator(_admitted(_row(end=T0 + timedelta(minutes=30))))
    assert _admitted_power(coord) == 1.0


def test_the_same_instant_in_another_offset_matches():
    local = T0.astimezone(timezone(timedelta(hours=1)))
    assert _admitted_power(_coordinator(_admitted(_row(start=local)))) == 2.0


def test_an_export_row_without_energy_is_a_plain_zero():
    coord = _coordinator(
        _admitted(_row(battery_kwh=0.0), intent=EXECUTION_INTENT_NET_EXPORT)
    )
    assert str(_admitted_power(coord)) == "0.0"


@pytest.mark.parametrize(
    "admitted",
    [
        None,
        {},
        {**_admitted(_row()), "rows": []},
        _admitted(_row(), intent="self_consume"),
        _admitted(_row(start=T0 - QUARTER), _row(start=T0 + QUARTER)),
        _admitted(_row(not_executable="below_minimum_delivery")),
        _admitted(_row(end=T0)),
    ],
    ids=[
        "no-plan",
        "empty-plan",
        "no-rows",
        "unknown-intent",
        "other-quarters",
        "not-executable",
        "no-duration",
    ],
)
def test_no_admitted_power(admitted):
    assert _admitted_power(_coordinator(admitted)) is None


def test_the_row_of_this_quarter_is_picked_among_others():
    admitted = _admitted(
        _row(start=T0 - QUARTER, battery_kwh=1.0),
        _row(battery_kwh=0.25),
        _row(start=T0 + QUARTER, battery_kwh=1.0),
    )
    assert _admitted_power(_coordinator(admitted)) == 1.0


@pytest.mark.parametrize(
    "data",
    [None, {}, {"control": None}, {"control": {}}, {"control": {"execution": None}}],
)
def test_an_incomplete_report_gives_none(data):
    coord = _coordinator(None)
    coord.data = data
    assert _admitted_power(coord) is None


def test_a_coordinator_without_data_raises_nothing():
    coord = _coordinator(None)
    del coord.data
    assert _admitted_power(coord) is None


def test_state_and_other_attributes_do_not_follow_the_admitted_plan():
    with_plan = _coordinator(_admitted(_row()))
    without = _coordinator(None)
    power = _sensor()
    assert power.value_fn(with_plan) == power.value_fn(without) == 4.0
    shown = power.attributes_fn(with_plan)
    plain = power.attributes_fn(without)
    assert shown.pop("admitted_power_kw") == 2.0
    assert plain.pop("admitted_power_kw") is None
    # Admitted differs from the LP value: the source marker is set, nothing else.
    assert shown.pop("display_source") == "admitted_plan"
    assert "display_source" not in plain
    assert shown == plain
    assert shown["planned_power_kw"] == 4.0


def test_display_source_is_absent_when_admitted_equals_planned():
    coord = _coordinator(_admitted(_row(battery_kwh=1.0)))
    shown = _sensor().attributes_fn(coord)
    assert shown["admitted_power_kw"] == shown["planned_power_kw"] == 4.0
    assert "display_source" not in shown


def test_without_an_lp_decision_the_attribute_is_absent():
    coord = _coordinator(_admitted(_row()))
    coord.current_quarter_decision = lambda: None
    assert "admitted_power_kw" not in _sensor().attributes_fn(coord)
