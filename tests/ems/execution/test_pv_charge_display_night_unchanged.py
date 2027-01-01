"""Night fixture: the PV-charge display mapping leaves the executed plan alone (#5483).

Mode: display only, no option. The rows and the commands execution derives
from them are compared with a fixed expectation and with a deep copy taken
before the display helper ran.
"""

from __future__ import annotations

import copy
from datetime import UTC, datetime

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager import sensor as s
from custom_components.alpha_ems_manager.ems.execution import translate as t
from custom_components.alpha_ems_manager.ems.optimizer.result import (
    ObjectiveBreakdown,
    PlanResult,
    StepPlan,
)
from custom_components.alpha_ems_manager.execution import admit_plan, parse_target

ANCHOR = datetime(2026, 12, 9, 22, 0, tzinfo=UTC)

# (import, charge, pv): night with a grid charge, a PV-sourced charge row
# (not steerable), a hold and a self-consume quarter.
NIGHT = [
    (1.2, 0.6, 0.0),
    (1.2, 0.6, 0.0),
    (0.8, 0.5, 1.0),
    (0.3, 0.0, 0.0),
]


def _plan() -> PlanResult:
    steps = [
        StepPlan(i, imp, 0.0, ch, 0.0, pv, 0.0, 0.0, 5.0, 0.0)
        for i, (imp, ch, pv) in enumerate(NIGHT)
    ]
    steps[3] = StepPlan(3, 0.0, 0.0, 0.0, 0.4, 0.0, 0.0, 0.0, 5.0, 0.0)
    return PlanResult(
        "optimal", 0.0, ObjectiveBreakdown(0, 0, 0, 0, 0, 0), tuple(steps), 5.0, 0, 0
    )


def _commands(rows):
    target = b.rows_to_target_dict(rows, plan_id="p", issued_at=ANCHOR)
    admitted = admit_plan(parse_target(target), run=None, now=ANCHOR)
    assert admitted is not None
    return [
        (r.battery_kwh, r.grid_authorised_kwh, r.executable) for r in admitted.rows
    ], target


def test_night_rows_and_commands_unchanged_by_display_helper():
    rows = t.plan_to_quarter_rows(_plan(), ANCHOR)
    before = copy.deepcopy(rows)
    commands_before, target_before = _commands(rows)

    shown = [s._display_row_action(r) for r in rows]

    # Fixed expectation: the stored row actions and reasons.
    assert [r.action for r in rows] == ["charge", "charge", "charge", "self_consume"]
    assert [r.not_executable for r in rows] == [
        None,
        None,
        "pv_charge_not_steerable",
        "lp_self_consume",
    ]
    # The display maps only the PV-only charge row.
    assert shown == ["charge", "charge", "hold", "self_consume"]
    # Rows are untouched and equal to the deep copy.
    assert rows == before
    assert [(r.action, r.not_executable) for r in rows] == [
        (r.action, r.not_executable) for r in before
    ]
    # Execution output is identical with and without the display helper.
    commands_after, target_after = _commands(rows)
    assert commands_after == commands_before
    assert target_after == target_before
    assert commands_before[2][2] is False  # the PV row still has no command
    assert commands_before[0][2] is True and commands_before[1][2] is True
