"""`tolerant_day_sums` is unwired: the night plan stays put."""

from __future__ import annotations

from datetime import date

import numpy as np

from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.ems_runtime.load_models import (
    tolerant_day_sums,
)
from custom_components.alpha_ems_manager.storage import DayRecord
from tests.test_investment_plan_unchanged import _night_problem


def _gappy(gaps: tuple[int, ...]) -> DayRecord:
    airco: list[float | None] = [0.02] * 96
    for g in gaps:
        airco[g] = None
    record = DayRecord(
        day=date(2026, 3, 19),
        tz_key="Europe/Amsterdam",
        interval_count=96,
        measured=[0.1] * 96,
        ev=[None] * 96,
        ev_expected=[False] * 96,
    )
    record.role_kwh = {"airco": airco}
    return record


def _rows(problem):
    plan = build_and_solve(problem)
    return (
        plan.charge_ac_kwh.copy(),
        plan.discharge_ac_kwh.copy(),
        plan.soc_kwh.copy(),
        plan.emergency_floor_kwh,
    )


def test_night_plan_equal_before_and_after_helper_ran() -> None:
    before = _rows(_night_problem(0.05))
    results = [
        tolerant_day_sums(_gappy(g), frozenset({"airco"}))
        for g in ((), (3, 9), (0, 1, 2, 3, 4))
    ]
    after = _rows(_night_problem(0.05))
    assert [r is not None for r in results] == [True, True, False]
    assert float(before[0].sum()) > 0.0
    for a, b in zip(before[:3], after[:3], strict=True):
        assert np.array_equal(a, b)
    assert before[3] == after[3]
