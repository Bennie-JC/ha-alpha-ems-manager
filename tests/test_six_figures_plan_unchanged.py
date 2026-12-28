"""Deriving the six finance figures never changes the battery plan."""

from __future__ import annotations

import numpy as np

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.insight.day_history import FinanceDay
from custom_components.alpha_ems_manager.ems.insight.six_figures import six_figures
from custom_components.alpha_ems_manager.ems.optimizer import (
    Problem,
    build_and_solve,
)

N = 6


def _night_problem(wear: float) -> Problem:
    """Six-step night: evening-high, night-low prices, no PV."""
    return Problem(
        steps=N,
        step_h=1.0,
        import_price=[0.30, 0.05, 0.10, 0.60, 0.50, 0.55],
        export_price=[0.0] * N,
        load_kwh=[1.0] * N,
        pv_kwh=[0.0] * N,
        battery=BatterySpec(
            capacity_kwh=10.0,
            min_soc_frac=0.1,
            max_soc_frac=0.9,
            bands=(EfficiencyBand(5.0, 1.0, 1.0),),
            wear_eur_per_dc_kwh=wear,
        ),
        inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        soc0_kwh=5.0,
        emergency_floor_frac=(0.2,) * N,
        block_arbitrage=False,
    )


def test_battery_plan_equal_before_and_after_six_figures() -> None:
    before = build_and_solve(_night_problem(0.01))
    out = six_figures(
        [FinanceDay(date="2026-03-01", cash_saving_eur=2.0, wear_eur=0.5)],
        lambda d: "r",
    )
    assert out["day"]["by_regime"]["r"]["net_return_eur"]["value"] == 1.5
    after = build_and_solve(_night_problem(0.01))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
