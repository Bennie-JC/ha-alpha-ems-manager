"""Option ``learning_skip_infeasible_plan_days`` (#5200): night fixture, absent vs off.

With the option absent or at its default (off) the learned state and the
evidence rows are the same even when the stored decision-day row says the plan
was infeasible, and a synthetic night plan (battery charge/discharge/hold rows,
end SoC, reserve) is identical: the gate only chooses learning evidence and
never reaches the optimizer.
"""

from __future__ import annotations

from custom_components.alpha_ems_manager.const import (
    CONF_LEARNING_SKIP_INFEASIBLE_PLAN_DAYS,
    DEFAULT_LEARNING_SKIP_INFEASIBLE_PLAN_DAYS,
)
from custom_components.alpha_ems_manager.ems.optimizer import Problem, solve_plan
from custom_components.alpha_ems_manager.ems_runtime import learned as learned_mod
from tests.ems.optimizer.test_natural_hold import INV, _battery
from tests.test_bias_evidence_flex import _all_regret, _flex_coord, _run_days
from tests.test_learning_infeasible_plan_gate import _flagged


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


def test_night_plan_and_learned_state_same_for_absent_and_default_off() -> None:
    assert DEFAULT_LEARNING_SKIP_INFEASIBLE_PLAN_DAYS is False
    absent = _flex_coord(_all_regret(8))
    default = _flex_coord(_all_regret(8))
    _flagged(default, 8, True, DEFAULT_LEARNING_SKIP_INFEASIBLE_PLAN_DAYS)
    assert CONF_LEARNING_SKIP_INFEASIBLE_PLAN_DAYS in default.entry.options
    plans = []
    for coord in (absent, default):
        _run_days(coord, 4)
        plans.append(_plan_rows(solve_plan(_night())))
    assert plans[0] == plans[1]
    assert learned_mod.bias_evidence_days(absent) == learned_mod.bias_evidence_days(
        default
    )
    assert absent.ems_learned.load == default.ems_learned.load
