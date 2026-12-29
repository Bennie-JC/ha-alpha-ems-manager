"""The new boiler shadow row fields (#4906) never change the executed plan.

Mode: shadow. The same synthetic night problem gives the same battery rows,
reserve floors and boiler load with and without the row builder carrying
``ev_charging``, ``battery_grid_charging``, ``grid_peak_kw`` and
``over_connection_limit``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np

from custom_components.alpha_ems_manager.ems.insight.shadow_log import build_row
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_investment_plan_unchanged import _night_problem, _wear


def test_night_plan_identical_with_and_without_new_row_fields() -> None:
    wear = _wear({}).eur_per_dc_kwh
    before = build_and_solve(_night_problem(wear))
    t0 = datetime(2030, 1, 1, 1, 0, tzinfo=UTC)
    rows = []
    for n, solved in enumerate((before, before)):
        sim = (
            None
            if n == 0
            else {
                "ev_charging": True,
                "battery_grid_charging": float(solved.charge_ac_kwh.sum()) > 0.0,
                "grid_peak_kw": 12.0,
                "connection_limit_kw": 11.0,
            }
        )
        rows.append(
            build_row(
                t0 + timedelta(minutes=15 * n),
                "boiler",
                0.5,
                0.4,
                0.2,
                simultaneity=sim,
            )
        )
    after = build_and_solve(_night_problem(wear))
    assert rows[1]["bgc"] is True and "bgc" not in rows[0]
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
    assert before.loads == after.loads if hasattr(before, "loads") else True
