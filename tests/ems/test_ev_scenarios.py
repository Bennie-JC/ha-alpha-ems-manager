"""EV in the shared LP: departure energy proven on seeded synthetic scenarios."""

from __future__ import annotations

import statistics
import time

import highspy
import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.assets import EvCharger
from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import Problem, build_and_solve

N = 48
DT = 0.25
SCENARIOS = 200
MAX_WALL_S = 120.0
TOL = 1e-6
INV = InverterSpec(max_ac_kw=10.0, curtail_supported=False)


def _ev(**kw) -> EvCharger:
    base = {
        "steps": N,
        "plugged_in": True,
        "departure_step": 20,
        "required_kwh": 10.0,
        "power_min_kw": 1.4,
        "power_max_kw": 7.0,
    }
    base.update(kw)
    return EvCharger(**base)


def _problem(ev, imp, load, pv, loads=None) -> Problem:
    return Problem(
        steps=N,
        step_h=DT,
        import_price=list(imp),
        export_price=[0.0] * N,
        load_kwh=list(load),
        pv_kwh=list(pv),
        battery=BatterySpec(
            capacity_kwh=10.0,
        ),
        inverter=INV,
        soc0_kwh=3.0,
        loads=[ev] if loads is None else loads,
    )


def _scenario(seed: int) -> Problem:
    rng = np.random.default_rng(seed)
    departure = int(rng.integers(4, 41))
    power_max = float(rng.choice([3.7, 7.0, 11.0]))
    reachable = departure * power_max * DT
    required = float(rng.uniform(1.0, 0.95 * reachable))
    ev = _ev(
        departure_step=departure,
        required_kwh=required,
        power_max_kw=power_max,
        power_min_kw=min(1.4, power_max),
    )
    imp = rng.uniform(0.05, 0.50, N)
    pv = np.clip(rng.normal(0.4, 0.5, N), 0.0, None)
    load = rng.uniform(0.02, 0.4, N)
    return _problem(ev, imp, load, pv)


def assert_ev_plan_ok(problem: Problem, raw) -> None:
    """Energy by departure, power bounds, zero after departure, balance residual."""
    (ev,) = problem.loads
    kw = np.asarray(raw.load_kw[ev.name], dtype=float)
    dep = min(ev.departure_step, problem.steps)
    delivered = float(kw[:dep].sum() * ev.step_hours * ev.efficiency)
    assert delivered >= ev.target_kwh - TOL, (delivered, ev.target_kwh)
    assert kw.min() >= -TOL
    assert kw.max() <= ev.power_max_kw + TOL
    assert np.all(np.abs(kw[dep:]) <= TOL), "charging after departure"
    lhs = (
        np.asarray(problem.load_kwh)
        + raw.charge_ac_kwh
        + raw.export_kwh
        + raw.forced_spill_kwh
        + kw * ev.step_hours
    )
    rhs = raw.import_kwh + raw.pv_used_kwh + raw.discharge_ac_kwh
    assert np.max(np.abs(lhs - rhs)) < TOL


@pytest.fixture
def solves(monkeypatch):
    """Counting wrapper around the solver's run call."""
    calls = {"n": 0}

    class Counting(highspy.Highs):
        def run(self):
            calls["n"] += 1
            return super().run()

    monkeypatch.setattr(highspy, "Highs", Counting)
    return calls


def test_200_scenarios_reach_departure_energy(solves, capsys) -> None:
    times: list[float] = []
    start = time.perf_counter()
    for seed in range(SCENARIOS):
        problem = _scenario(seed)
        before = solves["n"]
        t0 = time.perf_counter()
        raw = build_and_solve(problem)
        times.append(time.perf_counter() - t0)
        assert solves["n"] - before == 1, f"seed {seed}: not exactly one solve"
        assert raw.status == "Optimal", f"seed {seed}"
        assert_ev_plan_ok(problem, raw)
    wall = time.perf_counter() - start
    qs = statistics.quantiles(times, n=100)
    with capsys.disabled():
        print(
            f"\nev scenarios: {SCENARIOS} solves, wall {wall:.1f}s, "
            f"p50 {qs[49] * 1000:.1f} ms, p95 {qs[94] * 1000:.1f} ms"
        )
    assert wall < MAX_WALL_S


def test_price_spike_is_avoided_when_there_is_slack() -> None:
    departure = 32
    imp = [0.20] * N
    for t in range(0, 8):
        imp[t] = 0.90  # spike right when charge-immediately would charge
    ev = _ev(departure_step=departure, required_kwh=14.0)
    load = [0.1] * N
    pv = [0.0] * N
    problem = _problem(ev, imp, load, pv)
    raw = build_and_solve(problem)
    assert raw.status == "Optimal"
    assert_ev_plan_ok(problem, raw)
    # The battery may feed the car in the spike; the grid must not.
    assert raw.import_kwh[:8].sum() < 0.5

    # Baseline: charge immediately at full power, as a fixed extra house load.
    immediate = [0.0] * N
    left = ev.required_kwh
    for t in range(departure):
        e = min(left, ev.power_max_kw * DT)
        immediate[t] = e
        left -= e
    base = build_and_solve(
        _problem(
            ev, imp, [a + b for a, b in zip(load, immediate, strict=True)], pv, loads=[]
        )
    )
    assert raw.objective < base.objective - 0.5


def test_over_reachable_demand_is_capped_and_still_solves() -> None:
    ev = _ev(departure_step=8, required_kwh=100.0)  # reachable 8 * 7 * 0.25 = 14
    assert ev.infeasible_reason is not None
    problem = _problem(ev, [0.2] * N, [0.1] * N, [0.0] * N)
    raw = build_and_solve(problem)
    assert raw.status == "Optimal"
    assert_ev_plan_ok(problem, raw)
    delivered = raw.load_kw["ev"][:8].sum() * DT
    assert delivered == pytest.approx(ev.reachable_kwh, abs=1e-6)


def test_mutation_dropping_the_energy_row_is_detected(monkeypatch) -> None:
    ev = _ev(departure_step=12, required_kwh=10.0)
    imp = [0.50] * 12 + [0.05] * (N - 12)  # cheap only after departure
    problem = _problem(ev, imp, [0.1] * N, [0.0] * N)
    assert_ev_plan_ok(problem, build_and_solve(problem))  # intact model passes

    monkeypatch.setattr(EvCharger, "rows", lambda self, n, offset: [])
    mutated = build_and_solve(problem)
    with pytest.raises(AssertionError):
        assert_ev_plan_ok(problem, mutated)
