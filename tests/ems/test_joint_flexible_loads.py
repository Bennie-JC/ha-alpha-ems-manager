"""Battery, EV, boiler and airco in one shared LP solve (synthetic 2-day data)."""

from __future__ import annotations

import time
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("highspy")

from custom_components.alpha_ems_manager.ems.assets import (
    BoilerBufferLoad,
    EvCharger,
)
from custom_components.alpha_ems_manager.ems.assets.airco import AircoLoad
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import (
    InverterSpec,
)
from custom_components.alpha_ems_manager.ems.optimizer import (
    Problem,
    solve_plan,
)
from custom_components.alpha_ems_manager.ems.optimizer.model import ComfortRequirement
from custom_components.alpha_ems_manager.ems_bridge import (
    JointDevice,
    JointProblemBuilder,
)

DT = 0.25
N = 192  # two days of quarters
PER_DAY = 96
TOL = 1e-5
EXPORT_CAP_KW = 2.0
BAT = BatterySpec(
    capacity_kwh=10.0,
    min_soc_frac=0.1,
    max_soc_frac=0.9,
    bands=(EfficiencyBand(5.0, 0.95, 0.95),),
    wear_eur_per_dc_kwh=0.02,
)
INV = InverterSpec(max_ac_kw=8.0, curtail_supported=False)


def _curves() -> tuple[list[float], list[float], list[float]]:
    """Cheap night, expensive evening; PV surplus around noon; mild outdoor temp."""
    hour = [(t % PER_DAY) * DT for t in range(N)]
    price = [0.10 if h < 6 else 0.30 if 17 <= h < 21 else 0.22 for h in hour]
    pv = [
        max(0.0, 3.0 * float(np.sin(np.pi * (h - 7) / 10))) * DT
        if 7 <= h <= 17
        else 0.0
        for h in hour
    ]
    t_out = [18.0 + 8.0 * float(np.sin(np.pi * (h - 9) / 12)) for h in hour]
    return price, pv, t_out


def _ev(**kw) -> EvCharger:
    base = {
        "steps": N,
        "plugged_in": True,
        "departure_step": 28,  # 07:00 on day one
        "required_kwh": 12.0,
        "power_min_kw": 1.4,
        "power_max_kw": 7.0,
    }
    base.update(kw)
    return EvCharger(**base)


def _boiler() -> BoilerBufferLoad:
    return BoilerBufferLoad(
        steps=N,
        step_hours=DT,
        power_max_kw=2.0,
        volume_l=200.0,
        t_min_c=45.0,
        t_max_c=65.0,
        start_temp_c=50.0,
        loss_per_step=0.002,
        t_amb_c=(15.0,) * N,
        draw_kwh_th=tuple(0.5 if t % PER_DAY in (30, 74) else 0.0 for t in range(N)),
        name="boiler",
    )


def _airco(t_out) -> AircoLoad:
    return AircoLoad(
        steps=N,
        t_out_c=tuple(t_out),
        start_temp_c=22.0,
        a=0.9,
        b=0.5,
        c=0.1,
        power_max_kw=3.0,
        t_min_c=20.0,
        t_max_c=24.0,
        name="airco",
    )


def _problem(loads, **kw) -> Problem:
    price, pv, _ = _curves()
    base = {
        "steps": N,
        "step_h": DT,
        "import_price": price,
        "export_price": [0.05] * N,
        "load_kwh": [0.15] * N,
        "pv_kwh": pv,
        "battery": BAT,
        "inverter": INV,
        "soc0_kwh": 5.0,
    }
    base["loads"] = loads
    base.update(kw)
    return Problem(**base)


def _joint(**kw) -> Problem:
    _, _, t_out = _curves()
    return _problem([_ev(), _boiler(), _airco(t_out)], **kw)


@pytest.fixture(scope="module")
def solved():
    problem = _joint(max_export_kw=EXPORT_CAP_KW)
    t0 = time.perf_counter()
    plan = solve_plan(problem)
    return problem, plan, time.perf_counter() - t0


