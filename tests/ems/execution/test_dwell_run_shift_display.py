"""The display callers of plan_to_quarter_rows pass ``dwell_run_shift`` (#4576).

Each site has a test that goes red when only that site is reverted. Plan:
charge, hold, charge, charge (then idle), invented data.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager import coordinator as coord_module
from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.execution import translate as t
from custom_components.alpha_ems_manager.ems.optimizer.result import (
    ObjectiveBreakdown,
    PlanResult,
    StepPlan,
)
from custom_components.alpha_ems_manager.ems_plan_view import (
    LpPlanView,
    charge_ceiling_report,
    lp_series_rows,
)

ANCHOR = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 9, 10, 7, tzinfo=UTC)


def _step(i, imp=0.0, ch=0.0):
    return StepPlan(i, imp, 0.0, ch, 0.0, 0.0, 0.0, 0.0, 5.0, 0.0)


def _view() -> LpPlanView:
    steps = (
        _step(0, 1.0, 0.5),
        _step(1),
        _step(2, 1.0, 0.5),
        _step(3, 1.0, 0.6),
        _step(4),
        _step(5),
    )
    plan = PlanResult(
        "optimal", 0.0, ObjectiveBreakdown(0, 0, 0, 0, 0, 0), steps, 5.0, 0.0, 0.0
    )
    n = len(steps)
    return LpPlanView(
        anchor=ANCHOR,
        step_h=0.25,
        plan=plan,
        import_price=(0.2,) * n,
        export_price=(0.05,) * n,
        load_kwh=(0.1,) * n,
        pv_kwh=(0.0,) * n,
        soc0_kwh=3.0,
    )


def _charge_kwh(rows) -> float:
    return sum(r["battery_kw"] for r in rows if r["action"] == "charge") * 0.25


def _coordinator(view, dwell: bool) -> MagicMock:
    coord = MagicMock(spec=AlphaEmsCoordinator)
    coord.lp_plan_view.return_value = view
    coord.display_plan_view.return_value = view
    coord.hold_not_executed_record = None
    coord.hold_execution_record = None
    coord.battery_plan = None
    coord.backup_reserve = None
    coord.config = SimpleNamespace(allow_grid_charging=True, dwell_run_shift=dwell)
    return coord


def _spy(monkeypatch, module, name="plan_to_quarter_rows"):
    seen: list[bool] = []
    real = getattr(module, name)

    def wrapper(*args, **kwargs):
        seen.append(kwargs.get("dwell_run_shift", False))
        return real(*args, **kwargs)

    monkeypatch.setattr(module, name, wrapper)
    return seen


# --- ems_plan_view -----------------------------------------------------------


def test_lp_series_rows_default_equals_unshifted_and_shift_keeps_lp_energy():
    view = _view()
    default = lp_series_rows(view, None, True)
    assert lp_series_rows(view, None, True, dwell_run_shift=False) == default
    shifted = lp_series_rows(view, None, True, dwell_run_shift=True)
    assert shifted != default
    lp = t.plan_to_quarter_rows(view.plan, ANCHOR, smooth_battery_states=False)
    lp_kwh = sum(r.battery_kwh for r in lp if r.action == "charge")
    assert _charge_kwh(shifted) == pytest.approx(lp_kwh, abs=1e-3)
    assert _charge_kwh(shifted) != pytest.approx(_charge_kwh(default), abs=1e-3)


def test_charge_ceiling_report_follows_the_option():
    view = _view()
    off = charge_ceiling_report(view, 1.0)
    on = charge_ceiling_report(view, 1.0, dwell_run_shift=True)
    assert on != off
    assert charge_ceiling_report(view, 1.0, dwell_run_shift=False) == off


# --- sensor ------------------------------------------------------------------


@pytest.mark.parametrize("dwell", [False, True])
def test_current_row_passes_the_option(monkeypatch, dwell):
    seen = _spy(monkeypatch, sensor_module)
    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: NOW)
    sensor_module._lp_current_row(_coordinator(_view(), dwell), _view())
    assert seen == [dwell]


@pytest.mark.parametrize("dwell", [False, True])
def test_next_self_consume_passes_the_option(monkeypatch, dwell):
    seen = _spy(monkeypatch, sensor_module)
    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: NOW)
    sensor_module._lp_next_self_consume(_coordinator(_view(), dwell), _view())
    assert seen == [dwell]


def test_series_follows_the_option_and_the_memo_is_not_stale():
    view = _view()
    coord = _coordinator(view, False)
    off = sensor_module._lp_series(coord)
    assert off == lp_series_rows(view, None, True)
    coord.config = SimpleNamespace(allow_grid_charging=True, dwell_run_shift=True)
    on = sensor_module._lp_series(coord)
    assert on != off
    assert on == lp_series_rows(view, None, True, dwell_run_shift=True)
    coord.config = SimpleNamespace(allow_grid_charging=True, dwell_run_shift=False)
    assert sensor_module._lp_series(coord) == off


def test_series_published_charge_energy_equals_the_lp_energy():
    view = _view()
    on = sensor_module._lp_series(_coordinator(view, True))
    lp = t.plan_to_quarter_rows(view.plan, ANCHOR, smooth_battery_states=False)
    assert _charge_kwh(on) == pytest.approx(
        sum(r.battery_kwh for r in lp if r.action == "charge"), abs=1e-3
    )


# --- coordinator -------------------------------------------------------------


class _Stop(Exception):
    pass


@pytest.mark.parametrize("dwell", [False, True])
def test_financial_reserve_handover_passes_the_option(monkeypatch, dwell):
    got: list[bool] = []

    def fake(view, limits, allow_grid, **kwargs):
        got.append(kwargs.get("dwell_run_shift", False))
        raise _Stop

    monkeypatch.setattr(coord_module, "lp_series_rows", fake)
    me = SimpleNamespace(
        control_mode=coord_module.CONTROL_MODE_ACTIVE,
        config=SimpleNamespace(
            control_execution_enabled=True,
            allow_grid_charging=True,
            dwell_run_shift=dwell,
        ),
        _outage_gate_open=lambda: False,
        lp_plan_view=lambda: None,
    )
    with pytest.raises(_Stop):
        AlphaEmsCoordinator._financial_reserve_handover(me, NOW)
    assert got == [dwell]


@pytest.mark.parametrize("dwell", [False, True])
def test_schedule_row_check_passes_the_option(monkeypatch, dwell):
    seen = _spy(monkeypatch, coord_module)
    view = _view()
    me = SimpleNamespace(
        lp_plan_view=lambda: view,
        config=SimpleNamespace(allow_grid_charging=True, dwell_run_shift=dwell),
    )
    AlphaEmsCoordinator._note_planned_charge_without_row(me, NOW)
    assert seen == [dwell]


def test_schedule_row_check_notes_the_shifted_charge_quarter():
    """Quarter 1 is a hold by default and a shifted charge with the option on."""
    view = _view()
    at = datetime(2026, 12, 9, 10, 20, tzinfo=UTC)
    notes: list = []

    def make(dwell):
        return SimpleNamespace(
            lp_plan_view=lambda: view,
            config=SimpleNamespace(allow_grid_charging=True, dwell_run_shift=dwell),
            _note_charge_not_started=lambda *a: notes.append(a),
            _read_soc_percent=lambda: 50.0,
        )

    AlphaEmsCoordinator._note_planned_charge_without_row(make(False), at)
    assert notes == []
    AlphaEmsCoordinator._note_planned_charge_without_row(make(True), at)
    assert len(notes) == 1
