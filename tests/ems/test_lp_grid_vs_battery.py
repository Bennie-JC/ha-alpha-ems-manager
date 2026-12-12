"""End-to-end proof that the LP picks grid or battery by break-even."""

from __future__ import annotations

from itertools import pairwise

import pytest

from custom_components.alpha_ems_manager.ems.tariffs.model import (
    breakeven_later_price,
)
from tests.ems.lp_scenario_helpers import battery, solve_lp

ETA = 0.95
CHEAP = 0.10
LOAD_KWH = 0.8
MARGIN = 0.01
WEARS = (0.0, 0.02, 0.07)


def _break_even(wear: float) -> float:
    return breakeven_later_price(CHEAP, ETA * ETA, ETA * wear)


def _cycle(wear: float, later_price: float, soc0: float = 0.0):
    """Quarter 0 is cheap without load, quarter 1 carries the load."""
    bat = battery(wear=wear)
    return solve_lp(
        [CHEAP, later_price], [0.0, 0.0], [0.0, LOAD_KWH], [0.0, 0.0], bat, soc0
    )


@pytest.mark.parametrize("wear", WEARS)
def test_below_break_even_uses_grid_only(wear: float) -> None:
    sol = _cycle(wear, _break_even(wear) - MARGIN)
    assert sum(sol.charge_ac_kwh) == pytest.approx(0.0, abs=1e-6)
    assert sum(sol.discharge_ac_kwh) == pytest.approx(0.0, abs=1e-6)
    assert sol.import_kwh[1] == pytest.approx(LOAD_KWH, abs=1e-6)


@pytest.mark.parametrize("wear", WEARS)
def test_above_break_even_cycles(wear: float) -> None:
    sol = _cycle(wear, _break_even(wear) + MARGIN)
    assert sol.charge_ac_kwh[0] > 0.1
    assert sol.discharge_ac_kwh[1] > 0.1
    assert not sol.simultaneous_steps


def test_break_even_rises_with_wear() -> None:
    be = [_break_even(w) for w in WEARS]
    assert be == sorted(be)
    assert len(set(be)) == len(be)


def test_higher_wear_never_increases_discharge() -> None:
    later = _break_even(0.0) + 0.05
    discharged = [sum(_cycle(w, later).discharge_ac_kwh) for w in WEARS]
    assert discharged[0] > 0.1
    for lower, higher in pairwise(discharged):
        assert higher <= lower + 1e-6


@pytest.mark.parametrize("wear", [0.02, 0.07])
def test_stored_energy_stays_when_later_price_below_discharge_cost(
    wear: float,
) -> None:
    # Stored energy has no source cost, only wear and discharge loss.
    discharge_cost = breakeven_later_price(0.0, ETA, wear)
    soc0 = 2.0
    below = _cycle(wear, discharge_cost - MARGIN, soc0)
    above = _cycle(wear, discharge_cost + MARGIN, soc0)
    assert sum(below.discharge_ac_kwh) == pytest.approx(0.0, abs=1e-6)
    assert sum(above.discharge_ac_kwh) > 0.1
