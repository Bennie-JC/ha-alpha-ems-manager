"""Regression: a boiler above t_max_c at the legionella step must not make the LP infeasible.

The legionella-step row used to bound ``T[k] <= t_max_c``; with a start above
``t_max_c`` (a legionella peak of 61 C, t_max 60 C) that was infeasible and the
whole plan (battery included) disappeared. Synthetic values only.
"""

from __future__ import annotations

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.assets import BoilerBufferLoad
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.ev import EvCharger
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import Problem, build_and_solve

N = 48
DT = 0.25
CAP = 20.0
MIN_FRAC = 0.40
FLOOR_FRAC = 0.41


@pytest.mark.parametrize("soc0_frac", [0.404, 0.412])
def test_overtemp_boiler_legionella_step_keeps_plan_optimal(soc0_frac: float) -> None:
    boiler = BoilerBufferLoad(
        steps=N,
        step_hours=DT,
        power_max_kw=2.0,
        volume_l=200.0,
        t_min_c=45.0,
        t_max_c=60.0,
        start_temp_c=61.0,
        loss_per_step=0.0,
        t_amb_c=(15.0,) * N,
        draw_kwh_th=(0.0,) * N,
        legionella_min_c=60.0,
        legionella_by_step=1,
        name="boiler",
    )
    ev = EvCharger(
        steps=N,
        plugged_in=True,
        departure_step=N,
        required_kwh=0.0,
        power_min_kw=1.4,
        power_max_kw=7.0,
        step_hours=DT,
        name="ev",
    )
    problem = Problem(
        steps=N,
        step_h=DT,
        # current day only: no next-day prices beyond these 48 quarters
        import_price=[0.10] * 24 + [0.30] * 24,
        export_price=[0.05] * N,
        load_kwh=[0.2] * N,
        pv_kwh=[0.0] * N,
        battery=BatterySpec(
            capacity_kwh=CAP,
            min_soc_frac=MIN_FRAC,
            max_soc_frac=1.0,
            bands=(EfficiencyBand(5.0, 0.95, 0.95),),
        ),
        inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        soc0_kwh=soc0_frac * CAP,
        emergency_floor_frac=(FLOOR_FRAC,) * N,
        loads=[boiler, ev],
    )
    sol = build_and_solve(problem)
    assert sol.soc_kwh is not None
    assert np.all(np.asarray(sol.soc_kwh) >= MIN_FRAC * CAP - 1e-6)
