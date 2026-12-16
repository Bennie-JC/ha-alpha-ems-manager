"""No-command quarters are planned as natural self-consumption (invented data)."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import patch

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.execution import translate as t
from custom_components.alpha_ems_manager.ems.optimizer import (
    Problem,
    SolveError,
    solve_plan,
)
from custom_components.alpha_ems_manager.ems.optimizer.natural import natural_quarter
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome

from ..integration.conftest import requires_solver

pytestmark = requires_solver

DT = 0.25
ETA = 0.95
START = datetime(2027, 1, 5, 10, 0, tzinfo=UTC)
INV = InverterSpec(max_ac_kw=20.0, curtail_supported=False)


def _battery(min_soc_frac=0.1) -> BatterySpec:
    return BatterySpec(
        capacity_kwh=10.0,
        min_soc_frac=min_soc_frac,
        max_soc_frac=0.9,
        bands=(EfficiencyBand(5.0, ETA, ETA),),
        standby_kw=0.04,
        wear_eur_per_dc_kwh=0.02,
    )


def _problem(load, pv, soc0=5.0, export=None, imp=None, min_soc_frac=0.1) -> Problem:
    n = len(load)
    return Problem(
        steps=n,
        step_h=DT,
        import_price=imp or [0.20] * n,
        export_price=export or [0.0] * n,
        load_kwh=list(load),
        pv_kwh=list(pv),
        battery=_battery(min_soc_frac),
        inverter=INV,
        soc0_kwh=soc0,
    )


def _selector(problem):
    selector = ems_runner.LiveSelector()
    runner = ems_runner.ShadowRunner.__new__(ems_runner.ShadowRunner)
    runner.non_steerable_source = selector
    runner._share_plan_limits(problem)
    return selector


def _planned(problem):
    selector = _selector(problem)
    plan = solve_plan(problem)
    outcome = PlannerOutcome(plan=plan, status="ok", solve_ms=1.0, trigger="x")
    held, reasons = selector._hold_rounded(outcome, plan, START)
    return selector, plan, held, reasons


def _natural(problem, soc, t_idx):
    b = problem.battery
    return natural_quarter(
        load_kwh=problem.load_kwh[t_idx],
        pv_kwh=problem.pv_kwh[t_idx],
        soc_kwh=soc,
        floor_kwh=b.capacity_kwh * b.min_soc_frac,
        ceiling_kwh=b.capacity_kwh * b.max_soc_frac,
        standby_kw=b.standby_kw,
        step_h=DT,
        charge_segments=b.charge_segments(DT),
        discharge_segments=b.discharge_segments(DT),
    )


def _assert_natural_path(problem, plan, selector, tol=1e-4):
    """Every no-command quarter equals natural_quarter from the running SoC."""
    soc = problem.soc0_kwh
    seen = 0
    for s in plan.steps:
        if t.step_has_no_battery_command(s, START):
            nat = _natural(problem, soc, s.step)
            # Draining to the floor may fall short by the later standby loss.
            assert s.discharge_ac_kwh == pytest.approx(nat.discharge_ac_kwh, abs=tol)
            assert s.charge_ac_kwh == pytest.approx(nat.charge_ac_kwh, abs=1e-4)
            assert s.import_kwh == pytest.approx(nat.import_kwh, abs=tol)
            floor = problem.battery.capacity_kwh * problem.battery.min_soc_frac
            if nat.end_soc_kwh > floor + 1e-6:
                assert s.soc_kwh == pytest.approx(nat.end_soc_kwh, abs=1e-4)
            else:  # at the floor the LP/rounding books the standby loss (<= 0.01)
                assert s.soc_kwh == pytest.approx(floor, abs=0.06)
            seen += 1
        soc = s.soc_kwh
    return seen


@pytest.mark.parametrize(
    ("load", "pv", "soc0"),
    [
        ([0.3] * 4, [0.0] * 4, 5.0),  # SoC above the floor, deficit
        ([0.3] * 4, [0.0] * 4, 1.0),  # SoC at the floor
        ([0.05] * 4, [0.4] * 4, 5.0),  # PV surplus
    ],
    ids=["above_floor", "at_floor", "pv_surplus"],
)
def test_ac1_no_command_quarters_equal_the_natural_flows(load, pv, soc0) -> None:
    problem = _problem(load, pv, soc0=soc0)
    selector, _plan, held, _ = _planned(problem)
    assert _assert_natural_path(problem, held, selector) == 4
    assert all(s.soc_kwh >= 1.0 - 1e-6 for s in held.steps)


def _replay_min_soc(problem, plan) -> float:
    """Lowest SoC when the inverter self-consumes in every no-command quarter."""
    soc, lowest = problem.soc0_kwh, problem.soc0_kwh
    for s in plan.steps:
        if t.step_has_no_battery_command(s, START):
            soc = _natural(problem, soc, s.step).end_soc_kwh
        else:
            soc += (
                ETA * s.charge_ac_kwh
                - s.discharge_ac_kwh / ETA
                - problem.battery.standby_kw * DT
            )
        lowest = min(lowest, soc)
    return lowest


def test_ac2_export_quarter_after_hold_quarters_is_kept() -> None:
    # Cheap import in the hold quarters, a high export price at the end: the
    # export is planned from the SoC the inverter really leaves behind.
    n = 8
    problem = _problem(
        [0.1] * n,
        [0.0] * n,
        soc0=3.0,
        export=[0.0] * 6 + [0.60, 0.60],
        imp=[0.10] * 6 + [0.70, 0.70],
    )
    selector, plan, held, _ = _planned(problem)
    assert selector.natural_replans >= 1
    assert [s.step for s in held.steps if s.export_kwh > 1e-6] == [6, 7]
    assert _assert_natural_path(problem, held, selector) >= 5
    # Replayed with the inverter's own behaviour the new plan respects the floor;
    # the unrounded plan (old model: hold keeps the SoC) falls through it.
    assert _replay_min_soc(problem, held) >= 1.0 - 0.06
    assert _replay_min_soc(problem, plan) < 1.0 - 0.2


def test_ac3_quarters_rounded_to_hold_are_planned_natural() -> None:
    # A 0.04 kWh LP charge in a PV-surplus quarter is below the minimum.
    problem = _problem([0.05] * 4, [0.09, 0.4, 0.4, 0.4], soc0=5.0)
    selector, plan, held, _reasons = _planned(problem)
    assert _assert_natural_path(problem, held, selector) == 4
    assert held is not plan


def test_ac4_natural_rows_carry_no_command() -> None:
    problem = _problem([0.05, 0.4, 0.4, 0.4], [0.4, 0.0, 0.0, 0.0], soc0=5.0)
    _selector, _plan, held, _ = _planned(problem)
    rows = t.plan_to_quarter_rows(held, START, True)
    surplus, deficit = rows[0], rows[1]
    assert surplus.action == t.ACTION_CHARGE and surplus.not_executable
    assert surplus.grid_authorised_kwh == 0.0
    assert deficit.action == t.ACTION_SELF_CONSUME
    for r in (surplus, deficit):
        assert t.row_battery_state(r) == t.BATTERY_STATE_HOLD


@pytest.mark.parametrize("min_soc_frac", [0.1, 0.2, 0.3], ids=["off", "on", "raised"])
def test_ac6_planned_soc_never_below_the_writer_floor(min_soc_frac) -> None:
    problem = _problem([0.4] * 6, [0.0] * 6, soc0=3.5, min_soc_frac=min_soc_frac)
    selector, _plan, held, _ = _planned(problem)
    floor = 10.0 * min_soc_frac
    assert min(s.soc_kwh for s in held.steps) >= floor - 1e-6
    _assert_natural_path(problem, held, selector, tol=0.06)


@pytest.mark.parametrize(
    "error", [SolveError("infeasible"), TimeoutError("slow"), RuntimeError("boom")]
)
def test_ac7_failed_resolve_returns_the_unchanged_plan(error) -> None:
    problem = _problem([0.3] * 4, [0.0] * 4)
    selector = _selector(problem)
    plan = solve_plan(problem)
    outcome = PlannerOutcome(plan=plan, status="ok", solve_ms=1.0, trigger="x")
    with patch.object(ems_runner, "build_and_solve", side_effect=error):
        held, reasons = selector._hold_rounded(outcome, plan, START)
    assert held is plan and reasons == {}
    assert selector.natural_replans == 0


def test_ac7_iteration_cap_of_two() -> None:
    problem = _problem([0.3] * 4, [0.0] * 4)
    selector = _selector(problem)
    plan = solve_plan(problem)
    outcome = PlannerOutcome(plan=plan, status="ok", solve_ms=1.0, trigger="x")
    # A solver that never settles: every re-solve returns the same plan.
    with (
        patch.object(ems_runner, "build_and_solve", return_value=plan.raw) as solve,
        patch.object(
            ems_runner.LiveSelector, "_natural_bounds", return_value={0: _bounds()}
        ),
    ):
        selector._hold_rounded(outcome, plan, START)
    assert solve.call_count == 2
    assert selector.natural_replans == 2


def _bounds():
    from custom_components.alpha_ems_manager.ems.optimizer import StepFlowBounds

    return StepFlowBounds(charge_ac_kwh=(0.0, 0.0), discharge_ac_kwh=(0.0, 0.0))
