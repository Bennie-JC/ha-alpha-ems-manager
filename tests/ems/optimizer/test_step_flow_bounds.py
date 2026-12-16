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

BAT = BatterySpec(
    capacity_kwh=10.0,
    min_soc_frac=0.1,
    max_soc_frac=0.9,
    bands=(EfficiencyBand(2.0, 0.95, 0.95), EfficiencyBand(5.0, 0.9, 0.9)),
)
INV = InverterSpec(max_ac_kw=20.0, curtail_supported=False)


def _problem() -> Problem:
    return Problem(
        steps=4,
        step_h=0.25,
        import_price=[0.1, 0.1, 0.4, 0.4],
        export_price=[0.0] * 4,
        load_kwh=[0.0, 0.0, 0.5, 0.5],
        pv_kwh=[0.0] * 4,
        battery=BAT,
        inverter=INV,
        soc0_kwh=5.0,
    )


def test_unset_bounds_equal_todays_solution() -> None:
    base = build_and_solve(_problem())
    for kw in ({}, {"step_bounds": {}}):
        sol = build_and_solve(_problem(), **kw)
        assert sol.objective == pytest.approx(base.objective)
        assert np.allclose(sol.soc_kwh, base.soc_kwh)


def test_equal_bounds_fix_the_total_and_soc_follows() -> None:
    sol = build_and_solve(
        _problem(),
        step_bounds={
            0: StepFlowBounds(charge_ac_kwh=(0.3, 0.3), discharge_ac_kwh=(0.0, 0.0)),
            2: StepFlowBounds(discharge_ac_kwh=(0.2, 0.2)),
        },
    )
    assert sol.charge_ac_kwh[0] == pytest.approx(0.3)
    assert sol.discharge_ac_kwh[2] == pytest.approx(0.2)
    assert sol.soc_kwh[0] > 5.0


def test_range_bound_is_respected() -> None:
    sol = build_and_solve(
        _problem(),
        step_bounds={
            1: StepFlowBounds(charge_ac_kwh=(0.1, 0.15), discharge_ac_kwh=(0.0, 0.0))
        },
    )
    assert 0.1 - 1e-9 <= sol.charge_ac_kwh[1] <= 0.15 + 1e-9


def test_bound_conflicting_with_exclusion_is_infeasible() -> None:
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
def test_invalid_bounds_raise_value_error(bounds) -> None:
    with pytest.raises(ValueError, match="step_bounds"):
        build_and_solve(_problem(), step_bounds=bounds)
