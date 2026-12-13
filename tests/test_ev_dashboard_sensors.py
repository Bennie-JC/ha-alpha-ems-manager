"""EV dashboard sensors read the runner's plan view (#1007)."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.ems.ev.plan_view import build_view
from custom_components.alpha_ems_manager.ems_runner import ShadowRunner

START = datetime(2027, 1, 5, 22, 0, tzinfo=UTC)


def _coordinator(view):
    return SimpleNamespace(ems_shadow=SimpleNamespace(ev_view=view))


def test_sensors_follow_a_synthetic_plan():
    view = build_view([0.0, 8.0, 8.0], START, 0.25, 3, 0.9, 40.0, 0.4, "charging")
    coord = _coordinator(view)
    assert sensor_module._ev_charge_plan_value(coord) == datetime(
        2027, 1, 5, 22, 15, tzinfo=UTC
    )
    attrs = sensor_module._ev_charge_plan_attributes(coord)
    assert attrs["next_kwh"] == 4.0
    assert attrs["planned_total_kwh"] == 4.0
    assert sensor_module._ev_expected_soc_value(coord) == 49.0
    assert sensor_module._ev_decision_reason_value(coord) == "charging"


def test_sensors_are_unknown_without_a_view_or_without_soc():
    empty = _coordinator(None)
    assert sensor_module._ev_charge_plan_value(empty) is None
    assert sensor_module._ev_charge_plan_attributes(empty) == {}
    assert sensor_module._ev_expected_soc_value(empty) is None
    assert sensor_module._ev_decision_reason_value(empty) is None
    no_soc = _coordinator(build_view([8.0], START, 0.25, 1, 0.9, 40.0, None, "waiting"))
    assert sensor_module._ev_expected_soc_value(no_soc) is None
    assert sensor_module._ev_decision_reason_value(no_soc) == "waiting"


def test_runner_view_is_none_without_a_shadow():
    runner = ShadowRunner()
    assert runner.ev_view is None
    assert runner._ev_plan_view(SimpleNamespace(), START) is None
