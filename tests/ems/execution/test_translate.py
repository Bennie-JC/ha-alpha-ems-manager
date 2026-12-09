from __future__ import annotations

from datetime import UTC, datetime, timedelta

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager.dispatch import mode_for
from custom_components.alpha_ems_manager.ems.execution import translate as t
from custom_components.alpha_ems_manager.ems.optimizer.result import (
    ObjectiveBreakdown,
    PlanResult,
    StepPlan,
)
from custom_components.alpha_ems_manager.execution import admit_plan, parse_target

NOW = datetime(2026, 12, 9, 10, 7, tzinfo=UTC)


def step(i, imp=0.0, exp=0.0, ch=0.0, dis=0.0, curt=0.0):
    return StepPlan(i, imp, exp, ch, dis, 0.0, curt, 0.0, 5.0, 0.0)


def plan(*steps):
    return PlanResult(
        "optimal",
        0.0,
        ObjectiveBreakdown(0, 0, 0, 0, 0, 0),
        tuple(steps),
        5.0,
        0.0,
        0.0,
    )


def test_charge_row_admitted_and_mode_two():
    rows = t.plan_to_quarter_rows(plan(step(0, imp=1.0, ch=0.9)), NOW)
    assert rows[0].start == datetime(2026, 12, 9, 10, 0, tzinfo=UTC)
    assert rows[0].not_executable is None
    d = b.rows_to_target_dict(rows, plan_id="p1", issued_at=NOW)
    target = parse_target(d)
    assert target is not None
    admitted = admit_plan(target, run=None, now=NOW)
    assert admitted is not None and admitted.rows[0].executable
    assert admitted.rows[0].battery_kwh == 0.9
    choice = mode_for(rows[0].action, signed_power_kw=-admitted.rows[0].desired_grid_kw)
    assert choice.mode == 2 and choice.executable is True


def test_unsupported_and_sub_minimum_rows():
    rows = t.plan_to_quarter_rows(
        plan(
            step(0, dis=1.0),
            step(1, exp=1.0),
            step(2, curt=0.5),
            step(3, imp=0.02, ch=0.02),
            step(4),
        ),
        NOW,
    )
    assert [r.not_executable for r in rows] == [
        t.NOT_SUPPORTED,
        t.NOT_SUPPORTED,
        t.NOT_SUPPORTED,
        t.BELOW_MINIMUM,
        t.NO_CHARGE,
    ]
    assert rows[1].start == rows[0].start + timedelta(minutes=15)
    assert all(
        mode_for(r.action, signed_power_kw=-1.0).executable is False
        for r in rows
        if r.action != t.ACTION_CHARGE
    )
    assert b.rows_to_target_dict((), plan_id="x", issued_at=NOW) is None
    d = b.rows_to_target_dict(rows, plan_id="p", issued_at=NOW)
    assert d["battery_target_kwh"] == 0.0
    assert not any(r.executable for r in parse_target(d).quarter_schedule)
