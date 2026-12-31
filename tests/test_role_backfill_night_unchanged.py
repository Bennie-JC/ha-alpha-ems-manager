"""Night plan is unchanged with the recorder_backfill overlay active (#5418)."""

from __future__ import annotations

import numpy as np

from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.ems_runtime import role_backfill_overlay as ov
from custom_components.alpha_ems_manager.ems_runtime.load_models import (
    learned_base_airco_shadow,
)
from custom_components.alpha_ems_manager.storage import interval_start_utc
from tests.test_investment_plan_unchanged import _night_problem
from tests.test_role_backfill_wiring import GAPS, TODAY, _record


def _rows(problem):
    plan = build_and_solve(problem)
    return (
        plan.charge_ac_kwh.copy(),
        plan.discharge_ac_kwh.copy(),
        plan.soc_kwh.copy(),
        plan.emergency_floor_kwh,
        plan.physical_floor_kwh,
    )


def test_battery_rows_and_reserve_equal_with_recorder_backfill_active() -> None:
    records = [_record(i) for i in (1, 2, 3)]
    overlay = {
        ("airco", interval_start_utc(r.day, i, r.tz)): 0.3
        for r in records
        for i in GAPS
    }
    before = _rows(_night_problem(0.05))
    block = learned_base_airco_shadow(records, TODAY, overlay)
    assert ov.overlay_diagnostics(overlay)["provenance"] == "recorder_backfill"
    assert block["days_valid"] == 3
    after = _rows(_night_problem(0.05))
    assert float(before[0].sum()) > 0.0
    for a, b in zip(before[:3], after[:3], strict=True):
        assert np.array_equal(a, b)
    assert before[3:] == after[3:]
