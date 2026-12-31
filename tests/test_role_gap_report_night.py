"""`role_gap_report` is record only: the night plan stays put (#5410)."""

from __future__ import annotations

import copy
from dataclasses import asdict
from datetime import date, timedelta

import numpy as np

from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.ems_runtime.load_models import (
    role_gap_report,
)
from custom_components.alpha_ems_manager.storage import DayRecord
from tests.test_investment_plan_unchanged import _night_problem

TODAY = date(2026, 3, 20)


def _gappy(offset: int) -> DayRecord:
    record = DayRecord(
        day=TODAY - timedelta(days=offset),
        tz_key="Europe/Amsterdam",
        interval_count=96,
        measured=[0.1] * 96,
        ev=[None] * 96,
        ev_expected=[False] * 96,
    )
    record.role_kwh = {"airco": [None if i % 7 == 0 else 0.02 for i in range(96)]}
    return record


def _rows(problem):
    plan = build_and_solve(problem)
    return (
        plan.charge_ac_kwh.copy(),
        plan.discharge_ac_kwh.copy(),
        plan.soc_kwh.copy(),
        plan.emergency_floor_kwh,
    )


def test_battery_rows_and_reserve_equal_with_and_without_the_report() -> None:
    records = [_gappy(i) for i in (1, 2, 3)]
    before = _rows(_night_problem(0.05))
    snapshot = copy.deepcopy([asdict(r) for r in records])
    report = role_gap_report(records, frozenset({"airco", "boiler"}), TODAY)
    after = _rows(_night_problem(0.05))
    assert report["days_total"] == 3 and report["days_base_invalid"] == 3
    assert float(before[0].sum()) > 0.0  # the fixture charges
    for a, b in zip(before[:3], after[:3], strict=True):
        assert np.array_equal(a, b)
    assert before[3] == after[3]
    assert [asdict(r) for r in records] == snapshot
