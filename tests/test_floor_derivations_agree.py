"""Every reserve floor derivation gives the same kWh for the same settings.

One synthetic battery (10 kWh, 20 % manual minimum) and three reserve states:
off, on but not raised (the reserve is at or below the manual minimum) and on
and raised (the reserve is above it, so the higher floor rules). Each of the
six derivations is built through its public function and compared in kWh.

Rounding tolerance: the write floor reaches the device as a whole percent
(``rounded_cutoff_percent``), so ``capacity_kwh * 0.5 / 100`` is the most the
one-percent register granularity may move a floor when it rounds to nearest.
The production rule is ``ceil(floor) + 1`` (always above the floor, never
below), which is a deliberate safety margin of 1..2 percent and therefore does
NOT fit that tolerance: that case is a strict xfail below and is reported in
the PR. The unrounded ``write_floor_percent`` is compared exactly.
"""

from __future__ import annotations

import dataclasses
from types import SimpleNamespace

import numpy as np
import pytest

from custom_components.alpha_ems_manager.battery import BatteryReserve
from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import Problem, solve_plan
from custom_components.alpha_ems_manager.ems.optimizer import model as m
from custom_components.alpha_ems_manager.ems.reserve_model.rounding import (
    rounded_cutoff_percent,
)
from custom_components.alpha_ems_manager.ems_runtime.shadow import _write_floor_kwh

CAPACITY = 10.0
MIN_SOC_PERCENT = 20.0
N = 8
#: Half a percent of the capacity: the tolerance for a nearest-rounded floor.
ROUND_TOL_KWH = CAPACITY * 0.5 / 100.0

#: state -> (reserve in kWh or None when the feature is off, expected floor kWh)
STATES = {
    "off": (None, 2.0),
    "on_not_raised": (1.5, 2.0),
    "on_raised": (4.0, 4.0),
}


def _problem(reserve_kwh: float | None) -> Problem:
    battery = BatterySpec(
        capacity_kwh=CAPACITY,
        min_soc_frac=MIN_SOC_PERCENT / 100.0,
        max_soc_frac=0.95,
    )
    frac = None
    if reserve_kwh is not None:
        # The runner sends max(manual minimum, reserve) as the emergency floor.
        frac = (max(battery.min_soc_frac, reserve_kwh / CAPACITY),) * N
    return Problem(
        steps=N,
        step_h=0.25,
        import_price=[0.4] * N,
        export_price=[0.05] * N,
        # Heavy load: the plan drains the battery down to whatever floor rules.
        load_kwh=[1.5] * N,
        pv_kwh=[0.0] * N,
        battery=battery,
        inverter=InverterSpec(max_ac_kw=5.0, curtail_supported=False),
        soc0_kwh=6.0,
        emergency_floor_frac=frac,
        recovery_floor_frac=frac if frac is not None else (battery.min_soc_frac,) * N,
        # Grid charging is allowed with a write path so the shortfall is live.
        allow_grid_charging=True,
        grid_charge_write_path=True,
    )


def _reserve(reserve_kwh: float | None) -> BatteryReserve:
    protection = MIN_SOC_PERCENT
    floor = (
        protection
        if reserve_kwh is None
        else max(protection, reserve_kwh / CAPACITY * 100.0)
    )
    return BatteryReserve(
        configured_min_soc_percent=protection,
        effective_min_soc_percent=protection,
        source="configured",
        discharge_floor_percent=None if reserve_kwh is None else floor,
    )


def _coord(reserve_kwh: float | None, floor_kwh: float) -> SimpleNamespace:
    """A minimal synthetic coordinator: just what the two readers touch."""
    reserve = _reserve(reserve_kwh)
    limits = SimpleNamespace(energy_for_soc=lambda pct: pct / 100.0 * CAPACITY)
    plan = SimpleNamespace(state=SimpleNamespace(limits=limits), reserve=reserve)
    # The LP plan keeps the battery at the floor: its lowest stored energy.
    steps = [SimpleNamespace(soc_kwh=floor_kwh + 1.0)] * (N - 1)
    steps.append(SimpleNamespace(soc_kwh=floor_kwh))
    view = SimpleNamespace(soc0_kwh=floor_kwh + 2.0, plan=SimpleNamespace(steps=steps))
    on = reserve_kwh is not None
    decision = SimpleNamespace(
        enabled=on,
        current_reserve_kwh=reserve_kwh if on else None,
        backup_hours=None,
    )
    return SimpleNamespace(
        battery_plan=plan,
        config=SimpleNamespace(
            battery_capacity_kwh=CAPACITY,
            battery_min_soc_percent=MIN_SOC_PERCENT,
        ),
        data={},
        lp_plan_view=lambda: view,
        emergency_reserve=decision,
    )


