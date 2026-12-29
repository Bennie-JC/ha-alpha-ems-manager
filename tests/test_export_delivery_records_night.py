"""Export delivery records (#4915): record only.

Mode: shadow. The recording (partial delivery, planned/realised kWh, all
reasons) only writes the ``export_refusals`` dict. The same synthetic night
problem gives the same battery rows and reserve before and after records are
filed, and the recording leaves no other coordinator state changed.
"""

from __future__ import annotations

from datetime import timedelta

import numpy as np

from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_diagnostics import _counters_coordinator, _FakeStore
from .test_export_refusal_records import NOW, START
from .test_investment_plan_unchanged import _night_problem, _wear


def _plan():
    return build_and_solve(_night_problem(_wear({}).eur_per_dc_kwh))


def test_night_plan_identical_with_export_delivery_records_filed() -> None:
    before = _plan()
    coordinator = _counters_coordinator(_FakeStore())
    for index in range(3):
        start = START + timedelta(minutes=15 * index)
        coordinator._note_export_refusal(start, "admission_abandoned", "admission", NOW)
        coordinator._note_export_refusal(
            start,
            "export_undelivered",
            "quarter_end",
            NOW,
            planned_kwh=1.2,
            realised_kwh=0.3,
        )
    after = _plan()
    assert len(coordinator._export_refusals) == 3
    assert "reasons" in next(iter(coordinator._export_refusals.values()))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
