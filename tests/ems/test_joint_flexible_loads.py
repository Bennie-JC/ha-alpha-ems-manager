"""Battery, EV, boiler and airco in one shared LP solve (synthetic 2-day data)."""

from __future__ import annotations

import time
from dataclasses import replace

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
