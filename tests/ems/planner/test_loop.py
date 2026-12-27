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


# --- retry without the boiler after an infeasible solve (#4196) -----------------


def _boiler(n: int, **kw):
    from custom_components.alpha_ems_manager.ems.assets.boiler_buffer import (
        BoilerBufferLoad,
    )

    base = {
        "steps": n,
        "step_hours": 0.25,
        "power_max_kw": 2.0,
        "volume_l": 200.0,
        "t_min_c": 45.0,
        "t_max_c": 60.0,
        "start_temp_c": 50.0,
        "loss_per_step": 0.002,
        "t_amb_c": (15.0,) * n,
        "draw_kwh_th": (0.0,) * n,
    }
    base.update(kw)
    return BoilerBufferLoad(**base)


def _boiler_problem(n: int = 8, *, impossible: bool = False) -> Problem:
    # Boiler above t_max with a legionella step at 1 is infeasible in the LP.
    boiler = (
        _boiler(n, start_temp_c=61.0, legionella_by_step=1)
        if impossible
        else _boiler(n)
    )
    return Problem(**{**_problem(n).__dict__, "loads": (boiler,)})


def _real_solve(calls: list[Problem]):
    from custom_components.alpha_ems_manager.ems.optimizer import solve_plan

    def solve(problem, limit):
        calls.append(problem)
        return solve_plan(problem, time_limit_s=limit)

    return solve


def test_impossible_boiler_constraint_still_gives_the_battery_plan() -> None:
    pytest.importorskip("highspy")
    from custom_components.alpha_ems_manager.ems.optimizer import solve_plan

    calls: list[Problem] = []

    def solve(problem, limit):
        # The legionella upper bound no longer makes this problem infeasible
        # (#4198), so the boiler-infeasible LP is stubbed: the first solve, with
        # the boiler, fails; the retry without it uses the real solver.
        calls.append(problem)
        if problem.loads:
            raise SolveError("boiler infeasible")
        return solve_plan(problem, time_limit_s=limit)

    problem = _boiler_problem(impossible=True)
    out = _loop(solve).step(T0, _inputs(problem=problem))
    assert out.status == "ok"
    assert out.plan is not None
    assert (out.boiler_dropped, out.boiler_dropped_reason) == (
        True,
        "boiler_infeasible",
    )
    assert len(calls) == 2
    assert calls[1].loads == ()
    assert "boiler_buffer" not in out.plan.loads


def test_infeasible_with_cap_retries_once_without_the_cap() -> None:
    pytest.importorskip("highspy")
    calls: list[Problem] = []
    problem = _boiler_problem()
    # An empty battery, no PV and a zero import limit cannot serve the load.
    problem = Problem(**{**problem.__dict__, "soc0_kwh": 0.0, "max_import_kw": 0.0})
    out = _loop(_real_solve(calls)).step(T0, _inputs(problem=problem))
    assert out.status == "ok"
    assert out.plan is not None
    assert out.dropped_devices == ("boiler", "import_limit")
    assert out.dropped_reasons["import_limit"] == "import_limit_infeasible"
    assert calls[-1].max_import_kw is None and calls[-1].loads == ()
    assert [c.max_import_kw for c in calls[:-1]] == [0.0] * (len(calls) - 1)


def test_cap_only_problem_retries_without_the_cap() -> None:
    pytest.importorskip("highspy")
    calls: list[Problem] = []
    problem = Problem(**{**_problem().__dict__, "soc0_kwh": 0.0, "max_import_kw": 0.0})
    out = _loop(_real_solve(calls)).step(T0, _inputs(problem=problem))
    assert (out.status, out.dropped_devices) == ("ok", ("import_limit",))
    assert len(calls) == 2


def test_uncapped_infeasibility_never_runs_the_cap_retry() -> None:
    calls: list[Problem] = []

    def solve(problem, limit):
        calls.append(problem)
        raise SolveError("x")

    out = _loop(solve).step(T0, _inputs(problem=_boiler_problem()))
    assert out.status == "infeasible"
    assert len(calls) == 2
    assert all(c.max_import_kw is None for c in calls)


def test_no_boiler_means_no_retry() -> None:
    calls: list[Problem] = []

    def solve(problem, limit):
        calls.append(problem)
        raise SolveError("x")

    out = _loop(solve).step(T0, _inputs())
    assert out.status == "infeasible"
    assert len(calls) == 1


def test_feasible_boiler_problem_solves_once_and_keeps_the_boiler() -> None:
    pytest.importorskip("highspy")
    calls: list[Problem] = []
    out = _loop(_real_solve(calls)).step(T0, _inputs(problem=_boiler_problem()))
    assert out.status == "ok"
    assert (out.boiler_dropped, out.boiler_dropped_reason) == (False, None)
    assert len(calls) == 1
    assert "boiler_buffer" in out.plan.loads


def test_timeout_with_a_boiler_does_not_retry_without_it() -> None:
    calls: list[Problem] = []
    problem = _boiler_problem()
    short = _boiler_problem(4)

    def solve(p, limit):
        calls.append(p)
        if p is problem:
            raise SolveTimeout("t")
        return "PLAN"

    out = _loop(solve).step(T0, _inputs(problem=problem, fallback_problem=short))
    assert (out.status, out.horizon_fallback, out.boiler_dropped) == (
        "ok",
        True,
        False,
    )
    assert calls == [problem, short]


