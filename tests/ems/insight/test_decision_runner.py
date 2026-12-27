"""The runner publishes the decision explanation from the LP plan (#1190)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.ems.insight.explain import Action
from custom_components.alpha_ems_manager.ems.optimizer.result import StepPlan
from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
    TariffAssessment,
)
from custom_components.alpha_ems_manager.ems_runner import ShadowRunner


def _setup(assessment):
    runner = ShadowRunner()
    runner.tariff_assessment = assessment
    seg = SimpleNamespace(eta_discharge=0.5)
    battery = SimpleNamespace(
        discharge_segments=lambda step_h: [seg], wear_eur_per_dc_kwh=0.1
    )
    problem = SimpleNamespace(
        step_h=0.25,
        battery=battery,
        soc0_kwh=5.0,
        import_price=[0.3],
        export_price=[0.1],
    )
    step = StepPlan(0, 0.0, 2e-6, 0.0, 1.0, 0.0, 0.0, 0.0, 4.0, 0.0)
    outcome = SimpleNamespace(plan=SimpleNamespace(steps=[step], simultaneous_steps=()))
    coordinator = SimpleNamespace(insight=SimpleNamespace(next_action=Action.DISCHARGE))
    return runner, coordinator, SimpleNamespace(problem=problem), outcome


def test_confirmed_run_publishes_benefit_with_wear() -> None:
    runner, coordinator, inputs, outcome = _setup(TariffAssessment(True))
    runner._set_decision_explanation(coordinator, inputs, outcome)
    # 0.3 avoided import minus wear 1 kWh * 0.1 / 0.5.
    assert coordinator.decision_explanation.benefit_eur == 0.1


def test_missing_assessment_counts_as_unconfirmed() -> None:
    runner, coordinator, inputs, outcome = _setup(None)
    runner._set_decision_explanation(coordinator, inputs, outcome)
    assert coordinator.decision_explanation.benefit_eur is None
    assert coordinator.decision_explanation.tariffs_confirmed is False


# --- multi-day trade-off through the runner call site (#3782) ----------------


def _hold_setup(
    monkeypatch, *, tomorrow_price=0.40, action=Action.HOLD, tomorrow_kwh=1.0
):
    from datetime import UTC, datetime
    from unittest.mock import MagicMock

    from homeassistant.util import dt as dt_util

    monkeypatch.setattr(dt_util, "as_local", lambda d: d.astimezone(UTC))
    runner, coordinator, inputs, outcome = _setup(TariffAssessment(True))
    inputs.problem.battery.wear_eur_per_dc_kwh = 0.018
    inputs.problem.battery.discharge_segments = lambda h: [
        SimpleNamespace(eta_discharge=0.9)
    ]
    steps = [
        StepPlan(i, 0, 0, 0, tomorrow_kwh if i >= 8 else 0.0, 0, 0, 0, 4.0, 0.0)
        for i in range(12)
    ]
    outcome.plan.steps = steps
    inputs.problem.import_price = [0.20] * 8 + [tomorrow_price] * 4
    coordinator.insight = SimpleNamespace(next_action=action)
    coordinator.hass = SimpleNamespace(services=MagicMock())
    coordinator.holding_benefit = {"benefit_eur": 0.37}
    now = datetime(2026, 12, 20, 22, 0, tzinfo=UTC)  # 8 steps left today
    return runner, coordinator, inputs, outcome, now


def test_hold_gets_the_tradeoff_line_and_the_holding_benefit(monkeypatch) -> None:
    runner, coord, inputs, outcome, now = _hold_setup(monkeypatch)
    before = list(outcome.plan.steps)
    runner._set_decision_explanation(coord, inputs, outcome, None, now)
    for text in (
        coord.decision_explanation.text_en,
        coord.decision_explanation.text_nl,
    ):
        assert len(text) <= 255
    en = coord.decision_explanation.text_full_en
    assert coord.decision_explanation.text_en.endswith((".", "!", "?"))
    assert "Holding for tomorrow" in en and "4.00 kWh moved" in en
    assert "€0.40/kWh" in en and "net about €0.56" in en  # 4*(0.36-0.2-0.02)
    assert "Vasthouden voor morgen" in coord.decision_explanation.text_full_nl
    # AC-5: both come from the one plan; the benefit sentence is still there
    assert "Holding is estimated to earn €0.37 versus" in en
    # AC-4/6: display only, nothing sent, plan untouched
    coord.hass.services.async_call.assert_not_called()
    assert outcome.plan.steps == before


def test_hold_text_is_unchanged_without_better_tomorrow(monkeypatch) -> None:
    runner, coord, inputs, outcome, now = _hold_setup(monkeypatch)
    runner._set_decision_explanation(coord, inputs, outcome, None, now)
    with_line = coord.decision_explanation.text_full_en
    runner2, coord2, inputs2, outcome2, now = _hold_setup(
        monkeypatch, tomorrow_price=0.10
    )
    runner2._set_decision_explanation(coord2, inputs2, outcome2, None, now)
    assert "Holding for tomorrow" not in coord2.decision_explanation.text_full_en
    assert coord2.decision_explanation.text_full_en != with_line
    assert with_line.startswith(coord2.decision_explanation.text_full_en[:40])


def test_non_hold_text_never_gets_the_line(monkeypatch) -> None:
    runner, coord, inputs, outcome, now = _hold_setup(
        monkeypatch, action=Action.DISCHARGE
    )
    s0 = outcome.plan.steps[0]
    outcome.plan.steps[0] = StepPlan(0, 0, 0, 0, 1.0, 0, 0, 0, 4.0, 0.0)
    assert s0.discharge_ac_kwh == 0.0
    runner._set_decision_explanation(coord, inputs, outcome, None, now)
    assert "Holding for tomorrow" not in coord.decision_explanation.text_en
    assert "Vasthouden voor morgen" not in coord.decision_explanation.text_nl


def test_feature_changes_only_the_text_never_the_plan_or_sends(monkeypatch) -> None:
    """AC-6: with and without the line the plan and the send record are equal."""
    from dataclasses import replace as dc_replace

    from custom_components.alpha_ems_manager import ems_runner

    runner, coord, inputs, outcome, now = _hold_setup(monkeypatch)
    plan_before = list(outcome.plan.steps)
    runner._set_decision_explanation(coord, inputs, outcome, None, now)
    on = coord.decision_explanation
    plan_on = list(outcome.plan.steps)
    sends_on = list(coord.hass.services.mock_calls)

    runner2, coord2, inputs2, outcome2, now2 = _hold_setup(monkeypatch)
    monkeypatch.setattr(ems_runner, "multiday_tradeoff_line", lambda *a, **k: None)
    runner2._set_decision_explanation(coord2, inputs2, outcome2, None, now2)
    off = coord2.decision_explanation
    assert plan_on == list(outcome2.plan.steps) == plan_before
    assert sends_on == list(coord2.hass.services.mock_calls) == []
    assert off.text_full_en != on.text_full_en
    assert on.text_full_en.startswith(off.text_full_en[:40])
    # every other field is identical; only the texts differ
    blank = {"text_en": "", "text_nl": "", "text_full_en": "", "text_full_nl": ""}
    assert dc_replace(on, **blank) == dc_replace(off, **blank)


def test_line_and_holding_benefit_follow_the_same_plan(monkeypatch) -> None:
    """AC-5: the benefit is computed by the runner from the plan the line uses."""
    from custom_components.alpha_ems_manager import ems_runner

    seen = []

    def report(problem, plan, assessment, **kw):
        seen.append(plan)
        return {"benefit_eur": sum(st.discharge_ac_kwh for st in plan.steps) / 10}

    monkeypatch.setattr(ems_runner, "holding_benefit_report", report)
    for kwh, benefit in ((1.0, "€0.40"), (2.0, "€0.80")):
        runner, coord, inputs, outcome, now = _hold_setup(monkeypatch, tomorrow_kwh=kwh)
        coord.holding_benefit = None
        outcome.status = ems_runner.STATUS_OK
        outcome.horizon_fallback = False
        runner._set_holding_benefit(coord, inputs, outcome)
        assert seen[-1] is outcome.plan
        runner._set_decision_explanation(coord, inputs, outcome, None, now)
        en = coord.decision_explanation.text_full_en
        assert f"Holding is estimated to earn {benefit} versus" in en
        assert f"{kwh * 4:.2f} kWh moved" in en


# --- #4586 AC-7: display notes never touch the executed plan ------------------


def _night_run(monkeypatch, *, notes: bool):
    from dataclasses import asdict
    from datetime import UTC, datetime
    from unittest.mock import MagicMock

    from homeassistant.util import dt as dt_util

    from custom_components.alpha_ems_manager import ems_runner
    from custom_components.alpha_ems_manager.ems.optimizer import solve_plan
    from tests.ems.test_hold_quarter_end_to_end import _problem

    monkeypatch.setattr(dt_util, "as_local", lambda d: d.astimezone(UTC))
    if not notes:
        monkeypatch.setattr(ems_runner, "append_note", lambda ex, *_a: ex)
    # synthetic night: flat price now, dearer tomorrow: the plan holds
    problem = _problem([0.30] * 8 + [0.60] * 4, soc0=5.0, load=1.0, n=12)
    plan = solve_plan(problem)
    runner = ShadowRunner()
    runner.tariff_assessment = TariffAssessment(True)
    coordinator = SimpleNamespace(
        insight=SimpleNamespace(next_action=Action.HOLD),
        hass=SimpleNamespace(services=MagicMock()),
        holding_benefit={"benefit_eur": 0.37},
    )
    outcome = SimpleNamespace(plan=plan)
    now = datetime(2026, 12, 20, 22, 0, tzinfo=UTC)
    runner._set_decision_explanation(
        coordinator, SimpleNamespace(problem=problem), outcome, None, now
    )
    rows = [asdict(s) for s in plan.steps]
    reserve = problem.battery.min_soc_frac * problem.battery.capacity_kwh
    return rows, reserve, coordinator


def test_executed_plan_is_identical_with_and_without_the_notes(monkeypatch) -> None:
    pytest.importorskip("highspy", reason="needs the LP solver")
    rows_on, reserve_on, coord_on = _night_run(monkeypatch, notes=True)
    rows_off, reserve_off, coord_off = _night_run(monkeypatch, notes=False)
    assert rows_on == rows_off and len(rows_on) == 12
    assert reserve_on == reserve_off
    assert coord_on.hass.services.mock_calls == []
    on, off = coord_on.decision_explanation, coord_off.decision_explanation
    # the notes did run in the "on" case: only the display texts differ
    assert on.text_full_en != off.text_full_en
    assert "Holding is estimated to earn" in on.text_full_en
    assert "Holding for tomorrow" in on.text_full_en
    assert on.action == "hold"
    assert len(on.text_en) <= 255 and on.text_en.endswith(".")
