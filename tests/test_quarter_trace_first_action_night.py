"""Night fixture for ``first_planned_action`` / ``plan_solve_count`` (#5077).

Mode: shadow. The plan execution recorder only stores diagnostics; the same
synthetic night problem gives the same battery rows, SoC series and floors
whether or not it records solves, and no service call is made.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import numpy as np

from custom_components.alpha_ems_manager.ems.insight.evidence_sections import (
    history_entry,
)
from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
    PlanExecutionTrace,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_investment_plan_unchanged import _night_problem, _wear

T0 = datetime(2030, 1, 1, 2, 30, tzinfo=UTC)


def _plan():
    return build_and_solve(_night_problem(_wear({}).eur_per_dc_kwh))


def test_night_plan_identical_with_first_action_recorder_running() -> None:
    before = _plan()
    service = MagicMock()
    trace = PlanExecutionTrace()
    trace.plan(T0, 0.5, action="charge")
    trace.plan(T0, 0.0, no_command=True, action="hold")
    for m in range(15):
        trace.sample(T0 + timedelta(minutes=m), 2000.0, 0.0)
    trace.close(T0 + timedelta(minutes=15))
    row = history_entry(trace.traces[-1])
    after = _plan()
    assert row["first_planned_action"] == "charge"
    assert row["plan_solve_count"] == 2
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
    assert service.mock_calls == []


def test_night_plan_identical_with_admitted_target_recorded() -> None:
    """Mode: shadow. Booking the admitted target changes no battery row (#5194)."""
    before = _plan()
    trace = PlanExecutionTrace()
    trace.plan(T0, -0.99, action="export", lp_row_action="export", lp_row_kwh=-0.99)
    trace.plan(
        T0, -0.99, action="export", lp_row_action="self_consume", lp_row_kwh=-0.4
    )
    for m in range(15):
        trace.sample(T0 + timedelta(minutes=m), 0.0, 3960.0)
    trace.close(T0 + timedelta(minutes=15))
    row = history_entry(trace.traces[-1])
    after = _plan()
    assert row["planned_action"] == "export"
    assert row["lp_row_action"] == "self_consume"
    assert row["lp_row_kwh"] == -0.4
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
