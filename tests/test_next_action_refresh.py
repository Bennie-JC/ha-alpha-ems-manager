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

    # Tick 2: the hold is never written (D-0387), so the decision and the shown
    # action stay the same.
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


def _capped_stub(*, available=False, record=None):
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems_plan_view import LpPlanView

    anchor = datetime(2030, 1, 10, tzinfo=UTC)
    steps = tuple(SimpleNamespace(discharge_ac_kwh=0.5) for _ in range(8))
    view = LpPlanView(
        anchor=anchor,
        step_h=0.25,
        plan=SimpleNamespace(steps=steps),
        import_price=[0.3] * 8,
        export_price=[0.05] * 8,
        load_kwh=[0.5] * 8,
        pv_kwh=[0.0] * 8,
        soc0_kwh=5.0,
    )
    coord = SimpleNamespace(
        hold_execution_record=record,
        lp_plan_view=lambda: view,
        config=SimpleNamespace(allow_grid_charging=True),
        ems_live=SimpleNamespace(reason="r"),
        backup_reserve=SimpleNamespace(
            target_pct=86.0,
            readback_pct=15.0,
            _real=SimpleNamespace(last_level=15),
            financial_hold_available=available,
        ),
    )
    return coord, view


def test_capped_hold_next_action_does_not_flip_over_eight_quarters(monkeypatch):
    """AC-2/AC-4: a capped hold is self_consume in every quarter, record or not."""
    from datetime import UTC, datetime

    anchor = datetime(2030, 1, 10, tzinfo=UTC)
    coord, view = _capped_stub()
    monkeypatch.setattr(
        sensor_module,
        "plan_to_quarter_rows",
        lambda *_a, **_k: [SimpleNamespace(action="hold")] * 8,
    )
    monkeypatch.setattr(
        sensor_module,
        "_lp_current_row",
        lambda *_: SimpleNamespace(action="hold"),
    )
    seen = set()
    for k in range(8):
        monkeypatch.setattr(sensor_module, "_lp_current_index", lambda _v, k=k: k)
        # The record exists only in even quarters: the answer must not change.
        coord.hold_execution_record = (
            SimpleNamespace(
                decision="model_self_consume",
                quarter_start=(anchor + timedelta(minutes=15 * k)).isoformat(),
            )
            if k % 2 == 0
            else None
        )
        seen.add(sensor_module._modelled_current_action(coord))
        stretch = sensor_module._lp_next_self_consume(coord, view)
        assert stretch is not None
        seen.add("stretch")
    assert seen == {"self_consume", "stretch"}


def test_uncapped_hold_without_a_record_is_not_modelled(monkeypatch):
    """AC-3: with budget left the old behaviour stays."""
    coord, view = _capped_stub(available=True)
    monkeypatch.setattr(
        sensor_module,
        "_lp_current_row",
        lambda *_: SimpleNamespace(action="hold"),
    )
    monkeypatch.setattr(sensor_module, "_lp_current_index", lambda _v: 0)
    monkeypatch.setattr(
        sensor_module,
        "plan_to_quarter_rows",
        lambda *_a, **_k: [SimpleNamespace(action="hold")] * 8,
    )
    assert sensor_module._modelled_current_action(coord) is None
    assert sensor_module._lp_next_self_consume(coord, view) is None