def test_joint_solve_is_optimal_and_fast(solved) -> None:
    _, plan, wall = solved
    assert plan.status == "Optimal"
    assert wall < 30.0


def test_grid_limits_hold_in_every_step(solved) -> None:
    _, plan, _ = solved
    export = np.array([s.export_kwh for s in plan.steps])
    assert export.max() <= EXPORT_CAP_KW * DT + TOL
    # The model has no import cap: import is bounded by the physical demand.
    demand_kw = 0.15 / DT + 7.0 + 2.0 + 3.0 + 5.0
    imp = np.array([s.import_kwh for s in plan.steps])
    assert imp.max() <= demand_kw * DT + TOL


def test_export_cap_is_what_binds_in_the_surplus() -> None:
    # Guards the cap check above: without a cap this scenario exports more.
    capped = solve_plan(_joint(max_export_kw=0.5))
    free = solve_plan(_joint())
    assert max(s.export_kwh for s in capped.steps) <= 0.5 * DT + TOL
    assert max(s.export_kwh for s in free.steps) > 0.5 * DT + 1e-3


def test_ev_reaches_target_by_departure(solved) -> None:
    problem, plan, _ = solved
    ev = problem.loads[0]
    kw = np.array(plan.loads["ev"])
    dep = ev.departure_step
    assert kw[:dep].sum() * DT * ev.efficiency >= ev.target_kwh - TOL
    assert np.all(np.abs(kw[dep:]) <= TOL)
    assert kw.max() <= ev.power_max_kw + TOL


def test_boiler_stays_in_band(solved) -> None:
    problem, plan, _ = solved
    boiler = problem.loads[1]
    values = np.asarray(plan.raw.load_values["boiler"])
    temp = values[N : 2 * N + 1]
    slack = values[2 * N + 1 : 3 * N + 2]
    assert slack.max() <= TOL
    assert temp.min() >= boiler.t_min_c - TOL
    assert temp.max() <= boiler.t_max_c + TOL


def test_airco_never_heats_and_cools_in_one_step(solved) -> None:
    problem, plan, _ = solved
    airco = problem.loads[2]
    ap = airco.plan(plan.raw.load_values["airco"])
    assert not ap.comfort_violated
    both = [t for t in range(N) if ap.heat_kw[t] > TOL and ap.cool_kw[t] > TOL]
    assert both == []
    assert min(ap.temp_c) >= airco.t_min_c - TOL
    assert max(ap.temp_c) <= airco.t_max_c + TOL


def test_energy_balance_closes_every_step(solved) -> None:
    problem, plan, _ = solved
    raw = plan.raw
    loads = sum(np.array(plan.loads[k]) for k in plan.loads) * 0.0
    for load in problem.loads:
        loads = loads + np.asarray(load.contribution_kwh(raw.load_values[load.name]))
    lhs = (
        np.asarray(problem.load_kwh)
        + raw.charge_ac_kwh
        + raw.export_kwh
        + raw.forced_spill_kwh
        + loads
    )
    rhs = raw.import_kwh + raw.pv_used_kwh + raw.discharge_ac_kwh
    assert np.max(np.abs(lhs - rhs)) < TOL


def test_battery_soc_inside_limits(solved) -> None:
    _, plan, _ = solved
    soc = np.array([s.soc_kwh for s in plan.steps])
    assert soc.min() >= BAT.capacity_kwh * BAT.min_soc_frac - TOL
    assert soc.max() <= BAT.capacity_kwh * BAT.max_soc_frac + TOL
    assert plan.simultaneous_steps == ()


def test_assets_only_add_cost_to_the_base_plan(solved) -> None:
    # A joint-vs-sum-of-separate-solves bound is not a valid invariant: the
    # separate solves each get the whole PV surplus and the whole battery, so
    # the joint extra cost can exceed the sum of the separate extras. The valid
    # relation is that the mandatory loads never make the plan cheaper.
    problem, plan, _ = solved
    base = solve_plan(replace(problem, loads=()))
    assert plan.objective_eur >= base.objective_eur - TOL


