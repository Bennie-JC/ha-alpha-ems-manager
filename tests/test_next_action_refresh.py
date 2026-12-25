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
    # soc_kwh: the stretch value reads the DC energy per step (#3996).
    steps = tuple(
        SimpleNamespace(discharge_ac_kwh=0.5, soc_kwh=5.0 - 0.5 * (i + 1))
        for i in range(8)
    )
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


def _held_view(discharges):
    """Real plan rows: step 0 is the held quarter, ``discharges`` the later ones."""
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems.optimizer.result import (
        PlanResult,
        StepPlan,
    )
    from custom_components.alpha_ems_manager.ems_plan_view import LpPlanView

    steps = tuple(
        StepPlan(
            step=i,
            import_kwh=0.0,
            export_kwh=0.0,
            charge_ac_kwh=0.0,
            discharge_ac_kwh=d,
            pv_used_kwh=0.0,
            curtailed_kwh=0.0,
            spill_kwh=0.0,
            soc_kwh=1.0,
            stored_energy_value_eur_kwh=0.0,
        )
        for i, d in enumerate(discharges)
    )
    plan = PlanResult(
        status="optimal",
        objective_eur=0.0,
        breakdown=None,
        steps=steps,
        end_soc_kwh=1.0,
        curtailed_kwh=0.0,
        forced_spill_kwh=0.0,
    )
    n = len(steps)
    view = LpPlanView(
        anchor=datetime(2030, 1, 10, tzinfo=UTC),
        step_h=0.25,
        plan=plan,
        import_price=[0.3] * n,
        export_price=[0.05] * n,
        load_kwh=[0.5] * n,
        pv_kwh=[0.0] * n,
        soc0_kwh=1.0,
    )
    coord = SimpleNamespace(
        hold_execution_record=None,
        lp_plan_view=lambda: view,
        config=SimpleNamespace(allow_grid_charging=True),
        ems_live=SimpleNamespace(reason="r"),
        backup_reserve=SimpleNamespace(
            target_pct=15.0,
            readback_pct=15.0,
            _real=SimpleNamespace(last_level=15),
            financial_hold_available=True,
        ),
    )
    return coord, view


def _held_next(monkeypatch, discharges, *, held=True, k=0, target=None):
    coord, view = _held_view(discharges)
    monkeypatch.setattr(sensor_module, "_lp_current_index", lambda _v: k)
    monkeypatch.setattr(sensor_module, "_lp_next_target", lambda *_: target)
    return view, sensor_module._lp_next_action(coord, view, held=held)


def test_held_floor_names_a_later_reserve_lowering_discharge(monkeypatch):
    """AC-1/AC-5: real rows, held current quarter, later discharge rows."""
    view, (state, attrs) = _held_next(monkeypatch, [0.0, 0.0, 0.6, 0.4, 0.0])
    rows = sensor_module.plan_to_quarter_rows(view.plan, view.anchor, True)
    assert [r.action for r in rows][2:4] == ["self_consume"] * 2
    assert state == "discharge"
    assert attrs["starts_at"] == "2030-01-10T00:30:00+00:00"
    assert attrs["planned_kwh"] == 1.0


def test_held_floor_without_a_lowering_discharge_stays_idle(monkeypatch):
    """AC-2: later rows that discharge nothing keep the state idle."""
    _, (state, attrs) = _held_next(monkeypatch, [0.0, 0.0, 0.0, 0.0])
    assert state == "idle"
    assert attrs["starts_at"] is None


def test_not_held_current_quarter_self_consume_still_counts(monkeypatch):
    """AC-3: without the hold the current quarter starts the stretch."""
    _, (state, attrs) = _held_next(monkeypatch, [0.5, 0.0, 0.0], held=False)
    assert state == "discharge"
    assert attrs["starts_at"] == "2030-01-10T00:00:00+00:00"


def test_held_floor_current_quarter_discharge_is_not_the_stretch(monkeypatch):
    """The held quarter itself never counts; the later row does."""
    _, (state, attrs) = _held_next(monkeypatch, [0.5, 0.0, 0.0, 0.3])
    assert state == "discharge"
    assert attrs["starts_at"] == "2030-01-10T00:45:00+00:00"


def test_earlier_command_target_still_wins_over_held_stretch(monkeypatch):
    """AC-4: a target that starts before the stretch is reported."""
    target = {
        "intent": "grid_charge",
        "window_start": "2030-01-10T00:15:00+00:00",
        "window_end": "2030-01-10T00:30:00+00:00",
        "battery_target_kwh": 1.0,
    }
    _, (state, _attrs) = _held_next(monkeypatch, [0.0, 0.0, 0.0, 0.6], target=target)
    assert state == "charge"
