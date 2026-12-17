"""Per-step battery flow bounds on ``build_and_solve`` (invented data)."""

from __future__ import annotations

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import (
    Problem,
    SolveError,
    StepFlowBounds,
    build_and_solve,
)

from ..integration.conftest import requires_solver

pytestmark = requires_solver

DT = 0.25
ETA = 0.95
STANDBY = 0.04
ONE_BAND = BatterySpec(
    capacity_kwh=10.0,
    min_soc_frac=0.1,
    max_soc_frac=0.9,
    bands=(EfficiencyBand(5.0, ETA, ETA),),
    standby_kw=STANDBY,
)
# Wear makes surplus discharge cost something, so the LP has a unique optimum.
WORN = BatterySpec(
    capacity_kwh=10.0,
    min_soc_frac=0.1,
    max_soc_frac=0.9,
    bands=(EfficiencyBand(5.0, ETA, ETA),),
    standby_kw=STANDBY,
    wear_eur_per_dc_kwh=0.05,
)
TWO_BANDS = BatterySpec(
    capacity_kwh=10.0,
    min_soc_frac=0.1,
    max_soc_frac=0.9,
    bands=(EfficiencyBand(2.0, 0.97, 0.97), EfficiencyBand(5.0, 0.90, 0.90)),
    standby_kw=STANDBY,
)
INV = InverterSpec(max_ac_kw=20.0, curtail_supported=False)
FLOOR = 1.0


def _problem(battery=ONE_BAND, soc0=5.0, load=(0.0, 0.0, 0.5, 0.5)) -> Problem:
    return Problem(
        steps=4,
        step_h=DT,
        import_price=[0.1, 0.1, 0.4, 0.4],
        export_price=[0.0] * 4,
        load_kwh=list(load),
        pv_kwh=[0.0] * 4,
        battery=battery,
        inverter=INV,
        soc0_kwh=soc0,
    )


def _soc_path_from_flows(problem: Problem, sol, eta_c=ETA, eta_d=ETA):
    soc, path = problem.soc0_kwh, []
    for t in range(problem.steps):
        soc += (
            eta_c * sol.charge_ac_kwh[t]
            - sol.discharge_ac_kwh[t] / eta_d
            - STANDBY * DT
        )
        path.append(soc)
    return np.asarray(path)


def test_ac1_unset_bounds_equal_todays_solution() -> None:
    base = build_and_solve(_problem())
    for kw in ({}, {"step_bounds": {}}):
        sol = build_and_solve(_problem(), **kw)
        assert sol.objective == pytest.approx(base.objective)
        assert np.allclose(sol.charge_ac_kwh, base.charge_ac_kwh)
        assert np.allclose(sol.discharge_ac_kwh, base.discharge_ac_kwh)
        assert np.allclose(sol.import_kwh, base.import_kwh)
        assert np.allclose(sol.soc_kwh, base.soc_kwh)


def test_ac2_fixed_discharge_and_soc_path_follows_the_standby_equation() -> None:
    p = _problem(load=(0.0, 0.0, 1.0, 0.5))
    sol = build_and_solve(
        p,
        step_bounds={
            2: StepFlowBounds(discharge_ac_kwh=(0.7, 0.7)),
            0: StepFlowBounds(charge_ac_kwh=(0.3, 0.3), discharge_ac_kwh=(0.0, 0.0)),
        },
    )
    assert sol.discharge_ac_kwh[2] == pytest.approx(0.7, abs=1e-7)
    assert sol.charge_ac_kwh[0] == pytest.approx(0.3, abs=1e-7)
    assert np.allclose(sol.soc_kwh, _soc_path_from_flows(p, sol), atol=1e-6)


def test_ac2_fixed_discharge_across_two_segments() -> None:
    # 0.9 kWh exceeds the first band (2 kW * 0.25 h = 0.5 kWh): two segments.
    p = _problem(battery=TWO_BANDS, load=(0.0, 0.0, 1.0, 0.0))
    sol = build_and_solve(
        p,
        step_bounds={
            2: StepFlowBounds(discharge_ac_kwh=(0.9, 0.9)),
            3: StepFlowBounds(discharge_ac_kwh=(0.0, 0.0)),
        },
    )
    assert sol.discharge_ac_kwh[2] == pytest.approx(0.9, abs=1e-7)
    dc = 0.5 / 0.97 + 0.4 / 0.90  # the efficient band fills first
    soc_before = sol.soc_kwh[1] - STANDBY * DT
    assert soc_before - sol.soc_kwh[2] == pytest.approx(dc, abs=1e-6)


