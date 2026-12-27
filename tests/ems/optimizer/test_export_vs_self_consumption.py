"""Battery export at 0.3515 versus evening self-consumption at 0.345 (invented data).

The gap is 0.0065 EUR/kWh. Wear is the same discharge-side wear for export and
for house supply, so it cancels and only the export margin can decide the case.
"""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest

from custom_components.alpha_ems_manager.const import (
    DEFAULT_BATTERY_EXPORT_MARGIN_EUR_PER_KWH as DEFAULT_MARGIN,
)
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import Problem, build_and_solve
from custom_components.alpha_ems_manager.ems.optimizer.margins import (
    wear_dc_from_ac_option,
)
from custom_components.alpha_ems_manager.ems.tariffs.calculator import floor_feed_in

from ..integration.conftest import requires_solver

pytestmark = requires_solver

ETA = 0.95
EXPORT = 0.3515
SELF_CONSUMPTION = 0.345
GAP = EXPORT - SELF_CONSUMPTION
TOL = 1e-6
# Reserve variants: off, on but not raised (floor at the physical floor), on and
# raised (floor well above the physical floor in every step).
FLOORS = {
    "off": None,
    "on_not_raised": (0.1, 0.1),
    "on_raised": (0.3, 0.3),
}


def _problem(export_price: float, margin: float, floor) -> Problem:
    wear = wear_dc_from_ac_option(0.005, ETA, ETA)
    return Problem(
        steps=2,
        step_h=0.25,
        # Step 0 is the export window; step 1 the evening load. Import must stay
        # at or above export in every step, so step 0 imports above the export.
        import_price=[max(export_price, SELF_CONSUMPTION) + 0.01, SELF_CONSUMPTION],
        export_price=[export_price, 0.0],
        load_kwh=[0.0, 1.0],
        pv_kwh=[0.0, 0.0],
        battery=BatterySpec(
            capacity_kwh=10.0,
            min_soc_frac=0.1,
            max_soc_frac=0.9,
            bands=(EfficiencyBand(20.0, ETA, ETA),),
            wear_eur_per_dc_kwh=wear,
        ),
        inverter=InverterSpec(max_ac_kw=20.0, curtail_supported=False),
        # Exactly the energy the evening load needs above the floor, so export
        # and self-consumption compete for the same kWh.
        soc0_kwh=10.0 * (floor[0] if floor else 0.1) + 1.0 / ETA,
        allow_grid_charging=False,
        export_margin_eur_kwh=margin,
        emergency_floor_frac=floor,
    )


def _solve(export_price: float, margin: float, floor):
    sol = build_and_solve(_problem(export_price, margin, floor))
    assert sol.status == "Optimal"
    return sol


@pytest.mark.parametrize("floor", FLOORS.values(), ids=FLOORS.keys())
def test_margin_zero_reproduces_the_battery_export(floor) -> None:
    sol = _solve(EXPORT, 0.0, floor)
    assert float(np.sum(sol.export_kwh)) > 0.5
    assert sol.discharge_ac_kwh[1] < 0.5


@pytest.mark.parametrize("floor", FLOORS.values(), ids=FLOORS.keys())
def test_margin_001_gives_no_export_and_the_battery_serves_the_load(floor) -> None:
    sol = _solve(EXPORT, 0.01, floor)
    assert float(np.sum(sol.export_kwh)) == pytest.approx(0.0, abs=TOL)
    assert sol.discharge_ac_kwh[1] == pytest.approx(1.0, abs=TOL)
    assert sol.import_kwh[1] == pytest.approx(0.0, abs=TOL)


@pytest.mark.parametrize("floor", FLOORS.values(), ids=FLOORS.keys())
def test_export_at_036_still_exports_with_margin_001(floor) -> None:
    sol = _solve(0.36, 0.01, floor)
    assert float(np.sum(sol.export_kwh)) > 0.5


