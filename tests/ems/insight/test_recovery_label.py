from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.insight.recovery_label import (
    RecoveryContext,
    RecoveryStep,
    classify_recovery,
)
from custom_components.alpha_ems_manager.ems.optimizer.result import (
    ObjectiveBreakdown,
    PlanResult,
    StepPlan,
)


def _plan(rows) -> PlanResult:
    """rows: (grid_charge_kwh, soc_after_kwh) per step; no PV, so charge is grid."""
    steps = tuple(
        StepPlan(
            step=i, import_kwh=g, export_kwh=0.0, charge_ac_kwh=g,
            discharge_ac_kwh=0.0, pv_used_kwh=0.0, curtailed_kwh=0.0,
            spill_kwh=0.0, soc_kwh=soc, stored_energy_value_eur_kwh=0.2,
        )
        for i, (g, soc) in enumerate(rows)
    )  # fmt: skip
    return PlanResult(
        status="optimal", objective_eur=0.0,
        breakdown=ObjectiveBreakdown(0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
        steps=steps, end_soc_kwh=rows[-1][1], curtailed_kwh=0.0,
        forced_spill_kwh=0.0,
    )  # fmt: skip


CTX = RecoveryContext(floor_kwh=4.0, shortfall_kwh=3.0, soc_start_kwh=1.0)


def test_every_charge_step_that_starts_below_the_floor_is_labelled():
    out = classify_recovery(_plan([(1.0, 2.0), (0.0, 2.0), (1.0, 3.0)]), CTX)
    assert out[0] == RecoveryStep(3.0, 3.0)
    assert out[1] is None
    assert out[2] == RecoveryStep(3.0, 2.0)


def test_budget_is_cumulative_and_exhausted_steps_are_none():
    out = classify_recovery(_plan([(1.5, 2.5), (1.5, 3.9), (1.0, 4.9)]), CTX)
    assert out[0].remaining_kwh == pytest.approx(3.0)
    assert out[1].remaining_kwh == pytest.approx(1.5)
    assert out[2] is None  # budget used up


def test_charge_after_the_floor_is_reached_stays_economic():
    out = classify_recovery(_plan([(3.0, 4.0), (0.0, 4.0), (1.0, 5.0)]), CTX)
    assert out[0] is not None
    assert out[1:] == (None, None)


def test_start_at_or_above_the_floor_never_yields_a_step():
    for soc in (4.0, 6.0):
        ctx = RecoveryContext(4.0, 3.0, soc)
        assert classify_recovery(_plan([(1.0, soc + 1)]), ctx) == (None,)


def test_no_shortfall_gives_no_label():
    ctx = RecoveryContext(4.0, 0.0, 1.0)
    assert classify_recovery(_plan([(1.0, 2.0)]), ctx) == (None,)
