"""Legionella attribution (#4902) never changes the executed plan.

Mode: shadow. The same synthetic night problem gives the same battery rows and
reserve with a ``LegionellaTracker`` that holds attributed cycles. The tracker
feeds only the shadow exit check, never the solver input.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np

from custom_components.alpha_ems_manager.ems.assets.boiler_legionella import (
    LegionellaTracker,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_investment_plan_unchanged import _night_problem, _wear


def _attributed_tracker() -> LegionellaTracker:
    tracker = LegionellaTracker()
    t0 = datetime(2026, 12, 20, 3, tzinfo=UTC)
    for planned in (True, False, None):
        for minute in range(0, 46, 5):
            tracker.observe(t0 + timedelta(minutes=minute), 62.0, 2000.0, planned)
        for minute in range(50, 66, 5):
            tracker.observe(t0 + timedelta(minutes=minute), 50.0, 0.0)
        t0 += timedelta(days=1)
    return tracker


def test_night_plan_identical_with_attributed_legionella_cycles() -> None:
    wear = _wear({}).eur_per_dc_kwh
    before = build_and_solve(_night_problem(wear))
    tracker = _attributed_tracker()
    assert [w.get("planned_by_ems") for w in tracker.windows] == [True, False, None]
    after = build_and_solve(_night_problem(wear))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