@pytest.mark.parametrize("state", list(STATES))
def test_all_floor_derivations_agree(state):
    reserve_kwh, expected = STATES[state]
    problem = _problem(reserve_kwh)
    battery = problem.battery
    coord = _coord(reserve_kwh, expected)

    # 1. Battery.min_soc_frac times capacity: the physical floor.
    physical = battery.min_soc_frac * battery.capacity_kwh
    assert physical == pytest.approx(MIN_SOC_PERCENT / 100.0 * CAPACITY)

    # 2. The LP lower bound (soc_lo): the plan never goes below the bound it is
    # given, and with this load it is driven down to it.
    plan = solve_plan(problem)
    lowest = min(s.soc_kwh for s in plan.steps)
    assert lowest == pytest.approx(expected, abs=1e-4)

    # 3. emergency_floor_frac as applied by _applied_floors.
    floors, _ = m._applied_floors(problem, _ub(problem), {}, [], frozenset())
    applied = physical if floors is None else floors[0]
    assert applied == pytest.approx(expected)

    # 4. recovery_floor_frac as used by recovery_shortfall_kwh: the shortfall of
    # an empty-to-floor start is exactly the floor, whatever the start SoC.
    empty = _with(problem, soc0_kwh=0.0, block_arbitrage=True)
    assert m.recovery_shortfall_kwh(empty) == pytest.approx(expected)

    # 5. write_floor_percent (unrounded: exact).
    assert _reserve(reserve_kwh).write_floor_percent / 100.0 * CAPACITY == (
        pytest.approx(expected)
    )

    # 6. The runner's write floor, the reserve_floor_kwh of lp_target_classified.
    # Since #1906 it is the rounded cutoff, where the device really stops, so it
    # is the floor plus the deliberate ceil(floor) + 1 percent margin.
    cutoff = rounded_cutoff_percent(_reserve(reserve_kwh).write_floor_percent)
    assert _write_floor_kwh(coord) == pytest.approx(cutoff / 100.0 * CAPACITY)
    assert expected <= _write_floor_kwh(coord) <= expected + 2 * CAPACITY / 100.0


def _with(problem: Problem, **kw) -> Problem:
    return dataclasses.replace(problem, **kw)


def _ub(problem: Problem):
    # Column upper bounds are only read for charge reach; the floor is below
    # the start SoC in every state here, so an unbounded reach is equivalent.
    return np.full(1, 1e9)


@pytest.mark.parametrize("state", list(STATES))
def test_rounded_write_floor_matches_within_the_tolerance(state):
    """Documents the production margin: ceil(floor) + 1 percent."""
    reserve_kwh, expected = STATES[state]
    pct = _reserve(reserve_kwh).write_floor_percent
    cutoff_kwh = rounded_cutoff_percent(pct) / 100.0 * CAPACITY
    # Never below the floor, and at most 2 percent above it.
    assert expected <= cutoff_kwh <= expected + 2 * CAPACITY / 100.0


@pytest.mark.xfail(
    strict=True,
    reason=(
        "rounded_cutoff_percent is ceil(floor) + 1, a deliberate 1..2 percent "
        "margin above the floor, so it is outside the nearest-rounding "
        "tolerance of capacity * 0.5 / 100"
    ),
)
@pytest.mark.parametrize("state", list(STATES))
def test_rounded_write_floor_within_half_a_percent(state):
    reserve_kwh, expected = STATES[state]
    pct = _reserve(reserve_kwh).write_floor_percent
    cutoff_kwh = rounded_cutoff_percent(pct) / 100.0 * CAPACITY
    assert cutoff_kwh == pytest.approx(expected, abs=ROUND_TOL_KWH)
