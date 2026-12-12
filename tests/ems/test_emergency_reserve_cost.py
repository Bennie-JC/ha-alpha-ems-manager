"""Tests for the emergency reserve cost (second solve without the floor)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.emergency_reserve.cost import (
    ReserveCost,
    reserve_cost,
)
from custom_components.alpha_ems_manager.ems.optimizer import Problem
from custom_components.alpha_ems_manager.ems.optimizer.model import (
    SolveError,
    SolveTimeout,
)


def _problem(floor):
    return Problem(
        steps=4,
        step_h=0.25,
        import_price=[0.30] * 4,
        export_price=[0.05] * 4,
        load_kwh=[0.5] * 4,
        pv_kwh=[0.0] * 4,
        battery=BatterySpec(capacity_kwh=10.0, min_soc_frac=0.1, max_soc_frac=0.95),
        inverter=InverterSpec(max_ac_kw=5.0, curtail_supported=False),
        soc0_kwh=5.0,
        emergency_floor_frac=floor,
    )


class _Solver:
    def __init__(self, objective=None, exc=None):
        self.objective, self.exc, self.calls = objective, exc, []

    def __call__(self, problem):
        self.calls.append(problem)
        if self.exc:
            raise self.exc
        return SimpleNamespace(objective=self.objective)


def _run(problem, solver, elapsed=0.0, first=-1.0):
    return reserve_cost(
        problem, solver, first_objective=first, elapsed_s=elapsed, budget_s=10.0
    )


@pytest.mark.parametrize("floor", [None, (0.1, 0.05)])
def test_no_floor_is_free_without_second_solve(floor):
    solver = _Solver(0.0)
    assert _run(_problem(floor), solver) == ReserveCost(0.0, "no emergency floor")
    assert not solver.calls


def test_cost_is_rounded_difference_without_floor():
    solver = _Solver(objective=-3.0)
    result = _run(_problem((0.5, 0.5)), solver, first=-1.0 - 0.004)
    assert result.value_eur == 2.0
    assert solver.calls[0].emergency_floor_frac is None


def test_cost_is_clamped_at_zero():
    result = _run(_problem((0.5,)), _Solver(objective=-1.0), first=-1.001)
    assert result.value_eur == 0.0


def test_budget_skip():
    solver = _Solver(0.0)
    result = _run(_problem((0.5,)), solver, elapsed=5.1)
    assert result == ReserveCost(None, "skipped: time budget")
    assert not solver.calls


def test_timeout_is_not_a_generic_failure():
    result = _run(_problem((0.5,)), _Solver(exc=SolveTimeout("limit")))
    assert result == ReserveCost(None, "second solve timed out")


def test_solve_error():
    result = _run(_problem((0.5,)), _Solver(exc=SolveError("infeasible")))
    assert result == ReserveCost(None, "second solve failed: infeasible")
