"""`learned_base_airco_shadow` is shadow only: the night plan stays put (#5135)."""

from __future__ import annotations

import copy
from dataclasses import asdict
from datetime import date, timedelta

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.ems_runtime.load_models import (
    base_airco_day_sums,
    learned_base_airco_shadow,
)
from custom_components.alpha_ems_manager.storage import DayRecord
from tests.test_investment_plan_unchanged import _night_problem

TODAY = date(2026, 3, 20)


def _record(
    offset: int,
    airco: list[float | None] | None,
    measured: list[float | None] | None = None,
    ev: list[float | None] | None = None,
) -> DayRecord:
    record = DayRecord(
        day=TODAY - timedelta(days=offset),
        tz_key="Europe/Amsterdam",
        interval_count=96,
        measured=measured or [0.1] * 96,
        ev=ev or [None] * 96,
        ev_expected=[ev is not None] * 96,
    )
    if airco is not None:
        record.role_kwh = {"airco": airco}
    return record


def _plan_rows(problem):
    plan = build_and_solve(problem)
    return (
        plan.charge_ac_kwh.copy(),
        plan.discharge_ac_kwh.copy(),
        plan.soc_kwh.copy(),
        plan.emergency_floor_kwh,
        plan.physical_floor_kwh,
    )


def test_battery_rows_and_reserve_equal_with_and_without_the_block() -> None:
    records = [_record(i, [0.02] * 96) for i in (1, 2, 3)]
    before = _plan_rows(_night_problem(0.05))
    snapshot = copy.deepcopy([asdict(r) for r in records])
    block = learned_base_airco_shadow(records, TODAY)
    after = _plan_rows(_night_problem(0.05))
    assert block["days_valid"] == 3
    assert float(before[0].sum()) > 0.0
    for a, b in zip(before[:3], after[:3], strict=True):
        assert np.array_equal(a, b)
    assert before[3:] == after[3:]
    assert [asdict(r) for r in records] == snapshot  # records not mutated


def test_block_values_and_no_airco_role() -> None:
    block = learned_base_airco_shadow([_record(i, [0.02] * 96) for i in (1, 2)], TODAY)
    assert block["mean_kwh_per_day_ev_only"] == pytest.approx(9.6)
    assert block["mean_kwh_per_day_without_airco"] == pytest.approx(9.6 - 1.92)
    assert block["airco_kwh_per_day_mean"] == pytest.approx(1.92)
    assert block["reason"] is None and len(block["per_day"]) == 2
    none = learned_base_airco_shadow([_record(1, None)], TODAY)
    assert none["reason"] == "no_airco_role" and none["days_valid"] == 0


def test_today_is_excluded() -> None:
    block = learned_base_airco_shadow([_record(0, [0.02] * 96)], TODAY)
    assert block["days_requested"] == 0


@pytest.mark.parametrize("gap", ["measured", "ev", "airco"])
def test_a_gap_excludes_the_whole_day(gap) -> None:
    measured: list[float | None] = [0.1] * 96
    ev: list[float | None] = [0.0] * 96
    airco: list[float | None] = [0.02] * 96
    {"measured": measured, "ev": ev, "airco": airco}[gap][5] = None
    record = _record(1, airco, measured, ev)
    assert base_airco_day_sums(record) is None
    block = learned_base_airco_shadow([record, _record(2, [0.02] * 96)], TODAY)
    assert block["days_valid"] == 1 and block["days_requested"] == 2


def test_clamp_comes_from_quarter_base_kwh() -> None:
    # Airco above the house reading: the base without airco clamps at zero.
    sums = base_airco_day_sums(_record(1, [0.2] * 96))
    assert sums is not None and sums[1] == 0.0 and sums[0] == pytest.approx(9.6)
