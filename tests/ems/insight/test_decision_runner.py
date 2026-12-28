"""The runner publishes the decision explanation from the LP plan (#1190)."""

from __future__ import annotations

import re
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


_AMOUNT = re.compile(r"€\s?\d+[.,]\d{2}")


def test_hold_gets_one_amount_and_one_alternative(monkeypatch) -> None:
    """#4587 AC-1/2/3/4: beta.113 case, holding 0.37 and multiday net 0.56."""
    runner, coord, inputs, outcome, now = _hold_setup(monkeypatch)
    before = list(outcome.plan.steps)
    runner._set_decision_explanation(coord, inputs, outcome, None, now)
    found = coord.decision_explanation
    for text in (found.text_en, found.text_nl):
        assert len(text) <= 255
    # 4 * (0.40 * 0.9 - 0.20 - 0.02) = 0.56; the holding 0.37 is gone
    assert found.display_benefit_eur == 0.56
    for text, amount in ((found.text_full_en, "€0.56"), (found.text_full_nl, "€0,56")):
        assert _AMOUNT.findall(text) == [amount]
        assert "0.37" not in text and "0,37" not in text
    assert found.text_full_en == (
        "Now: holding the battery for tomorrow. Alternative: discharging now. "
        "Estimated benefit: €0.56 (after efficiency and wear)."
    )
    assert "nu ontladen" in found.text_full_nl
    assert "Geen eurovoordeel" not in found.text_full_nl
    assert found.display_alternative == "discharge_now"
    assert found.display_reasons is not None
    assert "no_alternative" not in found.display_reasons
    assert found.display_alternative_cost_eur == pytest.approx(
        found.display_chosen_cost_eur + found.display_benefit_eur, abs=1e-4
    )
    assert found.best_alternative == "discharge_now"
    assert found.best_alternative_benefit_eur == found.display_benefit_eur
    # AC-8: the stored gate inputs are exactly the pre-change values
    assert found.benefit_eur is None and found.alternative == ""
    assert found.reasons == ("no_alternative",)
    coord.hass.services.async_call.assert_not_called()
    assert outcome.plan.steps == before


def test_hold_uses_the_holding_benefit_without_better_tomorrow(monkeypatch) -> None:
    runner, coord, inputs, outcome, now = _hold_setup(monkeypatch, tomorrow_price=0.10)
    runner._set_decision_explanation(coord, inputs, outcome, None, now)
    found = coord.decision_explanation
    assert "for tomorrow" not in found.text_full_en
    assert _AMOUNT.findall(found.text_full_en) == ["€0.37"]
    assert found.display_benefit_eur == 0.37
    assert "Alternatief: nu ontladen" in found.text_full_nl
    assert _AMOUNT.findall(found.text_full_nl) == ["€0,37"]


def test_hold_without_any_amount_keeps_the_plain_text(monkeypatch) -> None:
    runner, coord, inputs, outcome, now = _hold_setup(monkeypatch, tomorrow_price=0.10)
    coord.holding_benefit = {"benefit_eur": 0.0}
    runner._set_decision_explanation(coord, inputs, outcome, None, now)
    found = coord.decision_explanation
    assert found.display_alternative is None and found.display_benefit_eur is None
    assert "No euro benefit available" in found.text_full_en
    assert found.reasons == ("no_alternative",)


def test_unconfirmed_tariffs_name_no_amount_for_a_hold(monkeypatch) -> None:
    """#4587 AC-6."""
    runner, coord, inputs, outcome, now = _hold_setup(monkeypatch)
    runner.tariff_assessment = TariffAssessment(False)
    runner._set_decision_explanation(coord, inputs, outcome, None, now)
    found = coord.decision_explanation
    assert _AMOUNT.findall(found.text_full_en) == []
    assert _AMOUNT.findall(found.text_full_nl) == []
    assert "not confirmed" in found.text_full_en
    assert found.display_benefit_eur is None and found.display_alternative is None
    assert found.benefit_eur is None and found.tariffs_confirmed is False


def test_non_hold_text_never_gets_the_hold_wording(monkeypatch) -> None:
    runner, coord, inputs, outcome, now = _hold_setup(
        monkeypatch, action=Action.DISCHARGE
    )
    outcome.plan.steps[0] = StepPlan(0, 0, 0, 0, 1.0, 0, 0, 0, 4.0, 0.0)
    runner._set_decision_explanation(coord, inputs, outcome, None, now)
    assert "for tomorrow" not in coord.decision_explanation.text_en
    assert coord.decision_explanation.display_alternative is None


