"""The calendar-limited marginal wear value decides whether the LP cycles."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import Problem, build_and_solve
from custom_components.alpha_ems_manager.ems.optimizer.wear_derivation import (
    resolve_wear_dc,
)

ETA = 0.887**0.5
CAPACITY = 22.692
SPREAD = 0.068
LOW = 0.30
OPTIONS = {
    "battery_investment_eur": 11000.0,
    "battery_subsidy_eur": 1250.0,
    "battery_expected_life_cycles": 10000,
}
N = 48


def _charged_kwh(wear: float) -> float:
    battery = BatterySpec(
        bands=(EfficiencyBand(5.0, ETA, ETA),),
        wear_eur_per_dc_kwh=wear,
        capacity_kwh=CAPACITY,
    )
    imp = [LOW] * 24 + [LOW + SPREAD] * 24
    problem = Problem(
        steps=N,
        step_h=0.5,
        import_price=imp,
        export_price=[0.0] * N,
        load_kwh=[0.0] * 24 + [1.0] * 24,
        pv_kwh=[0.0] * N,
        battery=battery,
        inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        soc0_kwh=0.2 * CAPACITY,
    )
    return float(build_and_solve(problem).charge_ac_kwh.sum())


def _wear(cpy_est: float | None) -> tuple[float, float]:
    got = resolve_wear_dc(OPTIONS, CAPACITY, "system", ETA, ETA, None, cpy_est)
    return got.eur_per_dc_kwh, got.inputs["marginal_factor"]


def test_low_observed_use_makes_the_lp_charge_and_the_plain_average_does_not() -> None:
    wear_low, factor_low = _wear(260.0)
    wear_plain, factor_plain = _wear(None)
    assert factor_low < 0.6
    assert factor_plain == 1.0
    assert wear_plain == pytest.approx(0.04297, abs=1e-4)
    assert _charged_kwh(wear_low) > 1.0
    assert _charged_kwh(wear_plain) == pytest.approx(0.0, abs=1e-6)