def test_infeasible_ev_target_falls_back_without_exception() -> None:
    _, _, t_out = _curves()
    ev = _ev(required_kwh=500.0)  # far above 28 steps * 7 kW * 0.25 h
    assert ev.infeasible_reason is not None
    plan = solve_plan(_problem([ev, _boiler(), _airco(t_out)]))
    assert plan.status == "Optimal"
    kw = np.array(plan.loads["ev"])
    delivered = kw[: ev.departure_step].sum() * DT * ev.efficiency
    # Documented fallback: the target is capped at what is reachable.
    assert ev.target_kwh == pytest.approx(ev.reachable_kwh)
    assert delivered >= ev.reachable_kwh - TOL


PHASE_LIMIT_KW = 3.68  # 16 A x 230 V
BASE_KW = 0.15 / DT


def _phase_sum_kw(plan, problem, phase: int) -> np.ndarray:
    """Load power on one phase plus its base load, per step (test-side recompute)."""
    on = problem.load_phases or {}
    total = np.zeros(N)
    for name, kw in plan.loads.items():
        phases = on.get(name)
        if phases is None:
            total += np.asarray(kw)
        elif phase in phases:
            total += np.asarray(kw) / len(set(phases))
    if problem.phase_base_kw is None:
        return total + BASE_KW
    return total + np.asarray(problem.phase_base_kw[phase])


def test_phase_sum_never_exceeds_the_limit_single_phase_ev() -> None:
    problem = _problem(
        [_ev(power_max_kw=11.0)],
        phase_limit_kw=(PHASE_LIMIT_KW,) * 3,
        load_phases={"ev": (0,)},
    )
    plan = solve_plan(problem)
    assert plan.status == "Optimal"
    ev = np.asarray(plan.loads["ev"])
    assert ev.max() > 1.0  # it does charge
    for p in range(3):
        assert (_phase_sum_kw(plan, problem, p) <= PHASE_LIMIT_KW + TOL).all()
    assert ev.max() <= PHASE_LIMIT_KW - BASE_KW + TOL


def test_phase_sum_holds_for_shared_phase_and_distinct_base_loads() -> None:
    base = (
        (0.4,) * N,
        (1.5,) * N,
        (0.1,) * N,
    )
    problem = _problem(
        [_ev(power_max_kw=11.0), _boiler()],
        phase_limit_kw=(PHASE_LIMIT_KW,) * 3,
        phase_base_kw=base,
        load_phases={"ev": (0, 1, 2), "boiler": (1,)},
    )
    plan = solve_plan(problem)
    assert plan.status == "Optimal"
    for p in range(3):
        assert (_phase_sum_kw(plan, problem, p) <= PHASE_LIMIT_KW + TOL).all()
    # The EV splits over three phases: phase 1 (base 1.5 kW, boiler) binds first.
    assert max(plan.loads["ev"]) * 3 > PHASE_LIMIT_KW


def test_unknown_phases_charge_the_whole_load_to_every_phase() -> None:
    problem = _problem([_ev(power_max_kw=11.0)], phase_limit_kw=(PHASE_LIMIT_KW,))
    plan = solve_plan(problem)
    assert max(plan.loads["ev"]) <= PHASE_LIMIT_KW - BASE_KW + TOL


def test_base_load_above_the_limit_leaves_no_room_but_stays_feasible() -> None:
    problem = _problem(
        [_boiler()],
        phase_limit_kw=(0.1,),
        load_phases={"boiler": (0,)},
    )
    plan = solve_plan(problem)
    assert plan.status == "Optimal"
    assert max(plan.loads["boiler"]) <= TOL


def test_phase_rows_cost_nothing_when_the_limit_does_not_bind() -> None:
    loose = _problem([_ev()], phase_limit_kw=(100.0,), load_phases={"ev": (0,)})
    free = _problem([_ev()])
    assert solve_plan(loose).objective_eur == pytest.approx(
        solve_plan(free).objective_eur, abs=1e-7
    )


