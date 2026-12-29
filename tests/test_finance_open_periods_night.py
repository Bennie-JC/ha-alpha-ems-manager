"""Night fixture for the open finance periods and ``days_with_data`` (#4871).

Mode: shadow. The change only adds diagnostics fields (``status`` on period
records, ``days_with_data`` and ``days_empty`` on aggregates). The same
synthetic night problem gives the same battery rows and reserve whether or not
the finance diagnostics were read in between.
"""

from __future__ import annotations

import numpy as np

from custom_components.alpha_ems_manager.ems.insight import day_history
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_investment_plan_unchanged import _night_problem, _wear


def _plan():
    return build_and_solve(_night_problem(_wear({}).eur_per_dc_kwh))


def test_night_plan_identical_around_days_with_data_aggregate() -> None:
    before = _plan()
    rows = [day_history.FinanceDay(date=f"2026-08-{d:02d}") for d in range(1, 4)]
    out = day_history.aggregate(rows, "year")["2026"]
    assert out["days"] == 3 and out["days_with_data"] == 0 and out["days_empty"] == 3
    after = _plan()
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
