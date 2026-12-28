"""The stored no-solar-no-battery reference cost never feeds the battery plan."""

from __future__ import annotations

from datetime import date

import numpy as np

from custom_components.alpha_ems_manager.ems.insight.day_history import (
    build_day_row,
    encode_row,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from tests.test_investment_plan_unchanged import _night_problem


def test_battery_plan_equal_before_and_after_a_reference_cost_row() -> None:
    before = build_and_solve(_night_problem(0.05))
    for cost in (None, 12.5):  # a priced and an open reference cost
        row = build_day_row(
            date(2026, 3, 1),
            "1",
            {"realized": {}},
            no_battery_cost=2.0,
            no_battery_reason="",
            plan_cost=1.0,
            wear=0.1,
            cycles=0.5,
            no_solar_no_battery_cost=cost,
            no_solar_no_battery_reason="incomplete_quarters",
        )
        encode_row(row)
        after = build_and_solve(_night_problem(0.05))
        assert float(before.charge_ac_kwh.sum()) > 0.0
        assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
        assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
        assert np.array_equal(before.soc_kwh, after.soc_kwh)
        assert before.emergency_floor_kwh == after.emergency_floor_kwh
        assert before.physical_floor_kwh == after.physical_floor_kwh
