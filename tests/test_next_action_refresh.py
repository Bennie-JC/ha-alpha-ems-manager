"""The next_action entity follows a hold record change at once (#2958)."""

from __future__ import annotations

import sys
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.const import ACTION_HOLD
from custom_components.alpha_ems_manager.ems_runner import SOURCE_LP

ENTITY = "sensor.alpha_ems_next_action"

_PRECONDITIONS = {
    "control_mode_active": True,
    "readback_fresh": True,
    "inverter_cutoff_known": True,
    "run_in_progress": False,
    "dispatch_foreign": False,
    "floor_percent": 15,
}


def _drive(coordinator, monkeypatch, *, floor_hold: bool):
    """Wire a hold LP row for the current quarter onto the real coordinator."""
    now = dt_util.utcnow().replace(second=0, microsecond=0)
    start = now - timedelta(minutes=now.minute % 15)
    view = MagicMock(anchor=start, step_h=0.25, plan=SimpleNamespace(steps=[1]))
    # Only the next_action code path sees the synthetic view; the other entities
    # keep the coordinator's real (empty) plan view.
    real_view = coordinator.lp_plan_view

    def scoped_view():
        caller = sys._getframe(1).f_code.co_name
        if caller in ("_ng_next_action_value", "_modelled_current_action"):
            return view
        return real_view()

    monkeypatch.setattr(coordinator, "lp_plan_view", scoped_view)
    monkeypatch.setattr(
        sensor_module, "_lp_current_row", lambda *_: SimpleNamespace(action="hold")
    )
    monkeypatch.setattr(sensor_module, "_lp_current_index", lambda _v: 0)
    live = coordinator.ems_live
    for name, value in (
        ("source", SOURCE_LP),
        ("current_row_action", ACTION_HOLD),
        ("current_row_start", start),
        ("own_mode_active", False),
    ):
        monkeypatch.setattr(live, name, value, raising=False)
    monkeypatch.setattr(
        coordinator,
        "_hold_preconditions",
        MagicMock(return_value={**_PRECONDITIONS, "readback_fresh": floor_hold}),
    )
    coordinator._floor_hold = None
    return now


async def test_next_action_follows_a_changed_and_a_cleared_record(
    hass: HomeAssistant, setup_integration: MockConfigEntry, monkeypatch
) -> None:
    coordinator = setup_integration.runtime_data
    monkeypatch.setattr(sensor_module, "_lp_not_steering", lambda _c: False)
    now = _drive(coordinator, monkeypatch, floor_hold=False)
    coordinator._hold_execution_record = None

    # Tick 1: the hold is modelled as self_consume; no second refresh happens.
    coordinator._refresh_explicit_hold_row(now, None)
    await hass.async_block_till_done()
    assert coordinator.hold_execution_record.decision == "model_self_consume"
    assert hass.states.get(ENTITY).state == "self_consume"

    # Tick 2: even with every precondition met the hold is never written
    # (D-0387), so the decision and the shown action stay the same.
    coordinator._hold_preconditions.return_value = {
        **_PRECONDITIONS,
        "readback_fresh": True,
    }
    coordinator._hold_preconditions.return_value.update(
        control_mode_active=True, inverter_cutoff_known=True
    )
    coordinator._refresh_explicit_hold_row(now, None)
    await hass.async_block_till_done()
    assert coordinator.hold_execution_record.decision == "model_self_consume"
    assert hass.states.get(ENTITY).state == "self_consume"

    # Tick 3: the row stops being a hold, the record clears to None.
    monkeypatch.setattr(coordinator.ems_live, "current_row_action", "self_consume")
    coordinator._refresh_explicit_hold_row(now, None)
    await hass.async_block_till_done()
    assert coordinator.hold_execution_record is None
    assert hass.states.get(ENTITY).state != "self_consume"
