"""The reserve attributes of the decision explanation hold for every action."""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.emergency_reserve.types import RiskLevel
from custom_components.alpha_ems_manager.ems.insight.explain import Action
from custom_components.alpha_ems_manager.ems.optimizer.result import StepPlan
from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
    TariffAssessment,
)

RESERVE_KEYS = ("reserve_level", "level_source", "recovery_mode")

# (insight action, step args, battery held at the reserve)
CASES = {
    "hold_at_reserve": (
        Action.DISCHARGE,
        (0, 0.0, 0.0, 0.0, 1.0, 0.0, 0, 0, 4.0, 0.0),
        True,
    ),
    "charge": (Action.CHARGE, (0, 1.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 4.0, 0.0), False),
    "discharge": (
        Action.DISCHARGE,
        (0, 0.0, 0.5, 0.0, 1.0, 0.0, 0.0, 0.0, 4.0, 0.0),
        False,
    ),
    "idle": (Action.HOLD, (0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 4.0, 0.0), False),
}


def _explain(case, reserve_level):
    action, step_args, held = CASES[case]
    battery = SimpleNamespace(wear_eur_per_dc_kwh=0.0, discharge_segments=lambda _h: [])
    problem = SimpleNamespace(
        battery=battery,
        step_h=0.25,
        soc0_kwh=5.0,
        import_price=[0.3],
        export_price=[0.1],
    )
    coordinator = SimpleNamespace(
        insight=SimpleNamespace(next_action=action),
        emergency_reserve=(
            None
            if reserve_level is None
            else SimpleNamespace(risk=SimpleNamespace(level=reserve_level))
        ),
        decision_explanation=None,
        config=SimpleNamespace(allow_grid_charging=True),
        execution_targets=[],
        battery_held_at_floor=lambda: held,
    )
    runner = SimpleNamespace(
        tariff_assessment=TariffAssessment(True),
        _emergency=SimpleNamespace(reserve_source="configured"),
        # The decision explanation also records the minutes below the floor.
        _track_floor_minutes=lambda *a, **k: None,
        _hold_capture_planned_end=lambda *a, **k: None,
    )
    ems_runner.ShadowRunner._set_decision_explanation(
        runner,
        coordinator,
        SimpleNamespace(problem=problem),
        SimpleNamespace(
            plan=SimpleNamespace(steps=[StepPlan(*step_args)], simultaneous_steps=())
        ),
        None,
        datetime(2030, 1, 10, 0, 0, tzinfo=UTC),
    )
    return coordinator.decision_explanation


@pytest.mark.parametrize("case", list(CASES))
def test_reserve_attributes_are_present_for_every_action(case) -> None:
    found = _explain(case, RiskLevel.STORM)
    assert found.held_at_reserve is (case == "hold_at_reserve")
    assert found.reserve_level == "storm"
    assert found.level_source == "configured"
    assert found.recovery_mode is not None


@pytest.mark.parametrize("case", list(CASES))
def test_other_attributes_are_unchanged_by_the_reserve_data(case) -> None:
    baseline = asdict(_explain(case, None))
    found = asdict(_explain(case, RiskLevel.STORM))
    for key in RESERVE_KEYS:
        assert baseline[key] is None
        found.pop(key)
        baseline.pop(key)
    assert found == baseline


@pytest.mark.parametrize("case", list(CASES))
def test_unknown_reserve_data_invents_no_values(case) -> None:
    found = _explain(case, None)
    assert [getattr(found, key) for key in RESERVE_KEYS] == [None, None, None]


def test_hold_at_reserve_text_is_the_held_text() -> None:
    assert "emergency reserve" in _explain("hold_at_reserve", RiskLevel.STORM).text_en
