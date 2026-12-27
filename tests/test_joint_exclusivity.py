"""Joint exclusivity: grid charge, EV and boiler never share a quarter (#4426)."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

pytest.importorskip("highspy")

from custom_components.alpha_ems_manager.ems.assets import BoilerBufferLoad, EvCharger
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import Problem, solve_plan
from custom_components.alpha_ems_manager.ems.optimizer.model import (
    ComfortRequirement,
    build_and_solve,
    exclusive_steps,
)
from custom_components.alpha_ems_manager.ems_bridge import (
    JointProblemBuilder,
    shadow_joint_problem,
)

DT = 0.25
N = 48
DEPART = 32
TOL = 1e-6
BAT = BatterySpec(
    capacity_kwh=10.0,
    min_soc_frac=0.1,
    max_soc_frac=0.9,
    bands=(EfficiencyBand(5.0, 0.95, 0.95),),
    wear_eur_per_dc_kwh=0.0,
)
INV = InverterSpec(max_ac_kw=8.0, curtail_supported=False)


def _ev(**kw) -> EvCharger:
    base = {
        "steps": N,
        "plugged_in": True,
        "departure_step": DEPART,
        "required_kwh": 16.0,
        "power_min_kw": 1.4,
        "power_max_kw": 7.0,
        "min_kwh": 0.0,
        "soft_target_kwh": 16.0,
        "shortfall_cost_eur_per_kwh": 2.0,
    }
    base.update(kw)
    return EvCharger(**base)


def _boiler(**kw) -> BoilerBufferLoad:
    base = {
        "steps": N,
        "step_hours": DT,
        "power_max_kw": 2.0,
        "volume_l": 200.0,
        "t_min_c": 45.0,
        "t_max_c": 65.0,
        "start_temp_c": 46.0,
        "loss_per_step": 0.002,
        "t_amb_c": (15.0,) * N,
        "draw_kwh_th": tuple(0.4 if t in (6, 14, 22) else 0.0 for t in range(N)),
        "name": "boiler",
    }
    base.update(kw)
    return BoilerBufferLoad(**base)


def _flat_night(loads, price=0.10, **kw) -> Problem:
    """Flat cheap night until departure, expensive afterwards: a grid charge pays."""
    prices = [price if t < DEPART else 0.40 for t in range(N)]
    base = {
        "steps": N,
        "step_h": DT,
        "import_price": prices,
        "export_price": [0.0] * N,
        "load_kwh": [0.1] * N,
        "pv_kwh": [0.0] * N,
        "battery": BAT,
        "inverter": INV,
        "soc0_kwh": 1.5,
        "loads": tuple(loads),
    }
    base.update(kw)
    return Problem(**base)


def _flags(plan, problem):
    grid = np.array([s.grid_charge_kwh > 1e-5 for s in plan.steps])
    ev = np.array(plan.loads["ev"]) > 1e-5
    boiler = np.array(plan.loads["boiler"]) > 1e-5
    return grid, ev, boiler


def _overlaps(plan, problem, steps=None):
    grid, ev, boiler = _flags(plan, problem)
    count = grid.astype(int) + ev.astype(int) + boiler.astype(int)
    return [t for t in range(problem.steps) if count[t] >= 2]


def _loads():
    return [_ev(), _boiler()]


def test_without_the_field_the_three_overlap() -> None:
    # Guards the tests below: the flat night really makes them share quarters.
    problem = _flat_night(_loads())
    assert _overlaps(solve_plan(problem), problem)


def test_positive_all_in_price_bans_any_two_of_the_three() -> None:
    problem = _flat_night(_loads(), all_in_import_price=[0.10] * N)
    plan = solve_plan(problem)
    assert plan.status == "Optimal"
    assert _overlaps(plan, problem) == []
    _grid, ev, boiler = _flags(plan, problem)
    assert ev.any() and boiler.any()  # the rule does not just switch loads off


def test_bare_negative_price_with_positive_all_in_keeps_the_ban() -> None:
    prices = [-0.05 if t < DEPART else 0.40 for t in range(N)]
    problem = _flat_night(
        _loads(),
        import_price=prices,
        export_price=[-0.10] * N,
        all_in_import_price=[0.10] * N,
    )
    plan = solve_plan(problem)
    assert _overlaps(plan, problem) == []
    assert len(exclusive_steps(problem)) == DEPART


def test_negative_all_in_price_is_not_banned_here() -> None:
    problem = _flat_night(_loads(), all_in_import_price=[-0.01] * N)
    assert exclusive_steps(problem) == ()


def test_relax_mask_lifts_single_steps() -> None:
    relax = [t == 3 for t in range(N)]
    problem = _flat_night(
        _loads(), all_in_import_price=[0.1] * N, exclusive_relax_steps=relax
    )
    assert 3 not in exclusive_steps(problem)
    assert len(exclusive_steps(problem)) == DEPART - 1


def test_feasible_need_is_met_before_departure() -> None:
    problem = _flat_night(_loads(), all_in_import_price=[0.10] * N)
    plan = solve_plan(problem)
    ev = problem.loads[0]
    kw = np.array(plan.loads["ev"])
    assert kw[:DEPART].sum() * DT * ev.efficiency >= 16.0 - 1e-4
    assert np.all(np.abs(kw[DEPART:]) <= TOL)
    assert plan.comfort_slack_kwh.get("ev", 0.0) <= 1e-6


def test_infeasible_need_keeps_the_shortfall_and_still_plans() -> None:
    # 40 kWh cannot be delivered by 08:00 at 7 kW (56 kWh max, but the boiler's
    # legionella cycle also needs quarters): the EV falls short, the plan exists.
    problem = _flat_night(
        [_ev(required_kwh=40.0, soft_target_kwh=40.0), _boiler()],
        all_in_import_price=[0.10] * N,
    )
    plain = _flat_night(
        [_ev(required_kwh=40.0, soft_target_kwh=40.0), _boiler()],
    )
    plan, base = solve_plan(problem), solve_plan(plain)
    assert plan.status == "Optimal"
    assert _overlaps(plan, problem) == []
    assert np.array(plan.loads["ev"])[:DEPART].sum() > 0
    assert plan.comfort_slack_kwh.get("ev", 0.0) == pytest.approx(
        base.comfort_slack_kwh.get("ev", 0.0), abs=1e-6
    )


def _tight_boiler() -> BoilerBufferLoad:
    # Hard legionella target at step 8 needs boiler quarters inside the EV window.
    return _boiler(
        legionella_min_c=60.0,
        legionella_by_step=8,
        start_temp_c=50.0,
    )


def test_relaxation_step_one_drops_the_ev_hard_minimum_first() -> None:
    # EV hard minimum fills every quarter before step 8; the boiler hard
    # legionella target needs quarters there too: exclusive is infeasible.
    ev = _ev(departure_step=8, required_kwh=14.0, min_kwh=14.0, soft_target_kwh=14.0)
    problem = _flat_night([ev, _tight_boiler()], all_in_import_price=[0.1] * N)
    raw = build_and_solve(problem)
    assert raw.exclusivity_relaxed == "ev_need"
    assert raw.exclusive_steps  # still exclusive after the first relaxation
    # the legionella floor was never relaxed
    boiler = problem.loads[1]
    temp = raw.load_values["boiler"][N + 8]  # boiler_temp_8
    assert temp >= boiler.legionella_min_c - 1e-6
    # the EV delivered less than its former minimum
    delivered = raw.load_kw["ev"].sum() * DT
    assert delivered < 14.0 - 1e-3


def test_relaxation_step_two_lifts_the_rule_when_ev_need_is_not_enough() -> None:
    # A hard comfort row on the EV cannot be dropped by step one: the rule goes.
    ev = _ev(departure_step=8, required_kwh=14.0, soft_target_kwh=14.0)
    problem = _flat_night(
        [ev, _tight_boiler()],
        all_in_import_price=[0.1] * N,
        comfort=(ComfortRequirement("ev", 8, hard_min_kwh=14.0),),
    )
    raw = build_and_solve(problem)
    assert raw.exclusivity_relaxed == "lifted"
    assert raw.exclusive_steps == ()
    assert raw.load_values["boiler"][N + 8] >= 60.0 - 1e-6


def test_reserve_floor_is_never_relaxed() -> None:
    ev = _ev(departure_step=8, required_kwh=14.0, min_kwh=14.0, soft_target_kwh=14.0)
    problem = _flat_night([ev, _tight_boiler()], all_in_import_price=[0.1] * N)
    raw = build_and_solve(problem)
    floor = BAT.capacity_kwh * BAT.min_soc_frac
    assert raw.soc_kwh.min() >= floor - 1e-6


def test_import_limit_holds_every_quarter() -> None:
    problem = _flat_night(_loads(), all_in_import_price=[0.10] * N, max_import_kw=9.0)
    plan = solve_plan(problem)
    assert max(s.import_kwh for s in plan.steps) <= 9.0 * DT + 1e-6
    assert _overlaps(plan, problem) == []


def test_without_an_ev_load_the_plan_is_identical() -> None:
    loads = [_boiler()]
    plain = solve_plan(_flat_night(loads))
    with_field = solve_plan(_flat_night(loads, all_in_import_price=[0.1] * N))
    assert exclusive_steps(_flat_night(loads, all_in_import_price=[0.1] * N)) == ()
    assert [s.import_kwh for s in with_field.steps] == [
        s.import_kwh for s in plain.steps
    ]
    assert with_field.loads == plain.loads


def test_default_leaves_the_battery_rows_and_reserve_unchanged() -> None:
    # Default (field absent) is the plain LP, also with an EV load present.
    problem = _flat_night(_loads())
    assert problem.all_in_import_price is None
    assert exclusive_steps(problem) == ()
    raw = build_and_solve(problem)
    assert raw.exclusivity_relaxed == "" and raw.exclusive_steps == ()
    plan_a = solve_plan(problem)
    plan_b = solve_plan(replace(problem, exclusive_relax_steps=None))
    assert [s.grid_charge_kwh for s in plan_a.steps] == [
        s.grid_charge_kwh for s in plan_b.steps
    ]
    assert [s.soc_kwh for s in plan_a.steps] == [s.soc_kwh for s in plan_b.steps]


def test_length_mismatch_is_rejected() -> None:
    with pytest.raises(ValueError, match="all_in_import_price"):
        solve_plan(_flat_night(_loads(), all_in_import_price=[0.1] * (N - 1)))


def test_builder_with_all_in_prices_sets_the_field_only_with_an_ev() -> None:
    base = _flat_night([_boiler()])
    prices = [0.12] * N
    with_ev = JointProblemBuilder(base).add_ev(_ev()).with_all_in_prices(prices).build()
    assert tuple(with_ev.all_in_import_price) == tuple(prices)
    no_ev = JointProblemBuilder(base).with_all_in_prices(prices).add_ev(None).build()
    assert no_ev.all_in_import_price is None
    via_shadow = shadow_joint_problem(base, _ev(), None, None, None, prices)
    assert tuple(via_shadow.all_in_import_price) == tuple(prices)
    assert shadow_joint_problem(base, _ev()).all_in_import_price is None
