"""EV quarters: battery discharge is capped at the house load without the EV.

Invented data only. Entry point: ``JointProblemBuilder`` (the joint builder).
"""

from __future__ import annotations

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.assets import EvCharger
from custom_components.alpha_ems_manager.ems.insight import shadow_joint as sj
from custom_components.alpha_ems_manager.ems.insight.shadow_joint_report import (
    shadow_joint_block,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.ems_bridge import (
    JointProblemBuilder,
    solve_joint,
)
from tests.ems.lp_scenario_helpers import battery, make_problem

N = 12
EV_STEPS = 6
LOAD = 0.1
TOL = 1e-6


def _ev(**kw) -> EvCharger:
    base = {
        "steps": N,
        "plugged_in": True,
        "departure_step": EV_STEPS,
        "required_kwh": 4.0,
        "power_min_kw": 1.4,
        "power_max_kw": 7.0,
    }
    base.update(kw)
    return EvCharger(**base)


def _base(**extra):
    bat = battery(capacity_kwh=8.0, wear=0.0)
    return make_problem([0.5] * N, [0.2] * N, [LOAD] * N, [0.0] * N, bat, 8.0, **extra)


def _discharge(plan):
    return np.array([s.discharge_ac_kwh for s in plan.steps])


def test_ev_quarters_discharge_capped_at_house_load():
    plan = JointProblemBuilder(_base()).add_ev(_ev()).solve()
    d = _discharge(plan)
    assert (d[:EV_STEPS] <= LOAD + TOL).all()
    assert sum(sum(i.kw) for i in plan.intents.values()) > 0


def test_quarters_without_ev_keep_discharge_behaviour():
    base = _base()
    free = build_and_solve(base)
    joint = JointProblemBuilder(base).add_ev(_ev()).build()
    assert joint.discharge_house_only_steps == (True,) * EV_STEPS + (False,) * (
        N - EV_STEPS
    )
    assert JointProblemBuilder(base).build().discharge_house_only_steps is None
    on = _discharge(solve_joint(joint))
    assert free.discharge_ac_kwh.sum() > 0
    # quarters without the EV are not capped: discharge may exceed the load
    assert (on[EV_STEPS:] > LOAD + 0.05).any()


def test_high_ev_load_stays_feasible_with_import_limit():
    # 11 kW charger, 12 kW import limit: import covers the EV, rows hold
    base = _base(max_import_kw=12.0)
    ev = _ev(power_max_kw=11.0, required_kwh=8.0)
    plan = JointProblemBuilder(base).add_ev(ev).solve()
    assert plan.status in ("optimal", "ok") or plan.steps
    assert sum(sum(i.kw) for i in plan.intents.values()) * 0.25 >= 7.0
    assert (_discharge(plan)[:EV_STEPS] <= LOAD + TOL).all()
    assert all(s.import_kwh <= 12.0 * 0.25 + TOL for s in plan.steps)


def test_row_disabled_discharge_exceeds_house_load():
    # mutation proof: without the row the battery feeds the car
    joint = JointProblemBuilder(_base()).add_ev(_ev()).build()
    off = JointProblemBuilder(_base()).add_ev(_ev()).build()
    from dataclasses import replace

    off = replace(off, discharge_house_only_steps=None)
    assert joint.discharge_house_only_steps is not None
    d_off = _discharge(solve_joint(off))
    assert (d_off[:EV_STEPS] > LOAD + 0.05).any()


def test_battery_to_car_zero_when_obeyed_and_positive_when_not():
    from dataclasses import replace

    on = JointProblemBuilder(_base()).add_ev(_ev()).build()
    off = replace(on, discharge_house_only_steps=None)
    ok = sj.from_plan(solve_joint(on), on.step_h, 1.4, on.load_kwh)
    bad = sj.from_plan(solve_joint(off), off.step_h, 1.4, off.load_kwh)
    assert ok.battery_to_car_kwh == pytest.approx(0.0, abs=TOL)
    assert ok.battery_to_car_quarters == 0
    assert bad.battery_to_car_kwh > 0.05
    assert bad.battery_to_car_quarters > 0
    block = shadow_joint_block(bad)
    assert block["battery_to_car_kwh"] > 0
    assert block["battery_to_car_quarters"] == bad.battery_to_car_quarters


def test_reserve_floor_and_cutoff_not_written():
    # the row only caps discharge: the battery spec floors are never touched
    base = _base()
    joint = JointProblemBuilder(base).add_ev(_ev()).build()
    assert joint.battery == base.battery
    assert joint.emergency_floor_frac == base.emergency_floor_frac