@pytest.mark.parametrize(
    "kw",
    [
        {"phase_limit_kw": ()},
        {"phase_limit_kw": (-1.0,)},
        {"phase_limit_kw": (3.0,), "phase_base_kw": ((0.0,) * N, (0.0,) * N)},
        {"phase_limit_kw": (3.0,), "load_phases": {"nope": (0,)}},
        {"phase_limit_kw": (3.0,), "load_phases": {"ev": (1,)}},
    ],
)
def test_bad_phase_input_is_rejected(kw) -> None:
    with pytest.raises(ValueError, match="phase"):
        solve_plan(_problem([_ev()], **kw))


def _jb_joint_base() -> Problem:
    price = [0.10] * 8 + [0.30] * 8
    return Problem(
        steps=16,
        step_h=DT,
        import_price=price,
        export_price=[0.05] * 16,
        load_kwh=[0.1] * 16,
        pv_kwh=[0.0] * 16,
        battery=BAT,
        inverter=INV,
        soc0_kwh=5.0,
    )


def _jb_ev(name: str = "ev") -> EvCharger:
    return EvCharger(
        steps=16,
        plugged_in=True,
        departure_step=16,
        required_kwh=2.0,
        power_min_kw=0.0,
        power_max_kw=4.0,
        name=name,
    )


def _jb_airco(name: str) -> AircoLoad:
    return AircoLoad(
        steps=16,
        t_out_c=(5.0,) * 16,
        start_temp_c=21.0,
        a=0.9,
        b=0.05,
        c=0.1,
        power_max_kw=1.5,
        name=name,
    )


def test_builder_without_devices_returns_the_problem_unchanged() -> None:
    base = _jb_joint_base()
    assert JointProblemBuilder(base).build() is base


def test_builder_orders_devices_and_gives_every_one_an_intent() -> None:
    base = _jb_joint_base()
    builder = (
        JointProblemBuilder(base)
        .add_ev(_jb_ev())
        .add(JointDevice("airco", _jb_airco("airco")))
        .add(JointDevice("airco", _jb_airco("airco_2")))
    )
    problem = builder.build()
    assert [x.spec.name for x in problem.loads] == ["airco", "airco_2", "ev"]
    plan = builder.solve()
    assert set(plan.intents) == {"airco", "airco_2", "ev"}
    assert plan.intents["airco_2"].kind == "airco"
    assert plan.intents["ev"].kind == "ev"
    assert plan.intents["ev"].kw == plan.loads["ev"]
    assert sum(plan.intents["ev"].kw) * DT == pytest.approx(2.0, abs=1e-4)


def test_builder_applies_phase_and_comfort_rows() -> None:
    base = replace(_jb_joint_base(), phase_limit_kw=(3.0, 3.0, 3.0))
    req = ComfortRequirement("ev", end_step=16, hard_min_kwh=1.0)
    builder = JointProblemBuilder(base).add(
        JointDevice("ev", _jb_ev(), phases=(1,), comfort=(req,))
    )
    problem = builder.build()
    assert problem.load_phases == {"ev": (1,)}
    assert problem.comfort == (req,)
    plan = builder.solve()
    assert max(plan.loads["ev"]) <= 3.0 + TOL


def test_builder_rejects_duplicate_names() -> None:
    builder = JointProblemBuilder(_jb_joint_base()).add_ev(_jb_ev()).add_ev(_jb_ev())
    with pytest.raises(ValueError, match="unique names"):
        builder.build()


def test_battery_only_plan_has_no_intents_and_matches_solve_plan() -> None:
    base = _jb_joint_base()
    plan = JointProblemBuilder(base).solve()
    assert plan.intents == {}
    assert plan.objective_eur == pytest.approx(solve_plan(base).objective_eur)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (3, (0, 1, 2)),
        (1, None),
        (2, None),
        (0, None),
        ("3", None),
        (True, None),
        (None, None),
    ],
)
def test_ev_phase_indices_only_for_three_phases(value, expected) -> None:
    from custom_components.alpha_ems_manager.ems_bridge import ev_phase_indices

    assert ev_phase_indices(value) == expected


