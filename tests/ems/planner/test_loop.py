"""Planner loop: triggers, debounce, timeout, errors and a real 192-step solve."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import (
    Problem,
    SolveError,
    SolveTimeout,
)
from custom_components.alpha_ems_manager.ems.planner.loop import (
    PlannerInputs,
    PlannerLoop,
    should_replan,
)

T0 = datetime(2026, 1, 1, 12, 0, 5, tzinfo=UTC)
BAT = BatterySpec(
    capacity_kwh=10.0,
    min_soc_frac=0.0,
    max_soc_frac=1.0,
    bands=(EfficiencyBand(5.0, 0.95, 0.95),),
    wear_eur_per_dc_kwh=0.02,
)


def _problem(n: int = 4) -> Problem:
    return Problem(
        steps=n,
        step_h=0.25,
        import_price=[0.1 + 0.4 * ((i // 8) % 2) for i in range(n)],
        export_price=[0.05] * n,
        load_kwh=[0.2] * n,
        pv_kwh=[0.0] * n,
        battery=BAT,
        inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        soc0_kwh=2.0,
    )


def _inputs(**kw) -> PlannerInputs:
    base = {
        "problem": _problem(),
        "soc_kwh": 2.0,
        "expected_soc_kwh": 2.0,
        "price_set_id": "a",
        "forecast_stamp": T0,
    }
    base.update(kw)
    return PlannerInputs(**base)


class Clock:
    def __init__(self, tick: float = 0.0) -> None:
        self.t, self.tick = 0.0, tick

    def __call__(self) -> float:
        value = self.t
        self.t += self.tick
        return value


def _loop(solve, tick=0.0, avail=True, limit=10.0):
    return PlannerLoop(solve, limit, Clock(tick), lambda: avail)


def _ok(problem, limit):
    return "PLAN"


def test_timeout_from_solver() -> None:
    def solve(p, limit):
        raise SolveTimeout("t")

    out = _loop(solve).step(T0, _inputs())
    assert (out.status, out.plan, out.trigger) == ("timeout", None, "initial")


def test_timeout_from_clock_safety_net() -> None:
    out = _loop(_ok, tick=20.0).step(T0, _inputs())
    assert (out.status, out.plan) == ("timeout", None)
    assert out.solve_ms == 20000.0


def test_solve_ms_is_clock_difference() -> None:
    out = _loop(_ok, tick=0.25).step(T0, _inputs())
    assert (out.status, out.solve_ms, out.plan) == ("ok", 250.0, "PLAN")


def test_infeasible_and_error() -> None:
    def infeasible(p, limit):
        raise SolveError("x")

    def boom(p, limit):
        raise KeyError("x")

    assert _loop(infeasible).step(T0, _inputs()).status == "infeasible"
    out = _loop(boom).step(T0, _inputs())
    assert (out.status, out.detail, out.plan) == ("error", "KeyError", None)


def test_no_solver_does_not_call_solve() -> None:
    calls = []
    out = _loop(lambda p, limit: calls.append(1), avail=False).step(T0, _inputs())
    assert (out.status, out.plan, calls) == ("no_solver", None, [])


def test_quarter_boundary_always_fires() -> None:
    loop = _loop(_ok)
    assert loop.step(T0, _inputs()).status == "ok"
    assert loop.step(T0 + timedelta(seconds=30), _inputs()).status == "idle"
    # 5 s after the first replan but across the 12:15 boundary: not debounced.
    loop = _loop(_ok)
    loop.step(T0.replace(minute=14, second=58), _inputs())
    out = loop.step(T0.replace(minute=15, second=2), _inputs())
    assert (out.status, out.trigger) == ("ok", "quarter")


@pytest.mark.parametrize(
    ("change", "trigger"),
    [
        ({"price_set_id": "b"}, "price_set"),
        ({"soc_kwh": 2.6}, "soc_deviation"),
        ({"forecast_stamp": T0 + timedelta(seconds=70)}, "forecast"),
    ],
)
def test_each_event_triggers(change, trigger) -> None:
    loop = _loop(_ok)
    loop.step(T0, _inputs())
    out = loop.step(T0 + timedelta(seconds=70), _inputs(**change))
    assert (out.status, out.trigger) == ("ok", trigger)


def test_small_soc_deviation_does_not_trigger() -> None:
    loop = _loop(_ok)
    loop.step(T0, _inputs())
    out = loop.step(T0 + timedelta(seconds=70), _inputs(soc_kwh=2.5))
    assert out.status == "idle"


def test_events_debounced_to_one_per_minute() -> None:
    loop = _loop(_ok)
    loop.step(T0, _inputs())
    first = loop.step(T0 + timedelta(seconds=61), _inputs(price_set_id="b"))
    second = loop.step(T0 + timedelta(seconds=91), _inputs(price_set_id="c"))
    third = loop.step(T0 + timedelta(seconds=122), _inputs(price_set_id="c"))
    assert [first.status, second.status, third.status] == ["ok", "idle", "ok"]


def test_should_replan_external_events() -> None:
    assert should_replan(T0, None, []) == "initial"


def test_192_quarter_fixture_solves_ok() -> None:
    pytest.importorskip("highspy")
    from custom_components.alpha_ems_manager.ems.optimizer import solve_plan

    out = PlannerLoop(lambda p, s: solve_plan(p, time_limit_s=s), 30.0).step(
        T0, _inputs(problem=_problem(192))
    )
    assert out.status == "ok"
    assert out.plan is not None and out.plan.status == "Optimal"


def test_real_time_limit_raises_timeout() -> None:
    pytest.importorskip("highspy")
    from custom_components.alpha_ems_manager.ems.optimizer import solve_plan

    out = PlannerLoop(lambda p, s: solve_plan(p, time_limit_s=s), 1e-9).step(
        T0, _inputs(problem=_problem(192))
    )
    assert (out.status, out.plan) == ("timeout", None)


def _stub_solve(timeouts_over: int, calls: list[int] | None = None):
    def solve(problem, limit):
        if calls is not None:
            calls.append(problem.steps)
        if problem.steps > timeouts_over:
            raise SolveTimeout("t")
        return f"PLAN{problem.steps}"

    return solve


def test_timeout_falls_back_to_the_short_problem() -> None:
    calls: list[int] = []
    out = _loop(_stub_solve(192, calls)).step(
        T0, _inputs(problem=_problem(384), fallback_problem=_problem(192))
    )
    assert (out.status, out.plan, out.horizon_fallback) == ("ok", "PLAN192", True)
    assert calls == [384, 192]


def test_fallback_is_not_used_without_a_timeout() -> None:
    calls: list[int] = []
    out = _loop(_stub_solve(10_000, calls)).step(
        T0, _inputs(problem=_problem(384), fallback_problem=_problem(192))
    )
    assert (out.status, out.plan, out.horizon_fallback) == ("ok", "PLAN384", False)
    assert calls == [384]


def test_double_timeout_stays_timeout() -> None:
    out = _loop(_stub_solve(0)).step(
        T0, _inputs(problem=_problem(384), fallback_problem=_problem(192))
    )
    assert (out.status, out.plan, out.horizon_fallback) == ("timeout", None, False)


def test_no_fallback_problem_is_unchanged() -> None:
    calls: list[int] = []
    out = _loop(_stub_solve(192, calls)).step(T0, _inputs(problem=_problem(384)))
    assert (out.status, out.plan, out.horizon_fallback) == ("timeout", None, False)
    assert calls == [384]


def test_fallback_elapsed_time_counts_the_last_solve_only() -> None:
    # Each clock read advances 20 s: the first solve alone would trip the 1.5x
    # check, the retry is judged on its own duration (also 20 s, so timeout).
    out = _loop(_stub_solve(192), tick=6.0).step(
        T0, _inputs(problem=_problem(384), fallback_problem=_problem(192))
    )
    assert (out.status, out.solve_ms, out.horizon_fallback) == ("ok", 6000.0, True)


def test_real_solver_times_out_long_and_solves_the_short_problem() -> None:
    pytest.importorskip("highspy")
    from custom_components.alpha_ems_manager.ems.optimizer import solve_plan

    def solve(problem, limit):
        return solve_plan(problem, time_limit_s=1e-9 if problem.steps > 192 else limit)

    out = PlannerLoop(solve, 30.0).step(
        T0, _inputs(problem=_problem(384), fallback_problem=_problem(192))
    )
    assert (out.status, out.horizon_fallback) == ("ok", True)
    assert out.plan is not None and out.plan.status == "Optimal"


def test_initial_trigger_stays_pending_until_a_solve_stored_a_plan() -> None:
    # A round without usable inputs never reaches the loop, so ``last`` stays
    # None and the first round with inputs solves at once, mid-quarter.
    assert should_replan(T0, None, []) == "initial"
    loop = _loop(_ok)
    later = T0 + timedelta(minutes=7)
    outcome = loop.step(later, _inputs())
    assert (outcome.status, outcome.trigger) == ("ok", "initial")
    assert loop.step(later + timedelta(seconds=30), _inputs()).status == "idle"


def test_debounced_event_requests_a_retry_after_the_remaining_wait() -> None:
    loop = _loop(_ok)
    loop.step(T0, _inputs())
    out = loop.step(T0 + timedelta(seconds=20), _inputs(price_set_id="b"))
    assert out.status == "idle"
    assert out.retry_after_s == pytest.approx(40.0)


def test_no_retry_request_without_events_or_outside_the_window() -> None:
    loop = _loop(_ok)
    assert loop.step(T0, _inputs()).retry_after_s is None
    assert loop.step(T0 + timedelta(seconds=20), _inputs()).retry_after_s is None
    solved = loop.step(T0 + timedelta(seconds=61), _inputs(price_set_id="b"))
    assert (solved.status, solved.retry_after_s) == ("ok", None)


def test_quarter_tick_and_initial_carry_no_retry_request() -> None:
    loop = _loop(_ok)
    first = loop.step(T0, _inputs())
    quarter = loop.step(T0 + timedelta(minutes=15), _inputs(price_set_id="b"))
    assert (first.trigger, first.retry_after_s) == ("initial", None)
    assert (quarter.trigger, quarter.retry_after_s) == ("quarter", None)
