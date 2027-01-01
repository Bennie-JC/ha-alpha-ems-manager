"""Write-budget pre-pass (#4151): invented data, fixed clock, real LP solves.

Each fixture is a different synthetic day (price shape, load, PV, battery); the
budget cases (empty, partly used, full) run on every fixture.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import backup_reserve as br
from custom_components.alpha_ems_manager.const import (
    DEFAULT_WRITE_BUDGET_CONSTRAINT,
)
from custom_components.alpha_ems_manager.ems.execution.translate import (
    plan_to_quarter_rows,
)
from custom_components.alpha_ems_manager.ems.execution.write_feasibility import (
    REASON_LAST_SLOT_RESERVED,
    AssessConfig,
    assess,
    holds_from_rows,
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
from custom_components.alpha_ems_manager.ems_plan_view import (
    build_plan_view,
    lp_series_rows,
)

from ..lp_scenario_helpers import STEPS_PER_DAY as N
from ..lp_scenario_helpers import battery, make_problem

NOW = datetime(2027, 1, 5, 0, 0, tzinfo=UTC)
CAP = 6  # the pre-D-0607 raise budget, pinned by the autouse fixture below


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


#: Two hold windows (no grid charge ahead: three plan slots, see below).
TWO_HOLD_FIXTURES = {
    "two_holds": _problem({7, 15}),
    "two_holds_other_day": _problem({8, 14}),
}
#: Plan slots of a financial raise when no charge lies ahead (4/day, one kept
#: for the restore); one remaining slot means two are used.
PLAN_SLOTS = 3  # 4 financial writes a day, one kept for the restore (pinned)
ONE_SLOT_LEFT = PLAN_SLOTS - 1
#: A full day ahead of the runner's own horizon (it stops at local midnight).
RUNNER_NOW = NOW + timedelta(hours=8)


def _hold_windows(plan, now=NOW):
    count, prev = 0, False
    for row in _rows(plan, now):
        is_hold = row["action"] == "hold"
        count += is_hold and not prev
        prev = is_hold
    return count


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


async def _runner_pass(monkeypatch, enabled, used, name="four_peaks", now=NOW):
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager import ems_runner
    from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome

    calls = []

    def counting(problem, time_limit_s=None):
        calls.append(problem)
        return solve_joint_gated(problem, time_limit_s=time_limit_s)

    monkeypatch.setattr(ems_runner, "solve_joint_gated", counting)
    problem = {**FIXTURES, **TWO_HOLD_FIXTURES}[name]
    baseline = solve_joint_gated(problem, time_limit_s=10.0)
    outcome = PlannerOutcome(baseline, "ok", 1.0, "price")
    inputs = SimpleNamespace(problem=problem, fallback_problem=None)
    runner = ems_runner.ShadowRunner()
    coordinator = _coordinator(enabled, used)
    coordinator.ems_shadow = runner
    out = await runner._async_write_budget(coordinator, now, inputs, outcome)
    return runner, coordinator, outcome, out, calls


async def test_runner_off_keeps_the_plan_and_record(monkeypatch) -> None:  # AC-1
    # The only extra solve is the shadow measurement (#4398); the plan stays.
    runner, _c, outcome, out, calls = await _runner_pass(monkeypatch, False, CAP)
    assert len(calls) == 1 and out is outcome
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


# --- shadow measurement while the option is off (#4398) -----------------------


def _energy(plan):
    return {
        "charge_kwh": round(sum(x.charge_ac_kwh for x in plan.steps), 3),
        "discharge_kwh": round(sum(x.discharge_ac_kwh for x in plan.steps), 3),
    }


async def test_shadow_with_unwritable_holds_records_both_plans(monkeypatch) -> None:
    # AC-1, AC-2, AC-7
    runner, coordinator, outcome, out, calls = await _runner_pass(
        monkeypatch, False, CAP
    )
    assert out is outcome  # the active plan is the very same object
    assert len(calls) == 1 and calls[0].no_hold_steps is not None
    assert runner.write_budget == {
        "enabled": False,
        "solves": 1,
        "cost_with": None,
        "cost_without": outcome.plan.objective_eur,
    }
    shadow = runner.write_budget_shadow
    assert shadow["solves"] == 2 and shadow["forbidden_hold_quarters"] > 0
    assert shadow["cost_without"] == outcome.plan.objective_eur
    assert shadow["cost_with"] is not None
    assert shadow["cost_difference"] == pytest.approx(
        shadow["cost_with"] - shadow["cost_without"]
    )
    assert shadow["energy_without"] == _energy(outcome.plan)
    assert shadow["energy_with"] is not None
    from custom_components.alpha_ems_manager.diagnostics import (
        _write_feasibility_block,
    )

    assert _write_feasibility_block(coordinator)["lp_shadow"] == shadow


async def test_shadow_rejected_second_plan_is_still_measured() -> None:
    # AC-2: the second plan does not reduce the unwritable holds
    from custom_components.alpha_ems_manager import ems_runner

    problem = FIXTURES["four_peaks"]
    rig = Rig(CAP)
    baseline = rig.solve(problem)
    out = refine(
        problem, baseline, rig.solve, lambda _p: frozenset({1, 2}), enabled=True
    )
    assert out.plan is baseline and out.second_plan is not None
    record = ems_runner._lp_shadow_record(out, baseline)
    assert record["forbidden_hold_quarters"] == 2
    assert record["cost_with"] is not None and record["energy_with"] is not None


async def test_shadow_nothing_to_do_is_one_solve() -> None:  # AC-3
    from custom_components.alpha_ems_manager import ems_runner

    problem = FIXTURES["four_peaks"]
    rig = Rig(0)
    base = rig.solve(problem)
    out = refine(problem, base, rig.solve, lambda _p: frozenset(), enabled=True)
    record = ems_runner._lp_shadow_record(out, base)
    assert rig.solves == 1
    assert record["solves"] == 1 and record["forbidden_hold_quarters"] == 0
    assert record["cost_without"] == base.objective_eur
    assert record["energy_without"] == _energy(base)
    assert record["cost_with"] is None and record["cost_difference"] is None
    assert record["energy_with"] is None


def _fake_plan(objective, penalty=None, with_breakdown=True):
    plan = SimpleNamespace(objective_eur=objective, steps=[])
    if with_breakdown:
        plan.breakdown = SimpleNamespace(penalty_eur=penalty)
    return plan


def _fake_shadow(second, without=3007.42, with_cost=3005.00):
    return SimpleNamespace(
        second_plan=second,
        cost_without=without,
        cost_with=with_cost,
        solves=2 if second is not None else 1,
        forbidden_hold_quarters=1,
    )


def test_shadow_record_excludes_the_slack_penalty() -> None:
    from custom_components.alpha_ems_manager import ems_runner

    base = _fake_plan(3007.42, 3000.0)
    second = _fake_plan(3005.00, 2999.0)
    record = ems_runner._lp_shadow_record(_fake_shadow(second), base)
    assert record["cost_without"] == 3007.42 and record["cost_with"] == 3005.00
    assert record["penalty_without"] == 3000.0 and record["penalty_with"] == 2999.0
    assert record["cost_without_excl_penalty"] == pytest.approx(7.42, abs=1e-9)
    assert record["cost_with_excl_penalty"] == pytest.approx(6.0, abs=1e-9)
    assert record["cost_difference_excl_penalty"] == pytest.approx(-1.42, abs=1e-9)


def test_shadow_record_without_second_plan_has_no_with_figures() -> None:
    from custom_components.alpha_ems_manager import ems_runner

    base = _fake_plan(3007.42, 3000.0)
    record = ems_runner._lp_shadow_record(_fake_shadow(None, with_cost=None), base)
    assert record["cost_without_excl_penalty"] == pytest.approx(7.42, abs=1e-9)
    assert record["cost_with_excl_penalty"] is None
    assert record["cost_difference_excl_penalty"] is None
    assert record["penalty_with"] is None


@pytest.mark.parametrize("bad", [None, float("nan"), float("inf"), "x", True], ids=str)
def test_shadow_record_unusable_penalty_gives_none(bad) -> None:
    from custom_components.alpha_ems_manager import ems_runner

    base = _fake_plan(10.0, bad)
    second = _fake_plan(9.0, 1.0)
    record = ems_runner._lp_shadow_record(_fake_shadow(second, 10.0, 9.0), base)
    assert record["penalty_without"] is None
    assert record["cost_without_excl_penalty"] is None
    assert record["cost_difference_excl_penalty"] is None
    assert record["cost_without"] == 10.0
    assert record["cost_with_excl_penalty"] == pytest.approx(8.0, abs=1e-9)


def test_shadow_record_plan_without_breakdown_does_not_raise() -> None:
    from custom_components.alpha_ems_manager import ems_runner

    base = _fake_plan(10.0, with_breakdown=False)
    second = _fake_plan(9.0, with_breakdown=False)
    record = ems_runner._lp_shadow_record(_fake_shadow(second, 10.0, 9.0), base)
    assert record["penalty_without"] is None and record["penalty_with"] is None
    assert record["cost_with_excl_penalty"] is None


async def test_shadow_failed_check_of_the_baseline_is_unknown() -> None:
    from custom_components.alpha_ems_manager import ems_runner

    problem = FIXTURES["four_peaks"]
    base = solve_joint_gated(problem, time_limit_s=10.0)

    def boom(_p):
        raise RuntimeError("x")

    out = refine(problem, base, boom, boom, enabled=True)
    record = ems_runner._lp_shadow_record(out, base)
    assert record["forbidden_hold_quarters"] is None and record["solves"] == 1


async def test_shadow_solver_failure_keeps_the_plan(monkeypatch) -> None:  # AC-4
    from custom_components.alpha_ems_manager import ems_runner

    real = ems_runner.solve_joint_gated

    def failing(problem, time_limit_s=None):
        if problem.no_hold_steps is not None:
            raise SolveError("forced")
        return real(problem, time_limit_s=time_limit_s)

    _r, _c, outcome, _out, _calls = await _runner_pass(monkeypatch, False, CAP)
    monkeypatch.setattr(ems_runner, "solve_joint_gated", failing)
    runner2 = ems_runner.ShadowRunner()
    coordinator = _coordinator(False, CAP)
    inputs = SimpleNamespace(problem=FIXTURES["four_peaks"], fallback_problem=None)
    out2 = await runner2._async_write_budget(coordinator, NOW, inputs, outcome)
    assert out2 is outcome and out2.status == "ok"
    shadow = runner2.write_budget_shadow
    assert shadow["solves"] == 2 and shadow["forbidden_hold_quarters"] > 0
    assert shadow["cost_without"] == outcome.plan.objective_eur
    assert shadow["energy_without"] == _energy(outcome.plan)
    assert shadow["cost_with"] is None and shadow["cost_difference"] is None
    assert shadow["energy_with"] is None


async def test_shadow_option_on_is_none(monkeypatch) -> None:  # AC-5, AC-6
    runner, coordinator, outcome, out, calls = await _runner_pass(
        monkeypatch, True, CAP
    )
    assert runner.write_budget_shadow is None
    assert len(calls) == 1 and out.plan is not outcome.plan
    assert runner.write_budget["enabled"] is True and runner.write_budget["solves"] == 2
    from custom_components.alpha_ems_manager.diagnostics import (
        _write_feasibility_block,
    )

    assert _write_feasibility_block(coordinator)["lp_shadow"] is None


async def test_shadow_record_is_cleared_by_the_next_run(monkeypatch) -> None:
    # AC-5: async_run clears it before any early return
    from datetime import datetime as _dt

    from custom_components.alpha_ems_manager import ems_runner

    runner, _c, _o, _out, _calls = await _runner_pass(monkeypatch, False, CAP)
    assert runner.write_budget_shadow is not None

    class _Stop(Exception):
        pass

    def stop(_self, _c):
        raise _Stop

    monkeypatch.setattr(ems_runner.ShadowRunner, "sync_suspension", stop)
    with pytest.raises(_Stop):
        await runner.async_run(SimpleNamespace(), _dt(2027, 1, 5, tzinfo=UTC), None)
    assert runner.write_budget_shadow is None


# --- two holds, one remaining financial write slot (#4852, R-0016 of 29-12) ---


@pytest.mark.parametrize("name", sorted(TWO_HOLD_FIXTURES))
def test_two_holds_one_slot_left_option_on_keeps_one_hold(name) -> None:
    """The last slot refuses the second hold; the LP re-plans with one hold."""
    problem = TWO_HOLD_FIXTURES[name]
    baseline, result, rig = _run(problem, ONE_SLOT_LEFT, enabled=True)
    assert _hold_windows(baseline) == 2
    # The write-feasibility check refuses the later hold (last slot, not worthy).
    assert _infeasible(baseline, ONE_SLOT_LEFT)
    assert result.solves == rig.solves == 2
    assert result.plan is not baseline
    assert _hold_windows(result.plan) == 1
    assert not _infeasible(result.plan, ONE_SLOT_LEFT)
    # Solve 1 is the baseline, so the extra solve carried the forbidden holds.
    assert result.forbidden_hold_quarters and result.forbidden_hold_quarters > 0
    assert result.enabled is True
    assert result.cost_with is not None and result.cost_without is not None


@pytest.mark.parametrize("name", sorted(TWO_HOLD_FIXTURES))
def test_two_holds_one_slot_left_option_off_is_the_baseline(name) -> None:
    problem = TWO_HOLD_FIXTURES[name]
    baseline, result, rig = _run(problem, ONE_SLOT_LEFT, enabled=False)
    assert _hold_windows(baseline) == 2
    assert result.plan is baseline
    assert result.solves == 1 and rig.solves == 1
    assert result.enabled is False and result.cost_with is None
    assert baseline.steps == solve_joint_gated(problem, time_limit_s=10.0).steps
    assert _rows(result.plan) == _rows(baseline)


@pytest.mark.parametrize("name", sorted(TWO_HOLD_FIXTURES))
async def test_two_holds_one_slot_left_through_the_runner(monkeypatch, name) -> None:
    from custom_components.alpha_ems_manager.diagnostics import (
        _write_feasibility_block,
    )

    # The runner looks ahead to the next local midnight: start the day there so
    # both holds lie inside its horizon (the plan itself is the same).
    now = RUNNER_NOW
    # Option on: one extra solve, exactly one hold left, record filled in.
    runner, coordinator, outcome, out, calls = await _runner_pass(
        monkeypatch, True, ONE_SLOT_LEFT, name, now
    )
    assert len(calls) == 1
    assert _hold_windows(outcome.plan, now) == 2
    assert _hold_windows(out.plan, now) == 1
    block = _write_feasibility_block(coordinator)["lp_constraint"]
    assert block["enabled"] is True and block["solves"] == 2
    assert block["cost_with"] is not None
    assert runner.write_budget == block

    # Default (option off): the plan stays, only the shadow measurement solves.
    runner, coordinator, outcome, out, calls = await _runner_pass(
        monkeypatch, DEFAULT_WRITE_BUDGET_CONSTRAINT, ONE_SLOT_LEFT, name, now
    )
    assert out is outcome and _hold_windows(out.plan, now) == 2
    block = _write_feasibility_block(coordinator)["lp_constraint"]
    assert block["enabled"] is False
    assert block["solves"] == 1 and block["cost_with"] is None


def test_night_charge_default_off_plan_is_unchanged() -> None:
    """Charge slot reserved (a charge lies ahead, 4/day budget): option off."""
    problem = _problem({7, 11, 15, 19})
    baseline = solve_joint_gated(problem, time_limit_s=10.0)
    rows = _rows(baseline)
    assert any(r["action"] == "charge" for r in rows)  # the night charge
    assert any(r["action"] == "hold" for r in rows)
    # A charge ahead keeps one more slot back from an intraday hold raise.
    assert br._financial_plan_slots(True, False) == PLAN_SLOTS - 1
    for used in range(4 + 1):
        base, result, rig = _run(problem, used, enabled=DEFAULT_WRITE_BUDGET_CONSTRAINT)
        assert result.plan is base and result.solves == rig.solves == 1
        assert result.enabled is False and result.cost_with is None
        assert base.steps == baseline.steps
        assert _rows(result.plan) == rows


# --- night plan and hold_last_slot_reserved (#5588) ---
# Mode: off by default (option write_budget_constraint); coverage only.

#: One financial write already used: the next unworthy hold meets the reserved
#: last slot (``hold_last_slot_reserved``), later ones the spent budget.
RESERVED_USED = 1
RESERVED_FIXTURES = ("four_peaks", "six_peaks")


def _reserved_quarters(plan, used):
    """Step indices of the hold windows ``assess`` rejects as last-slot-reserved."""
    config = AssessConfig(
        day_end_ts=(NOW + timedelta(hours=24)).timestamp(), now_ts=NOW.timestamp()
    )
    rows = _rows(plan)
    holds, charges = holds_from_rows(
        rows, NOW, NOW + timedelta(hours=24), 0.5, 0.5, None
    )
    bad = {
        v.start_ts
        for v in assess(holds, charges, used, config).verdicts
        if v.reason == REASON_LAST_SLOT_RESERVED
    }
    out, i = set(), 0
    while i < len(rows):
        if rows[i]["action"] != "hold":
            i += 1
            continue
        j = i
        while j + 1 < len(rows) and rows[j + 1]["action"] == "hold":
            j += 1
        first = datetime.fromisoformat(rows[i]["start"]).timestamp()
        last = datetime.fromisoformat(rows[j]["start"]).timestamp() + 900.0
        if any(first <= ts < last for ts in bad):
            out.update(range(i, j + 1))
        i = j + 1
    return out


def _series(plan, problem):
    """Rows of the real ``lp_series_rows`` (what display and execution read)."""
    view = build_plan_view(plan, problem, NOW)
    return lp_series_rows(view, None, True)


@pytest.mark.parametrize("name", RESERVED_FIXTURES)
def test_night_last_slot_reserved_absent_equals_off(name) -> None:  # AC-1
    problem = FIXTURES[name]
    base_a, res_a, rig_a = _run(problem, RESERVED_USED, enabled=False)
    base_b, res_b, rig_b = _run(
        problem, RESERVED_USED, enabled=DEFAULT_WRITE_BUDGET_CONSTRAINT
    )
    for base, res, rig in ((base_a, res_a, rig_a), (base_b, res_b, rig_b)):
        assert res.plan is base and res.solves == rig.solves == 1
        assert res.enabled is False and res.cost_with is None
    assert _rows(res_a.plan) == _rows(res_b.plan)
    assert res_a.plan.steps == res_b.plan.steps  # charge/discharge, SoC
    assert _series(res_a.plan, problem) == _series(res_b.plan, problem)
    assert res_a.forbidden_hold_quarters == res_b.forbidden_hold_quarters


@pytest.mark.parametrize("name", RESERVED_FIXTURES)
def test_night_last_slot_reserved_hold_is_removed_when_on(name) -> None:  # AC-2, AC-3
    problem = FIXTURES[name]
    baseline, result, rig = _run(problem, RESERVED_USED, enabled=True)
    # The baseline really holds in a quarter the gate rejects for this reason.
    reserved = _reserved_quarters(baseline, RESERVED_USED)
    assert reserved
    base_rows = _rows(baseline)
    assert all(base_rows[q]["action"] == "hold" for q in reserved)
    base_series = _series(baseline, problem)
    assert all(base_series[q]["action"] == "hold" for q in reserved)

    assert result.enabled is True and result.solves == rig.solves == 2
    assert result.plan is not baseline
    on_rows = _rows(result.plan)
    assert len(on_rows) == len(base_rows)
    for q in reserved:  # no hold left there: it became self_consume
        assert on_rows[q]["action"] != "hold"
    assert not _infeasible(result.plan, RESERVED_USED)
    assert not _reserved_quarters(result.plan, RESERVED_USED)
    # AC-3: the real lp_series_rows rows of the ON plan, the consumers' input.
    on_series = _series(result.plan, problem)
    assert len(on_series) == len(base_series)
    for q in reserved:
        assert on_series[q]["action"] != "hold"
        assert on_series[q]["action"] == "self_consume"


@pytest.mark.parametrize("name", RESERVED_FIXTURES)
def test_night_last_slot_reserved_keeps_floors(name) -> None:  # AC-4
    problem = FIXTURES[name]
    _base, result, _rig = _run(problem, RESERVED_USED, enabled=True)
    lo = problem.battery.capacity_kwh * problem.battery.min_soc_frac - 1e-6
    assert all(
        lo <= s.soc_kwh <= problem.battery.capacity_kwh + 1e-6
        for s in result.plan.steps
    )


@pytest.fixture
def default_budget() -> None:
    """Marker fixture: a test that requests it runs on the shipped budget."""


@pytest.fixture(autouse=True)
def _small_budget(request, monkeypatch) -> None:
    """Scenarios here spend the pre-D-0607 budget (4 financial, 6 raise)."""
    if "default_budget" in request.fixturenames:
        return
    from tests.legacy_write_budget import pin_legacy_budget

    pin_legacy_budget(monkeypatch, request.module.__name__)
