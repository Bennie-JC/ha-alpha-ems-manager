"""A plan row with only non-steerable PV charge reads hold in the display (#5483).

Display only: real steerable grid charge still reads charge.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager import sensor as s
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.execution import translate as t
from custom_components.alpha_ems_manager.ems.insight.decision_text import (
    HOLD_ALTERNATIVE,
    DecisionExplanation,
)
from custom_components.alpha_ems_manager.ems.optimizer.result import (
    ObjectiveBreakdown,
    PlanResult,
    StepPlan,
)
from custom_components.alpha_ems_manager.ems_plan_view import LpPlanView

ANCHOR = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 9, 10, 7, tzinfo=UTC)


def _step(i, imp, ch, pv):
    return StepPlan(i, imp, 0.0, ch, 0.0, pv, 0.0, 0.0, 5.0, 0.0)


PV_STEP = (0.8, 0.5, 1.0)  # charge covered by PV: not steerable
GRID_STEP = (1.0, 0.5, 0.0)  # charge bought from the grid: steerable


def _view(spec) -> LpPlanView:
    steps = tuple(_step(i, *x) for i, x in enumerate(spec))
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


def _coord(view, monkeypatch, found=None):
    monkeypatch.setattr(s.dt_util, "utcnow", lambda: NOW)
    coord = MagicMock(spec=AlphaEmsCoordinator)
    coord.lp_plan_view.return_value = view
    coord.display_plan_view.return_value = view
    coord.config = SimpleNamespace(allow_grid_charging=True, dwell_run_shift=False)
    coord.ems_live = SimpleNamespace(reason=None)
    coord.decision_explanation = found
    rows = t.plan_to_quarter_rows(view.plan, ANCHOR)
    target = b.rows_to_target_dict(rows, plan_id="p", issued_at=NOW)
    target["plan_source"] = s.PLAN_SOURCE_LP
    coord.execution_targets = [target]
    monkeypatch.setattr(s, "_lp_not_steering", lambda _c: False)
    monkeypatch.setattr(s, "_modelled_display_action", lambda _c: None)
    monkeypatch.setattr(s, "_refused_charge_decision", lambda _c: None)
    monkeypatch.setattr(s, "_reserve_held", lambda _c: False)
    monkeypatch.setattr(s, "_active_target", lambda _c: None)
    monkeypatch.setattr(s, "_hold_not_executed_now", lambda _c: None)
    monkeypatch.setattr(s, "_charge_impossible_now", lambda _c: False)
    return coord


def _explanation() -> DecisionExplanation:
    return DecisionExplanation(
        action="charge",
        text_en="Now: charge the battery.",
        text_nl="Nu: laad de batterij.",
        text_full_en="Now: charge the battery.",
        text_full_nl="Nu: laad de batterij.",
        benefit_eur=None,
        alternative=HOLD_ALTERNATIVE,
        tariffs_confirmed=True,
        reasons=(),
    )


def test_ac1_pv_only_charge_window_reads_hold(monkeypatch):
    c = _coord(_view([PV_STEP, PV_STEP]), monkeypatch)
    state, attrs = s._lp_next_action(c, c.display_plan_view())
    assert state == "hold"
    assert attrs["planned_kwh"] is None
    assert s._next_planned_action_value(c) == "hold"


def test_ac1_current_row_surfaces_read_hold(monkeypatch):
    c = _coord(_view([PV_STEP, PV_STEP]), monkeypatch)
    assert s._ng_next_action_value(c) == "hold"
    assert s._lp_current_row_action(c) == "idle"


def test_ac2_explanation_no_longer_says_charge(monkeypatch):
    c = _coord(_view([PV_STEP]), monkeypatch, found=_explanation())
    found = s._decision_explanation(c)
    assert found.action == "hold"
    assert "charge the battery" not in found.text_en.lower()
    assert "laad" not in found.text_nl.lower()
    assert "PV surplus" in found.text_en


def test_ac3_grid_charge_still_charge(monkeypatch):
    c = _coord(_view([GRID_STEP, GRID_STEP]), monkeypatch, found=_explanation())
    assert s._next_planned_action_value(c) == "charge"
    assert s._ng_next_action_value(c) == "charge"
    assert s._lp_current_row_action(c) == "charge"
    assert s._decision_explanation(c).text_en == "Now: charge the battery."


def test_mixed_window_keeps_charge(monkeypatch):
    c = _coord(_view([PV_STEP, GRID_STEP]), monkeypatch)
    assert s._next_planned_action_value(c) == "charge"


@pytest.mark.parametrize("step", [PV_STEP, GRID_STEP])
def test_display_helper_never_mutates_the_row(step):
    (row,) = t.plan_to_quarter_rows(_view([step]).plan, ANCHOR)
    before = (row.action, row.not_executable)
    s._display_row_action(row)
    assert (row.action, row.not_executable) == before
