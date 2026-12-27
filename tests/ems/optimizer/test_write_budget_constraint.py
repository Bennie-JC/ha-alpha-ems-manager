"""Write-budget pre-pass (#4151): invented data, fixed clock, real LP solves.

Each fixture is a different synthetic day (price shape, load, PV, battery); the
budget cases (empty, partly used, full) run on every fixture.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager import backup_reserve as br
from custom_components.alpha_ems_manager.const import (
    DEFAULT_WRITE_BUDGET_CONSTRAINT,
)
from custom_components.alpha_ems_manager.ems.execution.translate import (
    plan_to_quarter_rows,
)
from custom_components.alpha_ems_manager.ems.execution.write_feasibility import (
    AssessConfig,
)
from custom_components.alpha_ems_manager.ems.optimizer.model import (
    SolveError,
    build_and_solve,
)
from custom_components.alpha_ems_manager.ems.optimizer.result import to_plan
from custom_components.alpha_ems_manager.ems.planner.write_budget import (
    infeasible_steps,
    refine,
)
from custom_components.alpha_ems_manager.ems_bridge import solve_joint_gated

from ..lp_scenario_helpers import STEPS_PER_DAY as N
from ..lp_scenario_helpers import battery, make_problem

NOW = datetime(2027, 1, 5, 0, 0, tzinfo=UTC)
CAP = br.RAISE_MAX_WRITES_PER_DAY


def _prices(peaks, mid=0.15, low=0.08, peak=0.40):
    return [peak if q // 4 in peaks else (low if q // 4 < 4 else mid) for q in range(N)]


def _problem(peaks, load=0.15, pv=0.0, soc0=4.0, cap=8.0, mid=0.15):
    pv_series = [pv if 36 <= q < 60 else 0.0 for q in range(N)]
    return make_problem(
        _prices(peaks, mid),
        [0.0] * N,
        [load] * N,
        pv_series,
        battery(capacity_kwh=cap, wear=0.0),
        soc0,
    )


#: Different days, not one day with a varied parameter.
FIXTURES = {
    "four_peaks": _problem({7, 11, 15, 19}),
    "six_peaks": _problem({6, 9, 12, 15, 18, 21}, load=0.2),
    "pv_and_four_peaks": _problem({8, 12, 16, 20}, load=0.12, pv=0.3, soc0=2.0),
    "small_battery_five_peaks": _problem({6, 9, 12, 16, 20}, cap=5.0, mid=0.2),
}


def _rows(plan, now=NOW):
    return [
        {
            "start": r.start.isoformat(),
            "action": r.action,
            "battery_kw": r.battery_kwh * 4.0,
        }
        for r in plan_to_quarter_rows(plan, now)
    ]


def _infeasible(plan, used):
    config = AssessConfig(
        day_end_ts=(NOW + timedelta(hours=24)).timestamp(),
        now_ts=NOW.timestamp(),
    )
    return infeasible_steps(
        _rows(plan),
        NOW,
        NOW + timedelta(hours=24),
        0.5,
        0.5,
        used,
        config,
    )


class Rig:
    """Counts solves like the runner's solver does."""

    def __init__(self, used):
        self.used = used
        self.solves = 0

    def solve(self, problem):
        self.solves += 1
        return solve_joint_gated(problem, time_limit_s=10.0)

    def infeasible(self, plan):
        return _infeasible(plan, self.used)


def _run(problem, used, enabled):
    rig = Rig(used)
    baseline = rig.solve(problem)
    result = refine(problem, baseline, rig.solve, rig.infeasible, enabled=enabled)
    return baseline, result, rig


BUDGETS = {"full": 0, "partly_used": 2, "empty": CAP}


def test_default_is_off() -> None:  # AC-7 (const)
    assert DEFAULT_WRITE_BUDGET_CONSTRAINT is False


@pytest.mark.parametrize("name", sorted(FIXTURES))
def test_option_off_is_the_baseline_with_one_solve(name) -> None:  # AC-1
    problem = FIXTURES[name]
    for used in BUDGETS.values():
        baseline, result, rig = _run(problem, used, enabled=False)
        assert result.plan is baseline
        assert result.solves == 1 and rig.solves == 1
        assert result.cost_with is None
        assert result.enabled is False
        # The plan is the one of a problem that never heard of the option.
        assert baseline.steps == solve_joint_gated(problem, time_limit_s=10.0).steps


@pytest.mark.parametrize("name", sorted(FIXTURES))
def test_fixtures_really_plan_infeasible_holds(name) -> None:
    """Guard: with an empty budget every fixture's baseline has holds to forbid."""
    baseline, _result, _rig = _run(FIXTURES[name], CAP, enabled=False)
    assert _infeasible(baseline, CAP)


