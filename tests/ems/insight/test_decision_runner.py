"""The runner publishes the decision explanation from the LP plan (#1190)."""

from __future__ import annotations

from types import SimpleNamespace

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