@pytest.mark.parametrize("floor", FLOORS.values(), ids=FLOORS.keys())
def test_margin_just_above_the_gap_resolves_to_self_consumption(floor) -> None:
    """Boundary: a margin just above the gap gives self-consumption.

    Exactly margin == gap is an exact LP tie on which the solver may return
    either vertex (HiGHS returns the export one), so it is not asserted. The
    boundary is pinned from both sides instead: just above the gap the battery
    serves the load, just below it the battery exports.
    """
    above = _solve(EXPORT, GAP + 1e-5, floor)
    assert float(np.sum(above.export_kwh)) == pytest.approx(0.0, abs=1e-4)
    assert above.discharge_ac_kwh[1] == pytest.approx(1.0, abs=1e-4)
    below = _solve(EXPORT, GAP - 1e-4, floor)
    assert float(np.sum(below.export_kwh)) > 0.5


@pytest.mark.parametrize("floor", FLOORS.values(), ids=FLOORS.keys())
def test_default_margin_prefers_self_consumption_below_it(floor) -> None:
    """A 0.0065 gap is below the 0.02 default: own load wins."""
    sol = _solve(EXPORT, DEFAULT_MARGIN, floor)
    assert float(np.sum(sol.export_kwh)) == pytest.approx(0.0, abs=TOL)
    assert sol.discharge_ac_kwh[1] == pytest.approx(1.0, abs=TOL)


@pytest.mark.parametrize("floor", FLOORS.values(), ids=FLOORS.keys())
def test_default_margin_still_exports_above_it(floor) -> None:
    """A gap of 0.05 is above the 0.02 default: the battery still exports."""
    sol = _solve(SELF_CONSUMPTION + 0.05, DEFAULT_MARGIN, floor)
    assert float(np.sum(sol.export_kwh)) > 0.5


# 2027-shaped synthetic prices: export = max(market + markup, 0.5 x market).
MARKUP_2027 = 0.01815
FLOOR_FRACTION_2027 = 0.5
EVENING_IMPORT_2027 = 0.35
EVENING_MARKET_2027 = 0.18


def _export_2027(market: float) -> float:
    return floor_feed_in(market + MARKUP_2027, market, FLOOR_FRACTION_2027)


def _problem_2027(market, import0: float, margin: float, floor) -> Problem:
    base = _problem(0.0, margin, floor)
    return dataclasses.replace(
        base,
        import_price=[import0, EVENING_IMPORT_2027],
        export_price=[_export_2027(m) for m in market],
    )


def _solve_2027(market0: float, import0: float, floor):
    # Wear is the _problem wear, wear_dc_from_ac_option(0.005, 0.95, 0.95).
    assert DEFAULT_MARGIN == 0.02
    problem = _problem_2027([market0, EVENING_MARKET_2027], import0, 0.02, floor)
    assert problem.battery.wear_eur_per_dc_kwh == pytest.approx(
        wear_dc_from_ac_option(0.005, ETA, ETA)
    )
    # Import is at least export at every step.
    assert all(
        i >= e for i, e in zip(problem.import_price, problem.export_price, strict=True)
    )
    sol = build_and_solve(problem)
    assert sol.status == "Optimal"
    return sol


def test_2027_export_uses_the_markup_branch_for_positive_market() -> None:
    for market in (0.30, 0.45, EVENING_MARKET_2027):
        assert market + MARKUP_2027 > FLOOR_FRACTION_2027 * market
        assert _export_2027(market) == pytest.approx(market + MARKUP_2027)


@pytest.mark.parametrize("floor", FLOORS.values(), ids=FLOORS.keys())
def test_2027_shape_holds_the_battery_for_the_evening(floor) -> None:
    """Export 0.31815 minus margin 0.02 is 0.298, 0.052 below the stored 0.35."""
    sol = _solve_2027(0.30, 0.40, floor)
    assert float(np.sum(sol.export_kwh)) == pytest.approx(0.0, abs=TOL)
    assert sol.discharge_ac_kwh[1] == pytest.approx(1.0, abs=TOL)
    assert sol.import_kwh[1] == pytest.approx(0.0, abs=TOL)


@pytest.mark.parametrize("floor", FLOORS.values(), ids=FLOORS.keys())
def test_2027_shape_exports_when_the_peak_clears_the_stored_value(floor) -> None:
    """Export 0.46815 minus margin 0.02 is 0.448, 0.098 above the stored 0.35."""
    sol = _solve_2027(0.45, 0.60, floor)
    assert float(np.sum(sol.export_kwh)) > 0.5
