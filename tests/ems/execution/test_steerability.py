"""Shadow count of non-steerable quarters: invented plans only."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import patch

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.execution import steerability as sm
from custom_components.alpha_ems_manager.ems.execution.executability import (
    PlanLimits,
    ViolationCode,
)
from custom_components.alpha_ems_manager.ems.execution.translate import (
    plan_to_quarter_rows,
)
from custom_components.alpha_ems_manager.ems.optimizer.result import (
    ObjectiveBreakdown,
    PlanResult,
    StepPlan,
)
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

pytestmark = pytest.mark.usefixtures("confirmed_tariffs")

NOW = datetime(2026, 12, 9, 10, 7, tzinfo=UTC)
LIMITS = PlanLimits(
    max_charge_kw=4.0,
    max_discharge_kw=4.0,
    soc_min_kwh=1.0,
    soc_max_kwh=9.0,
    max_ac_kw=5.0,
    max_export_kw=None,
)


def step(i, imp=0.0, exp=0.0, ch=0.0, dis=0.0, soc=5.0):
    return StepPlan(i, imp, exp, ch, dis, 0.0, 0.0, 0.0, soc, 0.0)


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


def mixed_plan():
    return plan(
        step(0, dis=0.5),
        step(1, dis=0.5),
        step(2, imp=0.01, ch=0.01),
        step(3, imp=1.0, ch=0.9),
    )


def test_counts_per_reason_and_one_steerable_quarter():
    p = mixed_plan()
    rows = plan_to_quarter_rows(p, NOW)
    stats = sm.count_non_steerable(p, rows, LIMITS, NOW)
    assert stats.total_quarters == 4
    assert stats.steerable_quarters == 1
    assert stats.not_executable_by_reason == {
        "lp_self_consume": 2,
        "below_minimum_delivery": 1,
    }
    assert stats.violations_by_code == {}
    assert stats.non_steerable_share == 0.75


def test_violation_counted_per_code_and_removes_steerable():
    p = plan(step(0, imp=5.0, ch=5.0), step(1, imp=1.0, ch=0.9, soc=12.0))
    rows = plan_to_quarter_rows(p, NOW)
    stats = sm.count_non_steerable(p, rows, LIMITS, NOW)
    assert stats.violations_by_code == {
        ViolationCode.BATTERY_CHARGE_LIMIT.value: 1,
        ViolationCode.SOC_WINDOW.value: 1,
    }
    assert stats.steerable_quarters == 0


def test_no_limits_skips_violations():
    p = plan(step(0, imp=5.0, ch=5.0))
    stats = sm.count_non_steerable(p, plan_to_quarter_rows(p, NOW), None, NOW)
    assert stats.violations_by_code == {} and stats.steerable_quarters == 1


def test_violation_on_a_dropped_step_is_not_counted():
    p = plan(step(0, imp=5.0, ch=5.0), step(1, imp=1.0, ch=0.9))
    rows = plan_to_quarter_rows(p, NOW)[1:]
    stats = sm.count_non_steerable(p, rows, LIMITS, NOW)
    assert stats.violations_by_code == {} and stats.total_quarters == 1


def test_as_dict_holds_only_numbers_and_enum_keys():
    p = mixed_plan()
    d = sm.count_non_steerable(p, plan_to_quarter_rows(p, NOW), LIMITS, NOW).as_dict()
    assert d["non_steerable_quarters"] == 3
    for k, v in d.items():
        assert isinstance(v, (int, float, dict)), k
        if isinstance(v, dict):
            assert all(isinstance(n, int) for n in v.values())


def _outcome(p):
    return PlannerOutcome(plan=p, status="ok", solve_ms=5.0, trigger="x")


def test_failure_in_counting_is_swallowed_and_targets_are_identical():
    p = mixed_plan()
    with_stats = ems_runner.LiveSelector()
    base = with_stats.select("ems_lp", _outcome(p), NOW)
    assert with_stats.non_steerable is not None
    broken = ems_runner.LiveSelector()
    with patch.object(ems_runner, "count_non_steerable", side_effect=RuntimeError):
        out = broken.select("ems_lp", _outcome(p), NOW)
    assert broken.non_steerable is None
    assert out == base
    assert broken.source == with_stats.source == "lp"


def test_runner_diagnostics_block_after_select():
    selector = ems_runner.LiveSelector()
    selector.plan_limits = LIMITS
    selector.select("ems_lp", _outcome(mixed_plan()), NOW)
    runner = ems_runner.ShadowRunner()
    runner.last_outcome = _outcome(None)
    assert runner.diagnostics()["non_steerable"] is None
    runner.non_steerable_source = selector
    block = runner.diagnostics()["non_steerable"]
    assert block["total_quarters"] == 4 and block["steerable_quarters"] == 1


def test_hold_reason_is_counted_apart_and_does_not_make_a_row_non_steerable() -> None:
    """#3276: a floor-held quarter keeps its cause but is steerable."""
    from dataclasses import replace

    p = plan(step(0), step(1))
    rows = plan_to_quarter_rows(p, NOW)
    rows = (
        replace(rows[0], not_executable=None, hold_reason="hold_not_executable"),
        replace(
            rows[1],
            not_executable="hold_not_executable",
            hold_reason="hold_not_executable",
        ),
    )
    stats = sm.count_non_steerable(p, rows, None, NOW)
    assert stats.steerable_quarters == 1
    assert stats.not_executable_by_reason == {"hold_not_executable": 1}
    assert stats.hold_reason_by_reason == {"hold_not_executable": 2}
    assert stats.as_dict()["hold_reason_by_reason"] == {"hold_not_executable": 2}