def test_ac3_rest_step_is_flat_and_later_steps_reoptimise() -> None:
    # Start just above the floor: without the rest the LP charges in steps
    # 0-1 (cheap) and discharges in 2-3 (expensive).
    p = _problem(soc0=1.3)
    base = build_and_solve(p)
    rest = build_and_solve(
        p,
        step_bounds={
            t: StepFlowBounds(charge_ac_kwh=(0.0, 0.0), discharge_ac_kwh=(0.0, 0.0))
            for t in (0, 1)
        },
    )
    assert base.discharge_ac_kwh[2:].sum() > 0.5
    assert rest.soc_kwh[0] == pytest.approx(1.3 - STANDBY * DT, abs=1e-7)
    assert rest.soc_kwh[1] == pytest.approx(1.3 - 2 * STANDBY * DT, abs=1e-7)
    assert rest.charge_ac_kwh[:2].sum() == pytest.approx(0.0, abs=1e-9)
    # Steps 2-3 now only drain what is above the floor; the rest is imported.
    assert rest.discharge_ac_kwh[2:].sum() < base.discharge_ac_kwh[2:].sum() - 0.1
    assert rest.soc_kwh[3] == pytest.approx(FLOOR, abs=1e-6)
    assert rest.import_kwh[2:].sum() > base.import_kwh[2:].sum() + 0.1


@pytest.mark.parametrize(
    ("bound", "expected"),
    [
        ((0.0, 1.0), 0.5),  # optimum (the load) lies inside: picked unchanged
        ((0.1, 0.3), 0.3),  # optimum above the range: upper edge
        ((0.6, 0.9), 0.6),  # optimum below the range: lower edge
    ],
)
def test_ac4_range_lets_the_lp_pick_a_value_inside(bound, expected) -> None:
    p = _problem(battery=WORN)
    sol = build_and_solve(
        p,
        step_bounds={
            2: StepFlowBounds(charge_ac_kwh=(0.0, 0.0), discharge_ac_kwh=bound)
        },
    )
    assert sol.discharge_ac_kwh[2] == pytest.approx(expected, abs=1e-7)
    assert bound[0] - 1e-9 <= sol.discharge_ac_kwh[2] <= bound[1] + 1e-9
    assert np.allclose(sol.soc_kwh, _soc_path_from_flows(p, sol), atol=1e-6)


def test_ac5_conflicting_bound_raises_solve_error() -> None:
    with pytest.raises(SolveError):
        build_and_solve(
            _problem(soc0=1.3),
            step_bounds={0: StepFlowBounds(discharge_ac_kwh=(1.0, 1.0))},
        )


def test_ac5_bound_in_conflict_with_exclusion_is_infeasible() -> None:
    with pytest.raises(SolveError):
        build_and_solve(
            _problem(),
            step_bounds={
                0: StepFlowBounds(charge_ac_kwh=(0.3, 0.3), discharge_ac_kwh=(0.3, 0.3))
            },
        )


@pytest.mark.parametrize(
    "bounds",
    [
        {4: StepFlowBounds(charge_ac_kwh=(0.0, 1.0))},
        {-1: StepFlowBounds(charge_ac_kwh=(0.0, 1.0))},
        {0: StepFlowBounds(charge_ac_kwh=(0.5, 0.1))},
        {0: StepFlowBounds(discharge_ac_kwh=(-0.1, 0.1))},
        {0: StepFlowBounds(discharge_ac_kwh=(0.0, float("nan")))},
    ],
)
def test_ac5_invalid_bounds_raise_value_error(bounds) -> None:
    with pytest.raises(ValueError, match="step_bounds"):
        build_and_solve(_problem(), step_bounds=bounds)


def test_ac6_exclusion_pass_keeps_the_bounds_in_a_negative_price_scenario() -> None:
    n = 16
    p = Problem(
        steps=n,
        step_h=DT,
        import_price=[-0.10] * 8 + [0.2] * 8,
        export_price=[-0.20] * n,
        load_kwh=[0.0] * 8 + [0.5] * 8,
        pv_kwh=[0.0] * n,
        battery=BatterySpec(capacity_kwh=10.0, wear_eur_per_dc_kwh=0.0),
        inverter=InverterSpec(max_ac_kw=5.0, curtail_supported=False),
        soc0_kwh=5.0,
    )
    free = build_and_solve(p)
    assert 3 in free.relaxed_simultaneous_steps  # the exclusion pass runs
    assert free.charge_ac_kwh[3] == pytest.approx(0.75)
    sol = build_and_solve(
        p,
        step_bounds={
            3: StepFlowBounds(charge_ac_kwh=(0.5, 0.5), discharge_ac_kwh=(0.0, 0.2)),
            10: StepFlowBounds(discharge_ac_kwh=(0.3, 0.3)),
        },
    )
    assert 3 in sol.relaxed_simultaneous_steps  # relaxed, then excluded
    assert sol.simultaneous_steps == ()
    assert sol.charge_ac_kwh[3] == pytest.approx(0.5, abs=1e-7)
    assert sol.discharge_ac_kwh[3] == pytest.approx(0.0, abs=1e-7)
    assert sol.discharge_ac_kwh[10] == pytest.approx(0.3, abs=1e-7)