@pytest.mark.parametrize("tomorrow_price", [0.40, 0.10])
@pytest.mark.parametrize("holding", [0.37, 1.06, 0.0])
def test_text_agrees_with_display_values_on_a_grid(
    monkeypatch, tomorrow_price, holding
) -> None:
    """The amount and alternative parsed from the text equal the display values."""
    runner, coord, inputs, outcome, now = _hold_setup(
        monkeypatch, tomorrow_price=tomorrow_price
    )
    coord.holding_benefit = {"benefit_eur": holding}
    runner._set_decision_explanation(coord, inputs, outcome, None, now)
    found = coord.decision_explanation
    amounts = _AMOUNT.findall(found.text_full_en)
    if found.display_benefit_eur is None:
        assert amounts == []
        return
    assert amounts == [f"€{found.display_benefit_eur:.2f}"]
    assert "discharging now" in found.text_full_en
    assert found.display_alternative == "discharge_now"
    assert "no_alternative" not in (found.display_reasons or ())


def test_feature_changes_only_display_never_the_plan_or_sends(monkeypatch) -> None:
    """The display layer changes no stored gate input, plan or send record."""
    from dataclasses import fields
    from dataclasses import replace as dc_replace

    from custom_components.alpha_ems_manager import ems_runner

    runner, coord, inputs, outcome, now = _hold_setup(monkeypatch)
    plan_before = list(outcome.plan.steps)
    runner._set_decision_explanation(coord, inputs, outcome, None, now)
    on = coord.decision_explanation
    plan_on = list(outcome.plan.steps)
    sends_on = list(coord.hass.services.mock_calls)

    runner2, coord2, inputs2, outcome2, now2 = _hold_setup(monkeypatch)
    monkeypatch.setattr(ems_runner, "with_hold_display", lambda ex, *a, **k: ex)
    runner2._set_decision_explanation(coord2, inputs2, outcome2, None, now2)
    off = coord2.decision_explanation
    assert plan_on == list(outcome2.plan.steps) == plan_before
    assert sends_on == list(coord2.hass.services.mock_calls) == []
    assert off.display_alternative is None and off.display_reasons is None
    # every other field is identical; only texts, display and best_* differ
    display = {
        f.name
        for f in fields(on)
        if f.name.startswith(("display_", "text_", "best_alternative"))
    }
    blank = {
        name: (None if name != "text_en" and name != "text_nl" else "")
        for name in display
    }
    blank.update(text_full_en="", text_full_nl="", display_reasons=None)
    assert dc_replace(on, **blank) == dc_replace(off, **blank)


def test_display_fields_are_read_only_by_the_sensor_layer() -> None:
    """Guard: no execution code reads a ``display_*`` field of the explanation."""
    import pathlib

    root = pathlib.Path(__file__).parents[3] / "custom_components/alpha_ems_manager"
    readers = {
        str(path.relative_to(root))
        for path in root.rglob("*.py")
        if re.search(
            r"\.display_(benefit_eur|alternative|reasons|chosen)", path.read_text()
        )
    }
    assert readers <= {"sensor.py", "ems/insight/decision_text.py"}


def test_holding_benefit_follows_the_same_plan(monkeypatch) -> None:
    """The holding benefit is computed by the runner from the plan it explains."""
    from custom_components.alpha_ems_manager import ems_runner

    seen = []

    def report(problem, plan, assessment, **kw):
        seen.append(plan)
        return {"benefit_eur": sum(st.discharge_ac_kwh for st in plan.steps) / 10}

    monkeypatch.setattr(ems_runner, "holding_benefit_report", report)
    for kwh, benefit in ((1.0, "€0.40"), (2.0, "€0.80")):
        runner, coord, inputs, outcome, now = _hold_setup(
            monkeypatch, tomorrow_kwh=kwh, tomorrow_price=0.10
        )
        coord.holding_benefit = None
        outcome.status = ems_runner.STATUS_OK
        outcome.horizon_fallback = False
        runner._set_holding_benefit(coord, inputs, outcome)
        assert seen[-1] is outcome.plan
        runner._set_decision_explanation(coord, inputs, outcome, None, now)
        en = coord.decision_explanation.text_full_en
        assert f"Estimated benefit: {benefit} (estimate)" in en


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
        monkeypatch.setattr(ems_runner, "with_hold_display", lambda ex, *a, **k: ex)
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
    assert "for tomorrow" in on.text_full_en and on.display_benefit_eur is not None
    assert off.display_alternative is None
    assert (on.benefit_eur, on.alternative, on.reasons) == (
        off.benefit_eur,
        off.alternative,
        off.reasons,
    )
    assert on.action == "hold"
    assert len(on.text_en) <= 255 and on.text_en.endswith(".")
