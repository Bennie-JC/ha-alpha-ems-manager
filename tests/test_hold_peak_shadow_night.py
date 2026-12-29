"""The hold-peak shadow tracker (#4885) never changes the executed plan.

Mode: shadow. The same synthetic night problem gives the same battery charge,
discharge and hold rows and the same reserve with a ``HoldPeakTracker`` fed
beside it.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np

from custom_components.alpha_ems_manager.ems.execution.hold_peak_shadow import (
    HoldPeakAggregator,
    HoldPeakTracker,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_investment_plan_unchanged import _night_problem, _wear


def test_night_plan_identical_with_a_hold_peak_tracker_fed() -> None:
    wear = _wear({}).eur_per_dc_kwh
    before = build_and_solve(_night_problem(wear))
    tracker, agg = HoldPeakTracker(), HoldPeakAggregator()
    t0 = datetime(2026, 12, 28, 1, 0, tzinfo=UTC)
    for s in range(120):
        now = t0 + timedelta(seconds=s)
        dis = 6000.0 if s % 15 < 3 else 0.0
        for _, rec in tracker.step(now, dis, 500.0, 100.0, 0.5, True):
            agg.add_peak(rec)
        agg.step(now, True, 100.0, 0.5)
    after = build_and_solve(_night_problem(wear))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
