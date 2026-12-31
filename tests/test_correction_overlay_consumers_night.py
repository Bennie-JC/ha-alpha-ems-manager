"""Night fixture (#5244, Mode: shadow): the overlay never reaches the battery plan.

Two checks. (1) Real learner path: with the learner option off, a coordinator
that holds a correction overlay (withdrawing the infeasible-plan flag of every
day) learns exactly what a coordinator without one learns, the night plan is
the same, and only the shadow trace differs. (2) Guard: no planner, optimizer
or execution module imports the overlay.
"""

from __future__ import annotations

from pathlib import Path

from custom_components.alpha_ems_manager.ems.insight import correction_overlay as co
from custom_components.alpha_ems_manager.ems.optimizer import Problem, solve_plan
from custom_components.alpha_ems_manager.ems_runtime import learned as learned_mod
from tests.ems.optimizer.test_natural_hold import INV, _battery
from tests.test_bias_evidence_flex import (
    DAY,
    _all_regret,
    _flex_coord,
    _run_days,
)
from tests.test_learning_infeasible_plan_gate import _flagged

ROOT = Path(__file__).resolve().parents[1] / "custom_components/alpha_ems_manager"


def _night() -> Problem:
    n = 32
    return Problem(
        steps=n,
        step_h=0.25,
        import_price=[0.10] * 16 + [0.40] * 16,
        export_price=[0.0] * n,
        load_kwh=[0.3] * n,
        pv_kwh=[0.0] * n,
        battery=_battery(),
        inverter=INV,
        soc0_kwh=2.0,
    )


def _plan_rows(plan):
    return (
        plan.status,
        plan.end_soc_kwh,
        getattr(plan, "charge_kwh", None),
        getattr(plan, "discharge_kwh", None),
        getattr(plan, "soc_kwh", None),
    )


def _overlay_for(days: int):
    from datetime import timedelta

    entries = [
        {
            "day": (DAY + timedelta(days=i)).isoformat(),
            "field": "planned_over_feasible",
            "corrected": None,
            "original": 1.0,
            "basis": "withdrawn",
            "reason": "synthetic",
        }
        for i in range(days)
    ]
    overlay, skipped = co.parse_entries(entries)
    assert skipped == 0
    return overlay


def test_night_plan_and_learned_state_same_without_and_with_overlay() -> None:
    absent = _flex_coord(_all_regret(8))
    present = _flex_coord(_all_regret(8))
    for coord in (absent, present):
        _flagged(coord, 8, True, False)  # option off, stored plans flagged infeasible
    present.correction_overlay = _overlay_for(8)
    plans = []
    for coord in (absent, present):
        _run_days(coord, 4)
        plans.append(_plan_rows(solve_plan(_night())))
    assert plans[0] == plans[1]
    assert learned_mod.bias_evidence_days(absent) == learned_mod.bias_evidence_days(
        present
    )
    assert absent.ems_learned.load == present.ems_learned.load
    # the overlay really reached the learner path: only the shadow trace differs
    assert getattr(absent, "learner_overlay_trace", {}) == {}
    assert present.learner_overlay_trace


def test_no_planner_optimizer_or_execution_module_imports_the_overlay() -> None:
    guarded = [
        *(ROOT / "ems" / "optimizer").rglob("*.py"),
        ROOT / "execution.py",
        ROOT / "dispatch.py",
        ROOT / "ems_runner.py",
    ]
    assert len(guarded) > 3
    for path in guarded:
        assert "correction_overlay" not in path.read_text(encoding="utf-8"), path
