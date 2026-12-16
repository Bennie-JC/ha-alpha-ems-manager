"""Battery export prices wear on incremental throughput (invented data).

* (a) Wear is charged once per cycle: a coefficient on the discharge columns
  only, and a cycle whose spread is 1.5 x wear still runs (twice the wear
  would remove it).
* (b) Exporting versus serving the house with the same discharged energy
  carries the same wear, so wear cancels and only the export margin decides.
* (c) An extra grid-charged cycle that is discharged to export carries the full
  wear: the LP exports only above ``cost + wear x incremental discharge +
  margin``.

Efficiency is 1.0 in (a) and (c) so the threshold is exact. (b) and (c) run in
the three emergency-reserve states: off, on and not raised, on and raised.
"""

from __future__ import annotations

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import Problem, build_and_solve
from custom_components.alpha_ems_manager.ems.optimizer import model as m

from ..integration.conftest import requires_solver

pytestmark = requires_solver

CAP = 10.0
MIN_SOC = 0.1
INV = InverterSpec(max_ac_kw=20.0, curtail_supported=False)
FLOORS = {
    "off": None,
    "on_not_raised": (MIN_SOC, MIN_SOC),
    "on_raised": (0.3, 0.3),
}


def _battery(eta: float, wear: float) -> BatterySpec:
    return BatterySpec(
        capacity_kwh=CAP,
        min_soc_frac=MIN_SOC,
        max_soc_frac=0.9,
        bands=(EfficiencyBand(20.0, eta, eta),),
        wear_eur_per_dc_kwh=wear,
    )


def _floor_frac(floor) -> float:
    return floor[0] if floor else MIN_SOC


def test_a_wear_is_a_coefficient_on_the_discharge_columns_only() -> None:
    eta, w = 0.9, 0.08
    problem = Problem(
        steps=4,
        step_h=0.25,
        import_price=[0.1] * 4,
        export_price=[0.0] * 4,
        load_kwh=[0.0] * 4,
        pv_kwh=[0.0] * 4,
        battery=_battery(eta, w),
        inverter=INV,
        soc0_kwh=0.0,
    )
    idx = m._index(problem)
    wear = m._objective(problem, idx)["wear"]
    assert wear[idx["discharge_ac"]] == pytest.approx(w / eta)
    mask = np.ones(wear.shape, dtype=bool)
    mask[idx["discharge_ac"].ravel()] = False
    assert not wear[mask].any()


def _cycle(spread_over_wear: float, wear: float):
    """Grid-charge at 0.10, serve the load at 0.10 + spread; eta 1."""
    problem = Problem(
        steps=2,
        step_h=0.25,
        import_price=[0.10, 0.10 + spread_over_wear * wear],
        export_price=[0.0, 0.0],
        load_kwh=[0.0, 2.0],
        pv_kwh=[0.0, 0.0],
        battery=_battery(1.0, wear),
        inverter=INV,
        soc0_kwh=CAP * MIN_SOC,
    )
    sol = build_and_solve(problem)
    assert sol.status == "Optimal"
    return float(sol.discharge_ac_kwh.sum())


def test_a_wear_is_charged_once_per_cycle_not_per_leg() -> None:
    wear = 0.10
    # Spread 1.5 x wear: profitable if wear is charged once, not if twice.
    assert _cycle(1.5, wear) > 1.0
    # Spread 0.5 x wear: not profitable even once.
    assert _cycle(0.5, wear) == pytest.approx(0.0, abs=1e-6)


# --- (b) same discharge: export versus self-consumption ----------------------

ETA_B = 0.95
EXPORT_B = 0.3515
SELF_B = 0.345
GAP = EXPORT_B - SELF_B


def _same_discharge(margin: float, wear: float, floor):
    frac = _floor_frac(floor)
    problem = Problem(
        steps=2,
        step_h=0.25,
        import_price=[EXPORT_B + 0.01, SELF_B],
        export_price=[EXPORT_B, 0.0],
        load_kwh=[0.0, 1.0],
        pv_kwh=[0.0, 0.0],
        battery=_battery(ETA_B, wear),
        inverter=INV,
        # Exactly what the evening load needs above the floor: both uses
        # compete for the same discharged kWh.
        soc0_kwh=CAP * frac + 1.0 / ETA_B,
        allow_grid_charging=False,
        export_margin_eur_kwh=margin,
        emergency_floor_frac=floor,
    )
    sol = build_and_solve(problem)
    assert sol.status == "Optimal"
    # The higher (raised) floor wins: the plan never goes below it.
    assert float(np.min(sol.soc_kwh)) >= CAP * frac - 1e-6
    return float(np.sum(sol.export_kwh))


@pytest.mark.parametrize("wear", [0.0, 0.03])
@pytest.mark.parametrize("floor", FLOORS.values(), ids=FLOORS.keys())
def test_b_wear_cancels_and_only_the_margin_decides(floor, wear) -> None:
    # Margin just below the gap: export wins; just above: self-consumption wins,
    # at the same thresholds with and without a (large) wear.
    assert _same_discharge(GAP - 1e-4, wear, floor) > 0.5
    assert _same_discharge(GAP + 1e-4, wear, floor) == pytest.approx(0.0, abs=1e-4)


# --- (c) extra grid-charged cycle for export ---------------------------------

CHARGE = 0.10
WEAR_C = 0.05
MARGIN_C = 0.02
THRESHOLD = CHARGE + WEAR_C + MARGIN_C  # eta 1.0: cost + wear + margin


def _extra_cycle_export(export_price: float, floor) -> float:
    frac = _floor_frac(floor)
    problem = Problem(
        steps=2,
        step_h=0.25,
        import_price=[CHARGE, export_price + 0.01],
        export_price=[0.0, export_price],
        load_kwh=[0.0, 0.0],
        pv_kwh=[0.0, 0.0],
        battery=_battery(1.0, WEAR_C),
        inverter=INV,
        soc0_kwh=CAP * frac,
        allow_grid_charging=True,
        export_margin_eur_kwh=MARGIN_C,
        emergency_floor_frac=floor,
    )
    sol = build_and_solve(problem)
    assert sol.status == "Optimal"
    # The higher (raised) floor wins: the plan never goes below it.
    assert float(np.min(sol.soc_kwh)) >= CAP * frac - 1e-6
    return float(np.sum(sol.export_kwh))


@pytest.mark.parametrize("floor", FLOORS.values(), ids=FLOORS.keys())
def test_c_extra_cycle_export_needs_wear_plus_margin(floor) -> None:
    # Below the threshold the full wear plus margin is not covered: no cycle.
    assert _extra_cycle_export(THRESHOLD - 0.005, floor) == pytest.approx(0.0, abs=1e-4)
    # Above it the grid-charged cycle is exported.
    assert _extra_cycle_export(THRESHOLD + 0.005, floor) > 1.0
    # Wear alone (without the margin) is not enough: the margin is part of it.
    assert _extra_cycle_export(CHARGE + WEAR_C + 0.5 * MARGIN_C, floor) == (
        pytest.approx(0.0, abs=1e-4)
    )
