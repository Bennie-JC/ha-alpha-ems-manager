"""Deliverable energy under an import limit (pure) and the LP stays feasible."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.ev import const as c
from custom_components.alpha_ems_manager.ems.ev.limits import max_deliverable_kwh
from custom_components.alpha_ems_manager.ems.optimizer import Problem, build_and_solve
from custom_components.alpha_ems_manager.ems.planner.ev_inputs import (
    EvState,
    ev_spec_from_state,
)


def test_no_limit_is_charger_power_times_time():
    assert max_deliverable_kwh(7.0, 8, 0.25, 0.9) == pytest.approx(7.0 * 2 * 0.9)


def test_limit_bounds_the_power_with_margin():
    got = max_deliverable_kwh(11.0, 8, 0.25, 1.0, import_limit_kw=3.0)
    assert got == pytest.approx(3.0 * c.IMPORT_LIMIT_MARGIN * 2)


def test_limit_above_charger_power_changes_nothing():
    assert max_deliverable_kwh(3.0, 4, 0.25, 1.0, 50.0) == pytest.approx(3.0)


@pytest.mark.parametrize("steps", [0, -3])
def test_no_time_means_nothing(steps):
    assert max_deliverable_kwh(7.0, steps, 0.25, 1.0, 3.0) == 0.0


def test_garbage_input_gives_zero():
    assert max_deliverable_kwh("x", 4, 0.25, 1.0) == 0.0  # type: ignore[arg-type]
    assert max_deliverable_kwh(7.0, 4, 0.25, 1.0, float("nan")) == 0.0


TZ = ZoneInfo("Europe/Amsterdam")
NOW = datetime(2027, 1, 5, 20, 0, tzinfo=TZ)
OPTS = {
    "ev_planning_enabled": True,
    "ev_departure_time": "02:00:00",  # 24 steps ahead
    "ev_power_min_w": 0.0,
    "ev_power_max_w": 11000.0,
    "ev_battery_kwh": 60.0,
    "ev_soc_entity": "sensor.soc",
    "ev_min_soc": 0.5,
    "ev_target_soc": 0.9,
    "ev_charge_efficiency": 1.0,
    "ev_grid_import_limit_kw": 2.0,
}
STATE = EvState(True, soc=20.0, soc_health="ok")


def test_import_limit_caps_min_and_target_and_the_lp_solves():
    steps = 24
    r = ev_spec_from_state(OPTS, STATE, NOW, steps=steps)
    spec = r.spec
    assert r.reason == "capped_by_import_limit"
    cap = max_deliverable_kwh(11.0, 24, 0.25, 1.0, 2.0)
    assert spec.soft_target_kwh == pytest.approx(cap)
    assert spec.min_kwh == pytest.approx(cap)  # 18 kWh floor, capped
    problem = Problem(
        steps=steps,
        step_h=0.25,
        import_price=[0.2] * steps,
        export_price=[0.0] * steps,
        load_kwh=[0.05] * steps,
        pv_kwh=[0.0] * steps,
        battery=BatterySpec(capacity_kwh=0.001),
        inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        soc0_kwh=0.0001,
        loads=(spec,),
        max_import_kw=2.0,
    )
    sol = build_and_solve(problem)
    assert np.all(sol.import_kwh <= 2.0 * 0.25 + 1e-6)


def test_without_a_limit_the_reason_is_not_the_import_limit():
    r = ev_spec_from_state(
        {k: v for k, v in OPTS.items() if k != "ev_grid_import_limit_kw"},
        STATE,
        NOW,
        steps=24,
    )
    assert r.reason != "capped_by_import_limit"
    assert r.spec.min_kwh == pytest.approx(18.0)