def test_add_ev_without_phases_is_unchanged_and_with_phases_sets_rows() -> None:
    base = _jb_joint_base()
    plain = JointProblemBuilder(base).add_ev(_jb_ev()).build()
    assert plain.load_phases is base.load_phases
    assert plain.comfort == base.comfort
    rows = JointProblemBuilder(base).add_ev(_jb_ev(), phases=(0, 1, 2)).build()
    assert rows.load_phases == {"ev": (0, 1, 2)}


def test_snapshot_devices_never_set_phases_or_comfort() -> None:
    from custom_components.alpha_ems_manager.ems_bridge import snapshot_devices

    snap = SimpleNamespace(aircos=(), airco=None, boiler=None)
    assert snapshot_devices(snap, 16, None) == []


def _runner_problem(runner_mod, options, monkeypatch, reserve):
    from dataclasses import make_dataclass
    from datetime import UTC, datetime

    ev = _jb_ev()
    monkeypatch.setattr(runner_mod, "ev_options", lambda c: options)
    monkeypatch.setattr(runner_mod, "read_ev_state", lambda *a: None)
    monkeypatch.setattr(runner_mod, "import_limit_kw", lambda o: None)
    monkeypatch.setattr(runner_mod, "_soc_fraction", lambda o, s: (None, None))
    monkeypatch.setattr(
        runner_mod,
        "ev_spec_from_state",
        lambda *a, **k: SimpleNamespace(
            spec=ev,
            reason=None,
            source="soc",
            target_source=None,
            power_cap_source=None,
            power_cap_w=None,
            window_source="none",
            need_kwh_per_pct=None,
        ),
    )
    base = _jb_joint_base()
    cls = make_dataclass("Inp2", ["problem", "fallback_problem"], frozen=True)
    coord = SimpleNamespace(data=None, emergency_reserve=reserve)
    out = runner_mod.ShadowRunner()._with_ev(
        coord, datetime(2026, 1, 5, 8, 0, tzinfo=UTC), cls(base, base)
    )
    return base, out


@pytest.mark.parametrize("reserve", ["off", "on_not_raised", "on_raised"])
@pytest.mark.parametrize(
    ("phases", "expected"),
    [
        (3, {"ev": (0, 1, 2)}),
        ("3", {"ev": (0, 1, 2)}),
        (1, None),
        (2, None),
        (None, None),
        ("x", None),
    ],
)
def test_runner_path_wires_ev_phases_to_main_and_fallback(
    monkeypatch, reserve, phases, expected
) -> None:
    from custom_components.alpha_ems_manager import ems_runner

    # Only the live stage adds the EV to the LP; shadow is LP-neutral (#3550).
    options = {"ev_control_stage": "live"}
    if phases is not None:
        options["ev_phases"] = phases
    base, out = _runner_problem(ems_runner, options, monkeypatch, reserve)
    for problem in (out.problem, out.fallback_problem):
        assert [x.spec.name for x in problem.loads][-1] == "ev"
        assert problem.load_phases == expected
        assert problem.comfort == base.comfort


def test_runner_three_phase_ev_keeps_phase_sum_within_binding_limit(
    monkeypatch,
) -> None:
    from custom_components.alpha_ems_manager import ems_runner

    options = {"ev_phases": 3, "ev_control_stage": "live"}
    _, out = _runner_problem(ems_runner, options, monkeypatch, "off")
    problem = replace(out.problem, phase_limit_kw=(PHASE_LIMIT_KW,) * 3)
    plan = solve_plan(problem)
    assert plan.status == "Optimal"
    assert problem.load_phases == {"ev": (0, 1, 2)}
    assert max(plan.loads["ev"]) > 0.5
    for _phase in range(3):
        # Recomputed as in _phase_sum_kw: the EV power split over three phases.
        total = np.asarray(plan.loads["ev"]) / 3 + BASE_KW
        assert (total <= PHASE_LIMIT_KW + TOL).all()
