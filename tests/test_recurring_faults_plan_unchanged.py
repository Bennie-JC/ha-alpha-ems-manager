"""An unclassified recurring-fault remainder never feeds the plan (night)."""

from __future__ import annotations

import numpy as np

from custom_components.alpha_ems_manager.ems.insight.day_history import FinanceDay
from custom_components.alpha_ems_manager.ems.insight.recurring_faults import (
    recurring_faults,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from tests.test_investment_plan_unchanged import _night_problem


def test_battery_plan_equal_before_and_after_unclassified_faults() -> None:
    before = build_and_solve(_night_problem(0.05))
    days = [
        FinanceDay(
            date=f"2026-12-{n:02d}",
            missed_execution_eur=0.8,
            fault_causes={"hold_leak": 0.36},
        )
        for n in (27, 28, 29)
    ]
    days += [
        FinanceDay(
            date="2026-12-30",
            missed_execution_eur=0.5,
            reasons={"fault_causes": "split_unavailable"},
        ),
        FinanceDay(date="2026-12-31", missed_execution_eur=0.5),
    ]
    snapshot = [(d.missed_execution_eur, dict(d.fault_causes)) for d in days]
    out = recurring_faults(days)
    unclassified = next(c for c in out["causes"] if c["cause"] == "unclassified")
    assert unclassified["reason_codes"] == {
        "fault_causes_unavailable": 1,
        "no_cause_recorded": 1,
        "partly_attributed": 3,
    }
    assert [(d.missed_execution_eur, d.fault_causes) for d in days] == snapshot
    after = build_and_solve(_night_problem(0.05))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
