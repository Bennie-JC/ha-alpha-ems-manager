"""The LP never grid-charges at price p when a later use is worth less than p.

Invented data only. Property: charging at a quarter priced ``p`` is only
rational when the best later value of the stored energy (a later in-horizon
import price it avoids, or the terminal slope) times the round-trip
efficiency, minus wear, exceeds ``p``. Exception: reserve recovery, where a
floor above the start SoC forces charging. Emergency-reserve states are
parametrised: off, on-not-raised and on-raised.
"""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.optimizer import (
    TerminalValue,
    build_and_solve,
)
from tests.ems.lp_scenario_helpers import (
    battery,
    later_terminal,
    make_problem,
)

N = 12
SPIKE = 0.60
CHEAP = 0.08
LATE = 0.20  # a later, still cheaper, quarter that could be served by storage
EFF = 0.95  # one-way efficiency of the test battery
WEAR = 0.02
FLOOR_STEP = 8  # the raised floor applies from this quarter on


def _prices() -> list[float]:
    # spike first, then moderate quarters, a cheap dip, then a later quarter
    p = [SPIKE, SPIKE, 0.25, 0.22, CHEAP, CHEAP, 0.15, 0.15, LATE, LATE, LATE, LATE]
    assert len(p) == N
    return p


def _terminal(kind: str, bat) -> TerminalValue | None:
    if kind == "none":
        return None
    if kind == "low":
        # tail prices below the spike: value of kept energy stays below SPIKE
        return later_terminal([0.2] * 24, [0.05] * 24, 4.0, 0.0, bat)
    if kind == "low_confidence_flat":
        # low-confidence tail: a flat, uncertain price near the horizon mean
        return later_terminal([0.30] * 24, [0.05] * 24, 6.0, 0.0, bat)
    raise AssertionError(kind)


def _floor(state: str) -> tuple[float, ...] | None:
    if state == "off":
        return None
    if state == "not_raised":
        return (0.0,) * N  # the physical floor: no effect
    if state == "raised":
        return (0.0,) * FLOOR_STEP + (0.5,) * (N - FLOOR_STEP)
    raise AssertionError(state)


def _solve(terminal_kind: str, state: str, load: float = 0.1):
    bat = battery()
    extra = {}
    floor = _floor(state)
    if floor is not None:
        extra["emergency_floor_frac"] = floor
    problem = make_problem(
        _prices(),
        [0.03] * N,
        [load] * N,
        [0.0] * N,
        bat,
        soc0_kwh=0.0,
        terminal=_terminal(terminal_kind, bat),
        **extra,
    )
    return build_and_solve(problem), bat


def _grid_charged_steps(sol, bat, tol=1e-6):
    return [t for t, c in enumerate(sol.charge_ac_kwh) if c > tol]


@pytest.mark.parametrize("state", ["off", "not_raised", "raised"])
@pytest.mark.parametrize("terminal_kind", ["none", "low", "low_confidence_flat"])
def test_no_charge_at_spike_when_later_value_is_lower(terminal_kind, state):
    sol, bat = _solve(terminal_kind, state)
    best_later = max(_prices()[2:])
    terminal = _terminal(terminal_kind, bat)
    if terminal is not None:
        best_later = max(best_later, terminal.slopes_eur_kwh[0])
    assert best_later * EFF * EFF - WEAR < SPIKE  # precondition of the property
    for t in (0, 1):
        assert sol.charge_ac_kwh[t] < 1e-6, (terminal_kind, state, t)


@pytest.mark.parametrize("terminal_kind", ["none", "low", "low_confidence_flat"])
def test_raised_floor_is_recovered_at_the_cheapest_quarter(terminal_kind):
    sol, bat = _solve(terminal_kind, "raised")
    # the floor of 50 % (4 kWh DC) must be met from FLOOR_STEP on ...
    assert sol.soc_kwh[FLOOR_STEP] >= 0.5 * bat.capacity_kwh - 1e-6
    # ... and the charging avoids the spike and the moderate quarters; the
    # 1 kWh/quarter charge limit spreads it over the cheapest quarters
    steps = _grid_charged_steps(sol, bat)
    assert steps, "reserve recovery must charge"
    assert all(_prices()[t] < 0.25 for t in steps), steps
    assert {4, 5} <= set(steps)  # the two cheapest quarters are used in full


@pytest.mark.parametrize("terminal_kind", ["none", "low"])
def test_immediate_raised_floor_charges_only_to_the_floor(terminal_kind):
    bat = battery()
    problem = make_problem(
        _prices(),
        [0.03] * N,
        [0.1] * N,
        [0.0] * N,
        bat,
        soc0_kwh=0.0,
        terminal=_terminal(terminal_kind, bat),
        emergency_floor_frac=(0.25,) * N,
    )
    sol = build_and_solve(problem)
    floor_kwh = 0.25 * bat.capacity_kwh
    # the higher floor wins: the SoC never drops below it once reachable
    # (the applied floor is capped to the max-charge reach of the first steps)
    assert min(sol.soc_kwh[3:]) >= floor_kwh - 1e-6
    # recovery charge at the spike is capped by what the floor needs
    # (reserve recovery is the one allowed reason to charge at the spike)
    dc_in = sum(sol.charge_ac_kwh[:2]) * EFF
    assert dc_in <= floor_kwh + 1e-6
