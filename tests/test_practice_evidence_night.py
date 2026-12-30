"""The practice evidence partial-discharge check (#5089, D-0558) never changes the plan.

Mode: shadow. The same synthetic night problem gives the same battery charge,
discharge and hold rows and the same reserve before and after the diagnostics
``practice_evidence_block`` has judged partial (shortfall) quarters.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import numpy as np

from custom_components.alpha_ems_manager.diagnostics import practice_evidence_block
from custom_components.alpha_ems_manager.ems.insight.plan_execution import QuarterTrace
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_investment_plan_unchanged import _night_problem, _wear


def test_night_plan_identical_after_practice_evidence_block() -> None:
    wear = _wear({}).eur_per_dc_kwh
    before = build_and_solve(_night_problem(wear))
    trace = QuarterTrace(
        slot_start=datetime(2026, 12, 30, 18, tzinfo=UTC),
        planned_battery_kwh=-2.5,
        measured_battery_kwh=-0.34,
        samples=15,
        planned_action="export",
    )
    coordinator = SimpleNamespace(
        backup_reserve=None,
        ems_shadow=SimpleNamespace(plan_execution=SimpleNamespace(traces=[trace])),
    )
    block = practice_evidence_block(coordinator)
    after = build_and_solve(_night_problem(wear))
    assert [e["kind"] for e in block["events"]] == ["planned_discharge_partial"]
    assert block["events"][0]["evidence"]["shortfall_kwh"] == 2.16
    (blk,) = block["discharge_blocks"]
    assert blk["shortfall_kwh"] == 2.16
    assert blk["passed"] is False
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
