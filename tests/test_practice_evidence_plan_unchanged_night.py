"""Practice evidence is diagnostics only: it never changes the battery plan."""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np

from custom_components.alpha_ems_manager.ems.insight import practice_evidence as pe
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from tests.test_investment_plan_unchanged import _night_problem


def test_battery_plan_equal_before_and_after_practice_evidence() -> None:
    before = build_and_solve(_night_problem(0.05))
    base = {
        "planned_action": "discharge",
        "measured_reason": None,
        "soc_start_pct": 60.0,
        "soc_end_pct": 58.0,
    }
    traces = [
        {
            **base,
            "slot_start": "2026-01-10T11:00:00+00:00",
            "planned_battery_kwh": -2.5,
            "measured_battery_kwh": -0.34,
        },
        {
            **base,
            "slot_start": "2026-01-10T11:15:00+00:00",
            "planned_battery_kwh": -2.5,
            "measured_battery_kwh": -2.4,
        },
    ]
    block = pe.build_practice_evidence(
        {}, datetime(2026, 1, 10, 12, 0, tzinfo=UTC), traces
    )
    assert block["counts_today"][pe.KIND_DISCHARGE_PARTIAL] == 1
    assert block["counts_today"][pe.KIND_DISCHARGE_EXECUTED] == 1
    after = build_and_solve(_night_problem(0.05))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
