"""Write-budget pre-pass: forbid holds the writer cannot carry out (invented data)."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import const, ems_runner
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.execution.write_budget_prepass import (
    hold_step_flags,
    infeasible_hold_steps,
    solve_with_write_budget,
)
from custom_components.alpha_ems_manager.ems.execution.write_feasibility import (
    AssessConfig,
    assess,
    holds_from_rows,
)
from custom_components.alpha_ems_manager.ems.optimizer import (
    Problem,
    SolveError,
    solve_plan,
)
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome

from ..integration.conftest import requires_solver

pytestmark = requires_solver

N = 16
ANCHOR = datetime(2027, 1, 5, 10, 0, tzinfo=UTC)
NOW = ANCHOR + timedelta(minutes=2)


def _problem(soc0: float = 2.0) -> Problem:
    """Cheap import first, dear later: the battery holds, then discharges."""
    return Problem(
        steps=N,
        step_h=0.25,
        import_price=[0.10] * 8 + [0.40] * 8,
        export_price=[0.0] * N,
        load_kwh=[0.3] * N,
        pv_kwh=[0.0] * N,
        battery=BatterySpec(
            capacity_kwh=10.0,
            min_soc_frac=0.1,
            max_soc_frac=0.9,
            bands=(EfficiencyBand(5.0, 0.95, 0.95),),
            standby_kw=0.04,
            wear_eur_per_dc_kwh=0.02,
        ),
        inverter=InverterSpec(max_ac_kw=20.0, curtail_supported=False),
        soc0_kwh=soc0,
    )


def _assess_with_budget(used: int):
    """The real ``assess`` over the plan rows with ``used`` of the writes spent.

    0 is a full budget, 6 (the daily raise cap) an empty one.
    """

    def fn(rows, now):
        horizon = 24 * 3600.0
        holds, charges = holds_from_rows(
            rows, now, now + timedelta(seconds=horizon), 1.0, 1.0
        )
        result = assess(
            holds,
            charges,
            used,
            AssessConfig(day_end_ts=now.timestamp() + horizon, now_ts=now.timestamp()),
        )
        return [v.start_ts for v in result.infeasible]

    return fn


def _shape(imp, load, pv, soc0) -> Problem:
    n = len(imp)
    return replace(
        _problem(soc0),
        steps=n,
        import_price=imp,
        export_price=[0.0] * n,
        load_kwh=load,
        pv_kwh=pv,
    )


#: Invented problem shapes: with holds (scarce battery) and without.
SHAPES = {
    "cheap_then_dear": _shape([0.1] * 8 + [0.4] * 8, [0.3] * 16, [0] * 16, 2.0),
    "zigzag": _shape([0.1, 0.4] * 8, [0.3] * 16, [0] * 16, 3.0),
    "two_valleys": _shape(([0.1] * 3 + [0.4] * 3) * 3, [0.3] * 18, [0] * 18, 2.5),
    "pv_midday": _shape(
        [0.1] * 4 + [0.2] * 8 + [0.5] * 4,
        [0.3] * 16,
        [0] * 4 + [0.5] * 8 + [0] * 4,
        2.0,
    ),
    "flat_no_holds": _shape([0.2] * 16, [0.3] * 16, [0] * 16, 6.0),
    "full_battery": _shape(
        [0.1] * 6 + [0.4] * 6 + [0.1] * 4, [0.3] * 16, [0] * 16, 8.0
    ),
}
USED = [0, 3, 6]  # full, half and empty daily write budget


class _Solver:
    def __init__(self, fail_second: bool = False) -> None:
        self.calls = 0
        self.fail_second = fail_second

    def __call__(self, problem: Problem):
        self.calls += 1
        if self.fail_second and self.calls > 1:
            raise SolveError("infeasible")
        return solve_plan(problem)


def _holds(plan, problem):
    return [i for i, f in enumerate(hold_step_flags(plan, problem, ANCHOR)) if f]


def _always_infeasible(rows, now):
    """Every hold window the plan shows is reported as not feasible."""
    holds, _ = holds_from_rows(rows, now, now + timedelta(hours=24), 1.0, 1.0)
    return [h.start_ts for h in holds]


def _never_infeasible(rows, now):
    return []


def test_baseline_plan_has_holds() -> None:
    problem = _problem()
    assert len(_holds(solve_plan(problem), problem)) >= 3


def test_nothing_infeasible_runs_one_solve_and_keeps_plan() -> None:
    problem = _problem()
    plan = solve_plan(problem)
    solver = _Solver()
    out, report = solve_with_write_budget(
        problem, plan, solver, ANCHOR, NOW, _never_infeasible
    )
    assert out is plan
    assert solver.calls == 0  # the baseline solve was the caller's: one in total
    assert report.solves == 1
    assert report.enabled is True
    assert report.cost_with == report.cost_without == plan.objective_eur


def test_infeasible_holds_are_forbidden_with_one_resolve() -> None:
    problem = _problem()
    plan = solve_plan(problem)
    solver = _Solver()
    out, report = solve_with_write_budget(
        problem, plan, solver, ANCHOR, NOW, _always_infeasible
    )
    assert solver.calls == 1
    assert report.solves == 2
    assert report.cost_without == pytest.approx(plan.objective_eur)
    assert report.cost_with == pytest.approx(out.objective_eur)
    # the constraint can only cost: forbidding holds never makes the plan cheaper
    assert report.cost_with >= report.cost_without - 1e-9
    # AC-2: the quarters of the holds the assessment reported are no longer holds
    reported = set(_holds(plan, problem))
    assert reported
    assert not reported & set(_holds(out, problem))


@pytest.mark.parametrize("used", USED)
@pytest.mark.parametrize("name", SHAPES)
def test_final_plan_has_no_infeasible_hold_in_every_fixture(name, used) -> None:
    problem = SHAPES[name]
    plan = solve_plan(problem)
    assess_fn = _assess_with_budget(used)
    solver = _Solver()
    out, report = solve_with_write_budget(problem, plan, solver, ANCHOR, NOW, assess_fn)
    assert out.status == "Optimal"
    assert 1 <= report.solves <= 2
    assert solver.calls == report.solves - 1
    assert infeasible_hold_steps(out, problem, ANCHOR, NOW, assess_fn) == []


@pytest.mark.parametrize("used", USED)
@pytest.mark.parametrize("name", SHAPES)
def test_failed_second_solve_keeps_baseline_in_every_fixture(name, used) -> None:
    problem = SHAPES[name]
    plan = solve_plan(problem)
    solver = _Solver(fail_second=True)
    solver.calls = 1
    out, report = solve_with_write_budget(
        problem, plan, solver, ANCHOR, NOW, _assess_with_budget(used)
    )
    assert out is plan
    assert report.solves <= 2
    assert report.cost_with is None or report.solves == 1


def test_failed_second_solve_keeps_the_baseline_plan() -> None:
    problem = _problem()
    plan = solve_plan(problem)
    solver = _Solver(fail_second=True)
    solver.calls = 1  # the next call is the failing one
    out, report = solve_with_write_budget(
        problem, plan, solver, ANCHOR, NOW, _always_infeasible
    )
    assert out is plan
    assert report.solves == 2
    assert report.cost_with is None
    assert report.cost_without == pytest.approx(plan.objective_eur)


def test_assessment_error_keeps_the_plan_with_one_solve() -> None:
    problem = _problem()
    plan = solve_plan(problem)

    def boom(rows, now):
        raise RuntimeError("assess")

    out, report = solve_with_write_budget(problem, plan, _Solver(), ANCHOR, NOW, boom)
    assert out is plan
    assert report.solves == 1


def test_forbidden_step_discharges_but_floors_and_other_steps_are_untouched() -> None:
    problem = _problem()
    plan = solve_plan(problem)
    held = _holds(plan, problem)[0]
    flags = tuple(i == held for i in range(N))
    forced = solve_plan(replace(problem, forbid_hold_steps=flags))
    assert forced.steps[held].discharge_ac_kwh >= 0.3 - 1e-6
    floor = problem.battery.capacity_kwh * problem.battery.min_soc_frac
    assert all(s.soc_kwh >= floor - 1e-6 for s in forced.steps)


def test_empty_battery_forbid_is_infeasible_or_capped_never_a_floor_breach() -> None:
    problem = _problem(soc0=1.0)  # at the 10 % floor: nothing to discharge
    plan = solve_plan(problem)
    flags = (True,) * N
    try:
        forced = solve_plan(replace(problem, forbid_hold_steps=flags))
    except SolveError:
        return
    floor = problem.battery.capacity_kwh * problem.battery.min_soc_frac
    assert all(s.soc_kwh >= floor - 1e-6 for s in forced.steps)
    assert plan.status == "Optimal"


def test_no_forbid_flags_changes_nothing() -> None:
    problem = _problem()
    base = solve_plan(problem)
    same = solve_plan(replace(problem, forbid_hold_steps=(False,) * N))
    none = solve_plan(replace(problem, forbid_hold_steps=None))
    assert same.objective_eur == pytest.approx(base.objective_eur)
    assert none.objective_eur == pytest.approx(base.objective_eur)
    assert [s.discharge_ac_kwh for s in same.steps] == pytest.approx(
        [s.discharge_ac_kwh for s in base.steps]
    )


# --- through the runner call site ---------------------------------------------


def _runner_run(enabled: bool, monkeypatch, assess_fn, problem=None):
    problem = problem if problem is not None else _problem()
    plan = solve_plan(problem)
    outcome = PlannerOutcome(plan, "ok", 1.0, "first")
    calls: list[Problem] = []

    def fake_solve(p, time_limit_s=None):
        calls.append(p)
        return solve_plan(p)

    monkeypatch.setattr(ems_runner, "solve_joint_gated", fake_solve)

    import custom_components.alpha_ems_manager.coordinator as coord_mod

    monkeypatch.setattr(
        coord_mod,
        "assess_plan_rows",
        lambda c, rows, now: SimpleNamespace(
            infeasible=[SimpleNamespace(start_ts=t) for t in assess_fn(rows, now)]
        ),
    )

    class _Hass:
        async def async_add_executor_job(self, fn, *a):
            return fn(*a)

    coordinator = SimpleNamespace(
        hass=_Hass(), config=SimpleNamespace(write_budget_constraint=enabled)
    )
    runner = ems_runner.ShadowRunner()
    inputs = SimpleNamespace(problem=problem)
    result = asyncio.run(runner._async_write_budget(coordinator, NOW, inputs, outcome))
    return runner, outcome, result, calls, problem


def test_runner_option_off_keeps_the_plan_and_runs_no_extra_solve(monkeypatch) -> None:
    runner, outcome, result, calls, _ = _runner_run(
        False, monkeypatch, _always_infeasible
    )
    assert result is outcome
    assert calls == []
    assert runner.write_budget_lp == {
        "enabled": False,
        "solves": 1,
        "cost_with": None,
        "cost_without": outcome.plan.objective_eur,
    }


def test_runner_option_on_resolves_once_and_reports(monkeypatch) -> None:
    runner, outcome, result, calls, problem = _runner_run(
        True, monkeypatch, _always_infeasible
    )
    assert len(calls) == 1
    assert calls[0].forbid_hold_steps is not None
    assert result.plan is not outcome.plan
    assert not set(_holds(outcome.plan, problem)) & set(_holds(result.plan, problem))
    report = runner.write_budget_lp
    assert set(report) == {"enabled", "solves", "cost_with", "cost_without"}
    assert report["enabled"] is True and 1 <= report["solves"] <= 2
    assert report["cost_with"] is not None


def test_runner_option_on_nothing_infeasible_is_one_solve(monkeypatch) -> None:
    runner, outcome, result, calls, _ = _runner_run(
        True, monkeypatch, _never_infeasible
    )
    assert result.plan is outcome.plan and calls == []
    assert runner.write_budget_lp["solves"] == 1


# --- default stays off ---------------------------------------------------------


def test_default_is_off_and_never_switched_on() -> None:
    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    assert const.DEFAULT_WRITE_BUDGET_CONSTRAINT is False
    entry = SimpleNamespace(data={}, options={})
    assert SourceConfig.from_entry(entry).write_budget_constraint is False
    on = SimpleNamespace(data={}, options={"write_budget_constraint": True})
    assert SourceConfig.from_entry(on).write_budget_constraint is True


@pytest.mark.parametrize("name", SHAPES)
def test_runner_option_off_is_the_plain_plan_in_every_fixture(name, monkeypatch):
    """AC-1: off means the planner's own plan, no extra solve, ``cost_with`` None."""
    problem = SHAPES[name]
    runner, outcome, result, calls, _ = _runner_run(
        False, monkeypatch, _assess_with_budget(6), problem
    )
    assert result is outcome and calls == []
    plain = ems_runner.solve_joint_gated(problem, time_limit_s=10.0)
    assert [
        (s.charge_ac_kwh, s.discharge_ac_kwh, s.import_kwh) for s in result.plan.steps
    ] == [(s.charge_ac_kwh, s.discharge_ac_kwh, s.import_kwh) for s in plain.steps]
    report = runner.write_budget_lp
    assert report["enabled"] is False and report["solves"] == 1
    assert report["cost_with"] is None


@pytest.mark.parametrize("used", USED)
@pytest.mark.parametrize("name", SHAPES)
@pytest.mark.parametrize("enabled", [False, True])
def test_runner_lp_constraint_report_in_every_fixture(name, used, enabled, monkeypatch):
    """AC-2 and AC-4 through the runner: report keys, solves, no infeasible hold."""
    problem = SHAPES[name]
    assess_fn = _assess_with_budget(used)
    runner, outcome, result, calls, _ = _runner_run(
        enabled, monkeypatch, assess_fn, problem
    )
    report = runner.write_budget_lp
    assert set(report) == {"enabled", "solves", "cost_with", "cost_without"}
    assert report["enabled"] is enabled
    assert 1 <= report["solves"] <= 2
    assert report["cost_without"] == pytest.approx(outcome.plan.objective_eur)
    if not enabled:
        assert report["cost_with"] is None and report["solves"] == 1
        return
    assert report["solves"] == 1 + len(calls)
    assert report["cost_with"] is not None
    assert infeasible_hold_steps(result.plan, problem, ANCHOR, NOW, assess_fn) == []
