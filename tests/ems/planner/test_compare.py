"""Tests for the plan summary helpers (synthetic plans)."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.optimizer.result import (
    ObjectiveBreakdown,
    PlanResult,
    StepPlan,
)
from custom_components.alpha_ems_manager.ems.planner.compare import (
    PlanSummary,
    soc_adjustment,
    summary_from_plan,
    window_summary,
)


def _plan(charge0=0.0, discharge0=0.0, end_soc=3.0, objective=1.5) -> PlanResult:
    imps, exps = [1.0, 2.0, 0.5], [0.0, 0.5, 0.2]
    steps = tuple(
        StepPlan(
            step=t,
            import_kwh=imps[t],
            export_kwh=exps[t],
            charge_ac_kwh=charge0 if t == 0 else 0.0,
            discharge_ac_kwh=discharge0 if t == 0 else 0.0,
            pv_used_kwh=0.0,
            curtailed_kwh=0.0,
            spill_kwh=0.0,
            soc_kwh=end_soc,
            stored_energy_value_eur_kwh=0.0,
        )
        for t in range(3)
    )
    return PlanResult(
        status="optimal",
        objective_eur=objective,
        breakdown=ObjectiveBreakdown(objective, 0.0, 0.0, 0.0, 0.0, 0.0),
        steps=steps,
        end_soc_kwh=end_soc,
        curtailed_kwh=0.0,
        forced_spill_kwh=0.0,
    )


def test_summary_from_plan_carries_soc_and_old_form_has_none() -> None:
    assert summary_from_plan(_plan(end_soc=3.0)).soc_kwh == (3.0, 3.0, 3.0)
    assert PlanSummary((), (), (), (), 0.0).soc_kwh == ()


def test_window_summary_end_soc_and_errors() -> None:
    s = PlanSummary(
        (1.0, 2.0, 3.0),
        (0.0, 0.1, 0.2),
        (0.0, 0.5, 1.0),
        (0.0, 0.25, 0.5),
        9.0,
        (3.0, 4.0, 9.0),
    )
    w = window_summary(s, 0, 2)
    assert w.end_soc_kwh == 4.0 and w.grid_import_kwh == (1.0, 2.0)
    assert window_summary(s, 1, 2).end_soc_kwh == s.end_soc_kwh == 9.0
    with pytest.raises(ValueError, match="window"):
        window_summary(s, 2, 2)
    with pytest.raises(ValueError, match="window"):
        window_summary(PlanSummary((1.0,), (0.0,), (0.0,), (0.0,), 1.0), 0, 1)


def test_soc_adjustment() -> None:
    assert soc_adjustment(2.0, 1.0, 0.2) == pytest.approx(0.2)
    assert soc_adjustment(1.0, 2.0, 0.2) == pytest.approx(-0.2)
