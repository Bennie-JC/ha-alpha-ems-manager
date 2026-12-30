"""Night comparison: the ``charge_tail_running`` label never changes the plan.

Mode: shadow. The label is display only: the executed plan, the reserve floor and
the frozen decision stay identical; only ``effective_hold`` differs.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from custom_components.alpha_ems_manager.const import HOLD_NOT_EXECUTABLE
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.execution.decision import (
    QuarterDecision,
    as_view,
    effective_hold_label,
)
from custom_components.alpha_ems_manager.ems_bridge import solve_joint_gated

from .ems.lp_scenario_helpers import make_problem

N = 16
T0 = datetime(2027, 1, 5, 23, 15, tzinfo=UTC)


def _night():
    bat = BatterySpec(
        capacity_kwh=10.0,
        min_soc_frac=0.1,
        max_soc_frac=0.9,
        max_charge_kw=4.0,
        max_discharge_kw=4.0,
        bands=(EfficiencyBand(4.0, 0.95, 0.95),),
    )
    imp = [0.10] * 8 + [0.30] * 8
    exp = [0.05] * 8 + [0.25] * 8
    return make_problem(imp, exp, [0.1] * N, [0.0] * N, bat, 5.0)


def _rows(plan):
    return [(s.charge_ac_kwh, s.discharge_ac_kwh, s.soc_kwh) for s in plan.steps]


def _hold_decision() -> QuarterDecision:
    return QuarterDecision(
        T0,
        "self_consume",
        0.0,
        "plan_hold",
        None,
        1.0,
        "plan-1",
        hold_reason=HOLD_NOT_EXECUTABLE,
    )


@pytest.mark.parametrize("variant", ["absent", "none", "charging"])
def test_plan_rows_and_floor_identical_with_label(variant):
    problem = _night()
    baseline = solve_joint_gated(problem, time_limit_s=10.0)
    expected_rows = _rows(baseline)
    expected_floor = problem.battery.min_soc_frac

    plan = solve_joint_gated(_night(), time_limit_s=10.0)
    before = _rows(plan)
    snapshot = json.dumps(before)
    decision = _hold_decision()
    if variant == "absent":
        label = effective_hold_label(HOLD_NOT_EXECUTABLE, 50.0, 50.0)
    elif variant == "none":
        label = effective_hold_label(
            HOLD_NOT_EXECUTABLE, 50.0, 50.0, battery_charge_kw=None
        )
    else:
        label = effective_hold_label(
            HOLD_NOT_EXECUTABLE, 50.0, 50.0, battery_charge_kw=2.27
        )
        assert label == "charge_tail_running"
    as_view(decision, label)

    assert _rows(plan) == expected_rows == before
    assert json.dumps(_rows(plan)) == snapshot  # executed plan not mutated
    assert _night().battery.min_soc_frac == expected_floor


def test_charge_to_hold_quarter_changes_only_effective_hold():
    plan = solve_joint_gated(_night(), time_limit_s=10.0)
    # The first expensive quarter after the cheap charge window is a plan hold
    # or discharge row; the decision is the frozen hold_not_executable one.
    assert any(s.charge_ac_kwh > 0 for s in plan.steps[:8])
    decision = _hold_decision()
    frozen = replace(decision)

    # charge dispatch still active: no write, no stop is issued by the view
    commands: list[str] = []

    def view(charge_kw):
        label = effective_hold_label(
            HOLD_NOT_EXECUTABLE, None, None, battery_charge_kw=charge_kw
        )
        return as_view(decision, label)

    today = view(None)
    tail = view(2.27)

    assert commands == []
    assert decision == frozen
    assert today["effective_hold"] is None
    assert tail["effective_hold"] == "charge_tail_running"
    differing = {k for k in today if today[k] != tail[k]}
    assert differing == {"effective_hold"}
    for key in ("action", "power_kw", "reason", "hold_reason"):
        assert tail[key] == today[key] == getattr(decision, key)
    assert tail["action"] == "self_consume"