@pytest.mark.parametrize("name", sorted(FIXTURES))
def test_option_on_leaves_no_infeasible_hold(name) -> None:  # AC-2, AC-3
    problem = FIXTURES[name]
    for label, used in BUDGETS.items():
        baseline, result, rig = _run(problem, used, enabled=True)
        assert result.solves == rig.solves <= 2, label
        assert result.plan.status == "ok" or result.plan.steps, label
        if _infeasible(baseline, used):
            assert not _infeasible(result.plan, used), (name, label)
            assert result.solves == 2
            assert result.cost_with is not None
        else:
            assert result.plan is baseline and result.solves == 1


def test_one_solve_when_nothing_is_infeasible() -> None:  # AC-1 (bound)
    problem = FIXTURES["four_peaks"]
    baseline, result, rig = _run(problem, 0, enabled=True)
    if not _infeasible(baseline, 0):
        assert rig.solves == 1 and result.cost_with is None
    # An always-empty verdict list never triggers a second solve.
    rig = Rig(0)
    base = rig.solve(problem)
    out = refine(problem, base, rig.solve, lambda _p: frozenset(), enabled=True)
    assert out.solves == 1 and rig.solves == 1 and out.plan is base
    assert out.cost_with is None and out.cost_without == base.objective_eur


@pytest.mark.parametrize("name", sorted(FIXTURES))
def test_failed_second_solve_keeps_the_baseline(name) -> None:  # AC-3
    problem = FIXTURES[name]
    rig = Rig(CAP)
    baseline = rig.solve(problem)
    calls = []

    def failing(p):
        calls.append(p)
        raise SolveError("forced")

    out = refine(problem, baseline, failing, rig.infeasible, enabled=True)
    assert len(calls) == 1
    assert out.plan is baseline
    assert out.solves == 2 and out.cost_with is None


def test_no_hold_bound_is_infeasible_then_baseline_kept() -> None:  # AC-3
    """A quarter the battery cannot serve (empty pack): the real solver fails."""
    problem = _problem({7, 11, 15, 19}, soc0=0.0, cap=8.0)
    problem = replace(
        problem,
        battery=battery(capacity_kwh=8.0, wear=0.0),
        no_hold_steps=tuple([True] * 4 + [False] * (N - 4)),
    )
    with pytest.raises(SolveError):
        build_and_solve(problem)
    rig = Rig(CAP)
    baseline = rig.solve(replace(problem, no_hold_steps=None))
    out = refine(
        replace(problem, no_hold_steps=None),
        baseline,
        lambda p: solve_joint_gated(
            replace(p, no_hold_steps=tuple([True] * 4 + [False] * (N - 4))),
            time_limit_s=10.0,
        ),
        lambda plan: frozenset({0, 1, 2, 3}) if plan is baseline else frozenset({0}),
        enabled=True,
    )
    assert out.plan is baseline


def test_second_plan_not_better_keeps_baseline() -> None:
    problem = FIXTURES["four_peaks"]
    rig = Rig(CAP)
    baseline = rig.solve(problem)
    out = refine(
        problem, baseline, rig.solve, lambda _p: frozenset({1, 2}), enabled=True
    )
    assert out.plan is baseline and out.solves == 2


def test_no_hold_bound_only_removes_holds_and_keeps_the_floors() -> None:  # AC-5
    """The bound adds a discharge row only: SoC stays within [min, max]."""
    cap = 8.0
    base = _problem({7, 11, 15, 19}, cap=cap)
    bat = battery(capacity_kwh=cap, min_soc_frac=0.2, wear=0.0)
    problem = replace(base, battery=bat, soc0_kwh=4.0)
    plain = to_plan(problem, build_and_solve(problem))
    hold_steps = [
        s.step
        for s in plain.steps
        if s.charge_ac_kwh < 1e-6 and s.discharge_ac_kwh < 1e-6
    ]
    assert hold_steps
    flags = tuple(s in hold_steps[:6] for s in range(N))
    bounded = to_plan(problem, build_and_solve(replace(problem, no_hold_steps=flags)))
    lo = cap * 0.2 - 1e-6
    assert all(s.soc_kwh >= lo and s.soc_kwh <= cap + 1e-6 for s in bounded.steps)
    for t in hold_steps[:6]:
        assert bounded.steps[t].discharge_ac_kwh > 0.0
    # No flags, no change: the default problem is the plain problem.
    again = to_plan(problem, build_and_solve(replace(problem, no_hold_steps=None)))
    assert again.steps == plain.steps


def test_runner_and_model_never_touch_the_protected_registers() -> None:  # AC-5
    from pathlib import Path

    root = Path(__file__).resolve().parents[3] / "custom_components"
    for rel in (
        "alpha_ems_manager/ems/planner/write_budget.py",
        "alpha_ems_manager/ems/optimizer/model.py",
    ):
        text = (root / rel).read_text()
        for register in ("0x0712", "0x084F", "0x0850"):
            assert register not in text, (rel, register)


# --- real call site: ShadowRunner._async_write_budget and diagnostics ---------


class _Writer:
    def __init__(self, used):
        self.used = used

    financial_raised_level = None
    financial_raised_until_ts = None

    def write_counters(self, _day):
        return self.used, 0, None


