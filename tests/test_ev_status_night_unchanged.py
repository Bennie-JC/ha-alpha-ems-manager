"""Mode: shadow. The EV status sensors and attributes never touch the plan (#4997).

Presentation only: evaluating them leaves the solved night plan, the SoC rows
and the reserve floors exactly as they were.
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from tests.test_investment_plan_unchanged import _night_problem, _wear

_VIEW_FIELDS = {
    "total_kwh": None,
    "next_start": None,
    "next_kwh": None,
    "running_since": None,
    "expected_cost_eur": None,
    "expected_soc_percent": None,
}
_KEYS = (
    "ev_charge_plan",
    "ev_expected_cost",
    "ev_expected_soc_at_departure",
    "expected_ev_need",
    "expected_ev_today",
    "expected_ev_tomorrow",
    "ev_connection_status",
    "ng_destination_explanation",
)


def _coordinator(reason: str | None) -> SimpleNamespace:
    view = None if reason is None else SimpleNamespace(reason=reason, **_VIEW_FIELDS)
    return SimpleNamespace(
        entry=SimpleNamespace(
            entry_id="e1",
            title="t",
            data={},
            options={"ev_charger_entity": "switch.ev"},
        ),
        data=None,
        last_update_success=True,
        ems_shadow=SimpleNamespace(ev_view=view),
        store=SimpleNamespace(days={}),
    )


def _evaluate_all_ev_sensors(coordinator) -> None:
    descriptions = {
        d.key: d
        for d in (
            *sensor_module.EV_PLAN_SENSORS,
            *sensor_module.EXPECTATION_EV_DAY_SENSORS,
            sensor_module.EXPECTATION_EV_SENSOR,
            sensor_module.EV_CONNECTION_STATUS_SENSOR,
            sensor_module.DESTINATION_SENSOR,
        )
    }
    for key in _KEYS:
        descriptions[key].value_fn(coordinator)
        descriptions[key].attributes_fn(coordinator)


@pytest.mark.parametrize("reason", ["not_connected", "input_problem", "planned", None])
def test_night_plan_identical_before_and_after_the_sensors_run(
    reason, monkeypatch
) -> None:
    monkeypatch.setattr(
        sensor_module, "_expectation_day_or_forecast", lambda c, o: None
    )
    wear = _wear({}).eur_per_dc_kwh
    before = build_and_solve(_night_problem(wear))
    _evaluate_all_ev_sensors(_coordinator(reason))
    after = build_and_solve(_night_problem(wear))
    assert float(before.charge_ac_kwh.sum()) > 0.0  # the fixture really charges
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh


def test_the_sensors_really_changed_state_in_the_compared_run() -> None:
    """Counter-proof: the evaluated sensors do report the new status."""
    coordinator = _coordinator("not_connected")
    assert sensor_module.EV_CONNECTION_STATUS_SENSOR.value_fn(coordinator) == (
        "not_connected"
    )
    attrs = sensor_module.EV_PLAN_SENSORS[0].attributes_fn(coordinator)
    assert attrs["status"] == "not_connected"
