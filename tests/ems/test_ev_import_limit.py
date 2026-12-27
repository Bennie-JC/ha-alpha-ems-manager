"""Optional grid import limit (max_import_kw) in the central LP."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
from custom_components.alpha_ems_manager.ems.assets.load import LoadRow, LoadSpec
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import (
    Problem,
    build_and_solve,
    solve_plan,
)
from custom_components.alpha_ems_manager.ems.optimizer.model import SolveError

N = 8
DT = 0.25
LIMIT_KW = 3.0


class EvLoad:
    """Synthetic EV: 0..11 kW per step, wants at least min_kwh in total."""

    def __init__(self, min_kwh):
        self.min_kwh = min_kwh
        self.spec = LoadSpec(
            "ev", steps=N, power_min_kw=0.0, power_max_kw=11.0, step_hours=DT
        )

    def variables(self, n):
        return [f"p{t}" for t in range(n)]

    def bounds(self, n):
        return self.spec.power_bounds_kw()[:n]

    def rows(self, n, offset):
        cols = tuple(range(offset, offset + n))
        return [LoadRow(cols, (DT,) * n, self.min_kwh, math.inf)]

    def contribution_kwh(self, solution):
        return [p * DT for p in solution]


def _problem(loads=(), load_kwh=0.2, soc0=2.0, **kw) -> Problem:
    return Problem(
        steps=N,
        step_h=DT,
        import_price=[0.2] * N,
        export_price=[0.05] * N,
        load_kwh=[load_kwh] * N,
        pv_kwh=[0.0] * N,
        battery=BatterySpec(
            capacity_kwh=10.0,
        ),
        inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        soc0_kwh=soc0,
        loads=loads,
        **kw,
    )


def test_unset_limit_is_identical_to_before() -> None:
    base = build_and_solve(_problem([EvLoad(4.0)]))
    explicit = build_and_solve(_problem([EvLoad(4.0)], max_import_kw=None))
    assert np.array_equal(base.import_kwh, explicit.import_kwh)
    assert base.import_kwh.max() > LIMIT_KW * DT + 1e-6  # the EV would exceed it


def test_limit_caps_import_per_step_with_ev() -> None:
    sol = build_and_solve(_problem([EvLoad(4.0)], max_import_kw=LIMIT_KW))
    assert sol.import_kwh.max() <= LIMIT_KW * DT + 1e-9
    assert sol.import_kwh.sum() > 0.9  # the EV still charges, spread out


@pytest.mark.parametrize("bad", [-1.0, float("nan"), float("inf"), float("-inf")])
def test_invalid_limit_is_rejected(bad: float) -> None:
    with pytest.raises(ValueError, match="max_import_kw"):
        build_and_solve(_problem(max_import_kw=bad))


def test_zero_limit_is_valid() -> None:
    sol = build_and_solve(_problem(max_import_kw=0.0, load_kwh=0.0))
    assert sol.import_kwh.max() <= 1e-9


def test_unreachable_hard_ev_minimum_raises_solve_error() -> None:
    """A hard minimum the cap cannot deliver is the caller's job to cap.

    The solver reports it as SolveError (the existing caller fallback path).
    """
    with pytest.raises(SolveError):
        solve_plan(_problem([EvLoad(50.0)], max_import_kw=LIMIT_KW))


def test_house_load_above_cap_with_low_battery_raises_solve_error() -> None:
    """Home load above the cap and a battery at its floor: balance cannot close."""
    problem = _problem(load_kwh=2.0, soc0=1.0, max_import_kw=LIMIT_KW)
    with pytest.raises(SolveError):
        solve_plan(problem)


def test_problem_infeasible_with_cap_solves_without_it() -> None:
    capped = _problem(load_kwh=2.0, soc0=1.0, max_import_kw=LIMIT_KW)
    with pytest.raises(SolveError):
        solve_plan(capped)
    plan = solve_plan(_problem(load_kwh=2.0, soc0=1.0, max_import_kw=None))
    assert plan is not None


def test_soft_ev_target_shows_shortfall_without_infeasibility() -> None:
    """A load without a hard minimum just delivers less under the cap."""
    sol = build_and_solve(_problem([EvLoad(0.0)], max_import_kw=0.5))
    assert sol.import_kwh.max() <= 0.5 * DT + 1e-9


# --- effective grid import limit (grid_limit.py) ---------------------------

_EV = "ev_grid_import_limit_kw"
_AMPS = "grid_connection_a_per_phase"


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ({}, None),
        ({_EV: None, _AMPS: None}, None),
        ({_EV: "x", _AMPS: "x"}, None),
        ({_AMPS: 25}, 15.525),
        ({_AMPS: "25"}, 15.525),
        ({_EV: 0}, 0.0),
        ({_EV: 12.5}, 12.5),
        ({_EV: 14, _AMPS: 25}, 14.0),
        ({_EV: 20, _AMPS: 25}, 15.525),
        ({_EV: 0, _AMPS: 25}, 0.0),
        ({_EV: True, _AMPS: True}, None),
        ({_EV: float("nan"), _AMPS: float("nan")}, None),
        ({_EV: -3, _AMPS: -25}, None),
        ({_EV: -3, _AMPS: 25}, 15.525),
        ({_EV: 14, _AMPS: 0}, 14.0),
        ({_EV: 14, _AMPS: float("inf")}, 14.0),
        ({_EV: 14, _AMPS: "abc"}, 14.0),
        ({_EV: 14, _AMPS: True}, 14.0),
    ],
)
def test_effective_import_limit(options, expected) -> None:
    from custom_components.alpha_ems_manager.ems.planner.grid_limit import (
        effective_import_limit_kw,
    )
    from custom_components.alpha_ems_manager.ems_bridge import (
        effective_grid_import_limit_kw,
    )

    for got in (
        effective_import_limit_kw(options, 230.0),
        effective_grid_import_limit_kw(options),
    ):
        if expected is None:
            assert got is None
        else:
            assert got == pytest.approx(expected)


def test_grid_limit_module_is_pure() -> None:
    from custom_components.alpha_ems_manager.ems.planner import grid_limit

    src = Path(grid_limit.__file__).read_text()
    assert "homeassistant" not in src


# --- per-phase charge allowance (phase_charge_limit_kw) ---------------------


def test_phase_charge_limit_kw_example_from_the_issue() -> None:
    """Phase 3 at 5.0 kW, 0.5 kW charge, 25 A x 230 V x 0.9 per phase."""
    from custom_components.alpha_ems_manager.ems.planner.grid_limit import (
        phase_charge_limit,
        phase_charge_limit_kw,
        phase_limit_kw,
    )

    limit = phase_limit_kw(25, 230.0)
    assert limit == pytest.approx(5.175)
    expected = 3 * (5.175 - (5.0 - 0.5 / 3))
    readings = [1.0, 1.0, 5.0]
    assert phase_charge_limit_kw(limit, readings, 0.5) == pytest.approx(expected)
    assert phase_charge_limit_kw(limit, readings, 0.5) == pytest.approx(1.025, abs=1e-3)
    assert phase_charge_limit(limit, readings, 0.5)[1] == 3


def test_phase_charge_limit_skips_unreadable_and_floors_at_zero() -> None:
    from custom_components.alpha_ems_manager.ems.planner.grid_limit import (
        phase_charge_limit_kw,
    )

    assert phase_charge_limit_kw(5.0, [None, None, None], 1.0) is None
    assert phase_charge_limit_kw(5.0, [], 1.0) is None
    assert phase_charge_limit_kw(0.0, [1.0], 1.0) is None
    assert phase_charge_limit_kw(5.0, [None, 2.0, None], 0.0) == pytest.approx(9.0)
    assert phase_charge_limit_kw(5.0, [9.0, None, 1.0], 0.0) == 0.0
    # Negative charge counts as zero; a reading below the share is zero import.
    assert phase_charge_limit_kw(5.0, [0.1, None, None], 3.0) == pytest.approx(15.0)
    assert phase_charge_limit_kw(5.0, [3.0], -4.0) == pytest.approx(6.0)