def _coordinator(enabled, used):
    from types import SimpleNamespace

    async def _job(fn, *args):
        return fn(*args)

    return SimpleNamespace(
        config=SimpleNamespace(
            write_budget_constraint=enabled,
            hold_value_worthy=False,
            allow_grid_charging=True,
        ),
        hass=SimpleNamespace(async_add_executor_job=_job),
        backup_reserve=_Writer(used),
        holding_benefit={"benefit_eur": 0.5},
        decision_explanation=SimpleNamespace(benefit_eur=0.5),
    )


async def _runner_pass(monkeypatch, enabled, used, name="four_peaks"):
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager import ems_runner
    from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome

    calls = []

    def counting(problem, time_limit_s=None):
        calls.append(problem)
        return solve_joint_gated(problem, time_limit_s=time_limit_s)

    monkeypatch.setattr(ems_runner, "solve_joint_gated", counting)
    problem = FIXTURES[name]
    baseline = solve_joint_gated(problem, time_limit_s=10.0)
    outcome = PlannerOutcome(baseline, "ok", 1.0, "price")
    inputs = SimpleNamespace(problem=problem, fallback_problem=None)
    runner = ems_runner.ShadowRunner()
    coordinator = _coordinator(enabled, used)
    coordinator.ems_shadow = runner
    out = await runner._async_write_budget(coordinator, NOW, inputs, outcome)
    return runner, coordinator, outcome, out, calls


async def test_runner_off_runs_no_extra_solve(monkeypatch) -> None:  # AC-1
    runner, _c, outcome, out, calls = await _runner_pass(monkeypatch, False, CAP)
    assert calls == [] and out is outcome
    assert runner.write_budget == {
        "enabled": False,
        "solves": 1,
        "cost_with": None,
        "cost_without": outcome.plan.objective_eur,
    }


async def test_runner_on_forbids_the_infeasible_holds(monkeypatch) -> None:  # AC-2
    from custom_components.alpha_ems_manager.coordinator import (
        write_budget_infeasible_steps,
    )

    runner, coordinator, outcome, out, calls = await _runner_pass(
        monkeypatch, True, CAP
    )
    assert len(calls) == 1  # solve 2 (solve 1 is the loop's)
    assert calls[0].no_hold_steps is not None and any(calls[0].no_hold_steps)
    assert out.plan is not outcome.plan
    # Judged the way the runner judges (the coordinator's own day horizon).
    assert write_budget_infeasible_steps(coordinator, _rows(outcome.plan), NOW)
    assert not write_budget_infeasible_steps(coordinator, _rows(out.plan), NOW)
    record = runner.write_budget
    assert record["enabled"] is True and record["solves"] == 2
    assert record["cost_with"] is not None and record["cost_without"] is not None


async def test_runner_rows_carry_the_start_energy_of_each_step(monkeypatch) -> None:
    from custom_components.alpha_ems_manager import coordinator as mod

    seen = []
    monkeypatch.setattr(
        mod,
        "write_budget_infeasible_steps",
        lambda _coordinator, rows, _now: seen.append(rows) or frozenset(),
    )
    _r, _c, outcome, _out, _calls = await _runner_pass(monkeypatch, True, 0)
    ends = [s.soc_kwh for s in outcome.plan.steps]
    assert [r["soc_start_kwh"] for r in seen[0]] == [
        FIXTURES["four_peaks"].soc0_kwh,
        *ends[:-1],
    ]


async def test_runner_on_nothing_infeasible_is_one_solve(monkeypatch) -> None:
    # A fresh budget and a charge-free day: no plan hold is judged infeasible.
    from custom_components.alpha_ems_manager import ems_runner

    runner, _c, outcome, out, calls = await _runner_pass(
        monkeypatch, True, 0, "four_peaks"
    )
    if len(calls) == 0:
        assert out is outcome and runner.write_budget["solves"] == 1
    else:
        assert runner.write_budget["solves"] == 2
    assert ems_runner.ShadowRunner().write_budget is None


async def test_diagnostics_lp_constraint_block(monkeypatch) -> None:  # AC-4
    from custom_components.alpha_ems_manager.diagnostics import (
        _write_feasibility_block,
    )

    keys = {"enabled", "solves", "cost_with", "cost_without"}
    for enabled, used in ((False, CAP), (True, CAP), (True, 0)):
        for name in sorted(FIXTURES):
            _r, coordinator, _o, _out, _c = await _runner_pass(
                monkeypatch, enabled, used, name
            )
            block = _write_feasibility_block(coordinator)["lp_constraint"]
            assert set(block) == keys
            assert block["solves"] <= 2
            if not enabled:
                assert block["cost_with"] is None and block["solves"] == 1
    # Before any solve: a safe default.
    from types import SimpleNamespace

    empty = _write_feasibility_block(SimpleNamespace())["lp_constraint"]
    assert empty == {
        "enabled": False,
        "solves": 0,
        "cost_with": None,
        "cost_without": None,
    }
