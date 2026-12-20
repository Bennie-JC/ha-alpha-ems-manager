"""The export-limit shadow tally, fed by the live selector from a real problem.

Evidence only: no inverter write is involved. Synthetic data only.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import timedelta

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.execution.translate import (
    plan_to_quarter_rows,
)
from custom_components.alpha_ems_manager.ems.optimizer import solve_plan

from .test_ems_bridge import D_NOW, _net_snap, _problem

Q = timedelta(minutes=15)


def _solved(value: float, pv_kwh: float, soc_kwh: float = 10.0):
    """A real problem (battery full by default) with step 0 priced at ``value``."""
    problem = _problem(_net_snap(0.0, soc_kwh=soc_kwh, battery_capacity_kwh=10.0))
    export = list(problem.export_price)
    export[0] = value
    pv = list(problem.pv_kwh)
    pv[0] = pv_kwh
    problem = replace(problem, export_price=export, pv_kwh=pv)
    return problem, solve_plan(problem)


def _record(selector, problem, plan, anchor) -> None:
    selector.problem = problem
    selector._record_export_limit_shadow(plan, plan_to_quarter_rows(plan, anchor))


def test_empty_before_the_first_plan() -> None:
    assert ems_runner.LiveSelector().export_limit_shadow.as_dict() == {
        "would_apply": None,
        "reason": None,
        "day": None,
        "quarters": 0,
        "kwh": 0.0,
        "eur": 0.0,
    }


def test_a_limited_quarter_counts_kwh_and_eur_from_the_problem() -> None:
    problem, plan = _solved(-0.10, 1.0)
    assert "soc_max" in plan.steps[0].binding
    selector = ems_runner.LiveSelector()
    _record(selector, problem, plan, D_NOW)
    surplus = 1.0 - float(problem.load_kwh[0])
    out = selector.export_limit_shadow.as_dict()
    assert out["would_apply"] is True
    assert out["quarters"] == 1
    assert out["day"] == D_NOW.date().isoformat()
    assert out["kwh"] == round(surplus, 6)
    assert out["eur"] == round(0.10 * surplus, 6)
    json.dumps(out)


def test_a_positive_value_is_not_counted() -> None:
    problem, plan = _solved(0.05, 1.0)
    selector = ems_runner.LiveSelector()
    _record(selector, problem, plan, D_NOW)
    out = selector.export_limit_shadow.as_dict()
    assert (out["would_apply"], out["quarters"], out["kwh"]) == (False, 0, 0.0)
    assert out["reason"] == "export_value_not_negative"


def test_a_battery_with_room_absorbs_so_nothing_is_counted() -> None:
    problem, plan = _solved(-0.10, 1.0, soc_kwh=2.0)
    assert "soc_max" not in plan.steps[0].binding
    selector = ems_runner.LiveSelector()
    _record(selector, problem, plan, D_NOW)
    out = selector.export_limit_shadow.as_dict()
    assert (out["would_apply"], out["quarters"]) == (False, 0)
    assert out["reason"] == "battery_can_absorb"


def test_the_same_quarter_is_not_counted_twice() -> None:
    problem, plan = _solved(-0.10, 1.0)
    selector = ems_runner.LiveSelector()
    _record(selector, problem, plan, D_NOW)
    first = selector.export_limit_shadow.as_dict()
    _record(selector, problem, plan, D_NOW)
    assert selector.export_limit_shadow.as_dict() == first
    _record(selector, problem, plan, D_NOW + Q)
    assert selector.export_limit_shadow.as_dict()["quarters"] == 2


def test_a_day_change_resets_the_counters() -> None:
    problem, plan = _solved(-0.10, 1.0)
    selector = ems_runner.LiveSelector()
    _record(selector, problem, plan, D_NOW)
    _record(selector, problem, plan, D_NOW + Q)
    assert selector.export_limit_shadow.as_dict()["quarters"] == 2
    _record(selector, problem, plan, D_NOW + timedelta(hours=4))
    out = selector.export_limit_shadow.as_dict()
    assert out["quarters"] == 1
    assert out["day"] == (D_NOW + timedelta(hours=4)).date().isoformat()


def test_no_problem_leaves_the_tally_untouched() -> None:
    _, plan = _solved(-0.10, 1.0)
    selector = ems_runner.LiveSelector()
    selector.problem = None
    selector._record_export_limit_shadow(plan, plan_to_quarter_rows(plan, D_NOW))
    assert selector.export_limit_shadow.as_dict()["would_apply"] is None


def test_select_publishes_the_shadow_for_a_limited_quarter() -> None:
    """The runner path (``select``) feeds the tally, not only the helper."""
    from custom_components.alpha_ems_manager.const import STEERING_EMS_LP
    from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome

    problem, plan = _solved(-0.10, 1.0)
    assert "soc_max" in plan.steps[0].binding
    selector = ems_runner.LiveSelector()
    selector.problem = problem
    assert selector.export_limit_shadow.as_dict()["would_apply"] is None
    selector.select(STEERING_EMS_LP, PlannerOutcome(plan, "ok", 1.0, "quarter"), D_NOW)
    out = selector.export_limit_shadow.as_dict()
    assert out["would_apply"] is True
    assert out["quarters"] == 1
    assert out["kwh"] > 0
    assert out["eur"] > 0
