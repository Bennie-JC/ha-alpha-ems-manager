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


def test_battery_plan_equal_before_and_after_fix_register() -> None:
    from custom_components.alpha_ems_manager.ems.insight.recurring_faults import (
        fix_register_report,
    )

    before = build_and_solve(_night_problem(0.05))
    days = [
        FinanceDay(date=f"2026-12-{n:02d}", fault_causes={"not_executed": 0.2})
        for n in range(1, 29)
    ]
    reg = [
        {
            "fix_id": "f",
            "version": "v",
            "cause": "not_executed",
            "start_day": "2026-12-15",
        }
    ]
    out = fix_register_report(days, {"2026-12-20": {"early_stop": {"r": 1}}}, reg)
    assert out["fix_register"][0]["verdict"] == "unchanged"
    after = build_and_solve(_night_problem(0.05))
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)


def test_battery_plan_equal_with_charge_while_plan_hold_days() -> None:
    before = build_and_solve(_night_problem(0.05))
    days = [
        FinanceDay(date=f"2026-12-{n:02d}", missed_execution_eur=0.9) for n in (29, 30)
    ]
    out = recurring_faults(days, hold_charge_by_day={"2026-12-29": 1, "2026-12-30": 2})
    unclassified = next(c for c in out["causes"] if c["cause"] == "unclassified")
    assert unclassified["reason_codes"] == {"charge_while_plan_hold": 2}
    after = build_and_solve(_night_problem(0.05))
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
