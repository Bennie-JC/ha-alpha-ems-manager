"""Night comparison for option ``boiler_draw_lp_consistent`` (issue #5298).

Mode: P0 fix (default on, kill-switch off). Synthetic night problem with a
boiler load: option OFF gives the old plan, option ON gives a lower boiler load
and the battery rows differ only through that lower load.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from custom_components.alpha_ems_manager import ems_runner as r
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import Problem, build_and_solve
from tests.test_boiler_energy_balance import (
    NOW,
    OPTIONS,
    N,
    _coord,
    _days,
    _learned,
    _load_for,
)

MEASURED_KWH_EL = 2.0
SOC_FLOOR_KWH = 1.0


def _inputs(flag):
    coord = _learned(_coord(_days(5, MEASURED_KWH_EL)), flag=flag)
    state, inp = r._boiler_build(coord, OPTIONS, N, NOW)
    assert state == r.BOILER_STATE_ACTIVE
    return inp


def _solve(inp):
    bat = BatterySpec(
        capacity_kwh=10.0,
        min_soc_frac=0.1,
        max_soc_frac=1.0,
        bands=(EfficiencyBand(5.0, 0.95, 0.95),),
        wear_eur_per_dc_kwh=0.02,
    )
    price = [0.05 if k < 32 else 0.30 for k in range(N)]
    raw = build_and_solve(
        Problem(
            steps=N,
            step_h=0.25,
            import_price=price,
            export_price=[0.03] * N,
            load_kwh=[0.2] * N,
            pv_kwh=[0.0] * N,
            battery=bat,
            inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
            soc0_kwh=3.0,
            loads=[_load_for(inp)],
        )
    )
    assert raw.status.lower() == "optimal"
    return raw


def _boiler_kwh(raw):
    return float(np.asarray(raw.load_values["boiler_buffer"][:N]).sum()) * 0.25


def test_option_off_is_the_old_plan_and_on_lowers_the_boiler_load() -> None:
    off, on = _inputs(False), _inputs(True)
    old_th = MEASURED_KWH_EL * r.cop_heating(r.BOILER_AMBIENT_C, r.DEFAULT_COP_HEATING)
    assert sum(off.draw_kwh_th[:96]) == pytest.approx(
        old_th
        - r.BOILER_LOSS_PER_STEP
        * (52.5 - r.BOILER_AMBIENT_C)
        * 200
        * r.WATER_KWH_PER_L_K
        * 96,
        rel=1e-6,
    )
    raw_off, raw_on = _solve(off), _solve(on)
    assert _boiler_kwh(raw_on) < _boiler_kwh(raw_off)
    # Planned boiler electric energy of the ON plan is near the measured value.
    assert _boiler_kwh(raw_on) == pytest.approx(MEASURED_KWH_EL, rel=0.2)


def test_battery_rows_differ_only_through_the_lower_boiler_load() -> None:
    off, on = _inputs(False), _inputs(True)
    raw_on = _solve(on)
    # The OFF configuration fed the ON draw is the ON plan, row for row.
    fed = _solve(replace(off, draw_kwh_th=on.draw_kwh_th))
    assert np.allclose(raw_on.charge_ac_kwh, fed.charge_ac_kwh, atol=1e-6)
    assert np.allclose(raw_on.discharge_ac_kwh, fed.discharge_ac_kwh, atol=1e-6)
    assert np.allclose(raw_on.soc_kwh, fed.soc_kwh, atol=1e-6)
    # No row goes below the configured SoC floor (min_soc_frac 0.1 of 10 kWh).
    for raw in (_solve(off), raw_on):
        assert float(np.min(raw.soc_kwh)) >= SOC_FLOOR_KWH - 1e-6
