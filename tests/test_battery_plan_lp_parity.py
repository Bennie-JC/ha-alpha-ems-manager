"""battery_plan.lp_intent follows the LP row, pinned against real lp_series_rows."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import diagnostics as diagnostics_module
from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.ems_plan_view import (
    LpPlanView,
    lp_series_rows,
)

ANCHOR = datetime(2030, 1, 10, 0, 0, tzinfo=UTC)
KEYS = {"basis", "row_action", "lp_intent_raw", "advice_action", "ng_next_action"}


def _view(triple: tuple[float, float, float]) -> LpPlanView:
    """One LP step from a (charge, discharge, export) kWh triple, plus a hold."""
    pattern = [triple, (0, 0, 0)]
    steps = tuple(
        SimpleNamespace(
            step=i,
            import_kwh=c,
            export_kwh=e,
            charge_ac_kwh=c,
            discharge_ac_kwh=d,
            pv_used_kwh=0.0,
            grid_charge_kwh=c,
            curtailed_kwh=0.0,
            spill_kwh=0.0,
            soc_kwh=3.0,
            stored_energy_value_eur_kwh=0.1,
        )
        for i, (c, d, e) in enumerate(pattern)
    )
    return LpPlanView(
        anchor=ANCHOR,
        step_h=0.25,
        plan=SimpleNamespace(steps=steps, simultaneous_steps=()),
        load_kwh=[0.5] * 2,
        pv_kwh=[0.0] * 2,
        import_price=[0.25] * 2,
        export_price=[0.05] * 2,
        soc0_kwh=3.0,
    )


def _coordinator(view, *, allow_grid_charging=True, insight_action="curtail"):
    return SimpleNamespace(
        lp_plan_view=lambda: view,
        ems_live=SimpleNamespace(own_mode_active=False),
        config=SimpleNamespace(allow_grid_charging=allow_grid_charging),
        insight=SimpleNamespace(next_action=insight_action),
        hold_execution_record=None,
    )


@pytest.fixture(autouse=True)
def _now(monkeypatch):
    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: ANCHOR)


@pytest.mark.parametrize(
    ("triple", "allow", "row_action", "advice"),
    [
        ((0, 0, 0), True, "hold", "hold"),
        ((0, 0.8, 0), True, "self_consume", "self_consume"),
        ((1, 0, 0), True, "charge", "charge"),
        ((0, 0.8, 0.5), True, "export", "discharge"),
        # PV export without battery move is a hold row (lp_pv_export).
        ((0, 0, 0.5), True, "hold", "hold"),
        # A refused grid charge keeps its label (not_executable marks it), so
        # the advice vocabulary still reads charge: pinned as it behaves.
        ((1, 0, 0), False, "charge", "charge"),
    ],
)
def test_lp_intent_follows_the_real_lp_row(triple, allow, row_action, advice):
    view = _view(triple)
    # The expectation comes from real lp_series_rows output, not a hand-made row.
    series = lp_series_rows(view, None, allow)
    assert series[0]["action"] == row_action
    coordinator = _coordinator(view, allow_grid_charging=allow)

    intent = diagnostics_module._lp_intent(coordinator)

    assert set(intent) == KEYS
    assert intent == {
        "basis": "lp",
        "row_action": row_action,
        "lp_intent_raw": row_action,
        "advice_action": advice,
        "ng_next_action": advice,
    }
    assert sensor_module._ng_next_action_value(coordinator) == advice


def test_an_unknown_row_label_is_carried_and_advised_as_hold(monkeypatch):
    real = sensor_module.plan_to_quarter_rows

    def relabel(*args, **kwargs):
        return tuple(replace(r, action="lp_new_label") for r in real(*args, **kwargs))

    monkeypatch.setattr(sensor_module, "plan_to_quarter_rows", relabel)
    intent = diagnostics_module._lp_intent(_coordinator(_view((1, 0, 0))))
    assert intent["basis"] == "lp"
    assert intent["row_action"] == "lp_new_label"
    assert intent["advice_action"] == "hold"
    assert intent["ng_next_action"] == "hold"


@pytest.mark.parametrize("view", [None, "outside"])
def test_no_lp_row_is_forecast_not_lp(view, monkeypatch):
    if view == "outside":
        view = _view((1, 0, 0))
        monkeypatch.setattr(sensor_module, "_lp_current_index", lambda v: None)
    coordinator = _coordinator(view, insight_action="curtail")

    intent = diagnostics_module._lp_intent(coordinator)

    assert intent == {
        "basis": "forecast_not_lp",
        "row_action": None,
        "lp_intent_raw": None,
        "advice_action": None,
        # The insight fallback, not LP intent.
        "ng_next_action": "curtail",
    }


def test_published_charge_total_equals_lp_total_on_the_gap_case():
    from custom_components.alpha_ems_manager.ems.execution.translate import (
        plan_to_quarter_rows,
    )

    steps = [
        SimpleNamespace(
            step=i,
            import_kwh=c,
            export_kwh=0.0,
            charge_ac_kwh=c,
            discharge_ac_kwh=0.0,
            pv_used_kwh=0.0,
            grid_charge_kwh=c,
            curtailed_kwh=0.0,
            spill_kwh=0.0,
            soc_kwh=3.0,
            stored_energy_value_eur_kwh=0.1,
        )
        for i, c in enumerate([1.0, 0.0, 1.0, 0.0, 0.0])
    ]
    plan = SimpleNamespace(steps=tuple(steps), simultaneous_steps=())
    rows = plan_to_quarter_rows(plan, ANCHOR)
    published = sum(
        r.battery_kwh for r in rows if r.action == "charge" and r.not_executable is None
    )
    assert published == pytest.approx(2.0, abs=0.001)