def test_timeout_with_a_boiler_and_no_fallback_stays_timeout() -> None:
    calls: list[Problem] = []

    def solve(p, limit):
        calls.append(p)
        raise SolveTimeout("t")

    out = _loop(solve).step(T0, _inputs(problem=_boiler_problem()))
    assert out.status == "timeout"
    assert len(calls) == 1


def test_failed_boiler_retry_keeps_infeasible() -> None:
    def solve(p, limit):
        raise SolveError("x")

    out = _loop(solve).step(T0, _inputs(problem=_boiler_problem()))
    assert (out.status, out.plan, out.boiler_dropped) == ("infeasible", None, False)


def _airco(n: int = 8):
    from custom_components.alpha_ems_manager.ems.assets.airco import AircoLoad

    return AircoLoad(
        steps=n,
        t_out_c=(5.0,) * n,
        start_temp_c=21.0,
        a=0.9,
        b=0.05,
        c=0.0,
        power_max_kw=2.0,
    )


def _ev(n: int = 8):
    from custom_components.alpha_ems_manager.ems.assets.ev import EvCharger

    return EvCharger(
        steps=n,
        plugged_in=True,
        departure_step=n,
        required_kwh=1.0,
        power_min_kw=1.4,
        power_max_kw=7.0,
    )


def _with_loads(*loads) -> Problem:
    return Problem(**{**_problem(8).__dict__, "loads": tuple(loads)})


def _kinds(problem: Problem) -> tuple[str, ...]:
    return tuple(type(m).__name__ for m in problem.loads)


def _failing_while(*bad: str, calls: list | None = None):
    log = calls if calls is not None else []

    def solve(problem, limit):
        log.append(_kinds(problem))
        if any(k in bad for k in _kinds(problem)):
            raise SolveError("x")
        return "PLAN"

    return solve


def test_airco_failure_drops_boiler_then_airco() -> None:
    calls: list = []
    problem = _with_loads(_boiler(8), _airco(), _airco())
    out = _loop(_failing_while("AircoLoad", calls=calls)).step(
        T0, _inputs(problem=problem)
    )
    assert out.status == "ok"
    assert out.dropped_devices == ("boiler", "airco")
    assert out.dropped_reasons == {
        "boiler": "boiler_infeasible",
        "airco": "airco_infeasible",
    }
    assert out.boiler_dropped is True
    assert calls[-1] == ()


def test_ev_failure_drops_the_ev() -> None:
    calls: list = []
    problem = _with_loads(_boiler(8), _airco(), _ev())
    out = _loop(_failing_while("EvCharger", calls=calls)).step(
        T0, _inputs(problem=problem)
    )
    assert out.status == "ok"
    assert out.dropped_devices == ("boiler", "airco", "ev")
    assert out.dropped_reasons["ev"] == "ev_infeasible"
    assert calls[-1] == ()


def test_boiler_only_failure_keeps_two_solves() -> None:
    calls: list = []
    problem = _with_loads(_boiler(8), _airco(), _ev())
    out = _loop(_failing_while("BoilerBufferLoad", calls=calls)).step(
        T0, _inputs(problem=problem)
    )
    assert out.status == "ok"
    assert len(calls) == 2
    assert out.boiler_dropped is True
    assert out.boiler_dropped_reason == "boiler_infeasible"
    assert out.dropped_devices == ("boiler",)
    assert out.dropped_reasons == {"boiler": "boiler_infeasible"}


def test_ladder_order_and_stop_rule() -> None:
    calls: list = []
    problem = _with_loads(_boiler(8), _airco(), _ev())
    _loop(_failing_while("EvCharger", calls=calls)).step(T0, _inputs(problem=problem))
    assert calls == [
        ("BoilerBufferLoad", "AircoLoad", "EvCharger"),
        ("AircoLoad", "EvCharger"),
        ("EvCharger",),
        (),
    ]


def test_battery_only_infeasible_stays_infeasible() -> None:
    problem = _with_loads(_boiler(8), _airco(), _ev())

    def solve(p, limit):
        raise SolveError("x")

    out = _loop(solve).step(T0, _inputs(problem=problem))
    assert (out.status, out.plan) == ("infeasible", None)
    assert out.dropped_devices == ()
    assert out.dropped_reasons == {}
    assert out.boiler_dropped is False


def test_ev_only_problem_solves_at_most_twice() -> None:
    calls: list = []
    out = _loop(_failing_while("EvCharger", calls=calls)).step(
        T0, _inputs(problem=_with_loads(_ev()))
    )
    assert out.status == "ok"
    assert calls == [("EvCharger",), ()]
    assert out.dropped_devices == ("ev",)
    assert out.boiler_dropped is False


def test_nothing_dropped_has_empty_markers() -> None:
    out = _loop(_ok).step(T0, _inputs(problem=_with_loads(_boiler(8))))
    assert (out.dropped_devices, out.dropped_reasons) == ((), {})
